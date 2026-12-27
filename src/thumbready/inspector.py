"""Run JavaScript in Safari's page through the simulator's Web Inspector socket.

This is the channel the Develop menu in desktop Safari uses. A booted simulator
publishes the socket path as RWI_LISTEN_SOCKET, so nothing has to be enabled and
no administrator password is needed (`safaridriver` needs both).

Wire format: a 4-byte big-endian length, then a binary property list with a
selector and an argument. The argument keys are declared in WebKit's
RemoteInspectorConstants.h. Page traffic inside those frames is the JSON
protocol under Source/JavaScriptCore/inspector/protocol: commands go to a page
"target", and a navigation can replace the target at any time.
"""
import json
import plistlib
import socket
import struct
import threading
import time
import uuid

from . import Problem

SAFARI = "com.apple.mobilesafari"


class Gone(Problem):
    """The page or its process went away while we were talking to it."""


class Inspector:
    def __init__(self, path):
        self._id = str(uuid.uuid4()).upper()
        self._changed = threading.Condition()
        self._send_lock = threading.Lock()
        self._apps = {}      # application id -> description
        self._listings = {}  # application id -> {key: page description}
        self._replies = {}   # command id -> reply
        self._sender = None  # identifies our current page connection
        self._page = None    # (application id, page id)
        self._target = None
        self._next = 0
        self._closed = False
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.connect(path)
        threading.Thread(target=self._read, daemon=True).start()
        self._rpc("_rpc_reportIdentifier:")
        self._rpc("_rpc_getConnectedApplications:")

    def close(self):
        self._closed = True
        try:
            self._sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self._sock.close()

    # ---- frames

    def _rpc(self, selector, **argument):
        argument["WIRConnectionIdentifierKey"] = self._id
        body = plistlib.dumps({"__selector": selector, "__argument": argument}, fmt=plistlib.FMT_BINARY)
        with self._send_lock:
            try:
                self._sock.sendall(struct.pack(">I", len(body)) + body)
            except OSError as e:
                raise Gone(f"the Web Inspector connection closed ({e})")

    def _read(self):
        stream = self._sock.makefile("rb")
        try:
            while True:
                head = stream.read(4)
                if len(head) < 4:
                    break
                frame = plistlib.loads(stream.read(struct.unpack(">I", head)[0]))
                with self._changed:
                    self._handle(frame.get("__selector"), frame.get("__argument") or {})
                    self._changed.notify_all()
        except (OSError, ValueError, plistlib.InvalidFileException):
            pass
        with self._changed:
            self._closed = True
            self._changed.notify_all()

    def _handle(self, selector, arg):
        app = arg.get("WIRApplicationIdentifierKey")
        if selector == "_rpc_reportConnectedApplicationList:":
            self._apps = dict(arg.get("WIRApplicationDictionaryKey") or {})
        elif selector in ("_rpc_applicationConnected:", "_rpc_applicationUpdated:"):
            self._apps[app] = arg
        elif selector == "_rpc_applicationDisconnected:":
            self._apps.pop(app, None)
            self._listings.pop(app, None)
        elif selector == "_rpc_applicationSentListing:":
            self._listings[app] = arg.get("WIRListingKey") or {}
        elif selector == "_rpc_applicationSentData:" and arg.get("WIRDestinationKey") == self._sender:
            self._handle_page(json.loads(arg["WIRMessageDataKey"]))

    def _handle_page(self, message):
        method, params = message.get("method"), message.get("params") or {}
        if method == "Target.targetCreated":
            info = params["targetInfo"]
            if info["type"] == "page" and not info.get("isProvisional"):
                self._target = info["targetId"]
        elif method == "Target.didCommitProvisionalTarget":
            self._target = params["newTargetId"]
        elif method == "Target.targetDestroyed":
            if params["targetId"] == self._target:
                self._target = None
        elif method == "Target.dispatchMessageFromTarget":
            inner = json.loads(params["message"])
            if "id" in inner:
                self._replies[inner["id"]] = inner

    def _wait(self, ready, seconds):
        with self._changed:
            self._changed.wait_for(lambda: self._closed or ready(), seconds)
            if self._closed:
                raise Gone("the Web Inspector connection closed")
            return ready()

    # ---- pages

    def pages(self):
        """Web pages open in Safari: [{'app', 'page', 'url', 'title'}]."""
        self._wait(lambda: self._apps, 10)
        with self._changed:
            asked = [app for app in self._apps if self._is_safari(app)]
            for app in asked:
                self._listings.pop(app, None)
        for app in asked:
            self._rpc("_rpc_forwardGetListing:", WIRApplicationIdentifierKey=app)
        # An empty answer and no answer yet are different things: a caller that
        # mistakes the second for the first ends up on a tab nobody can see.
        self._wait(lambda: all(app in self._listings or app not in self._apps for app in asked), 5)
        with self._changed:
            return self._safari_pages()

    def _is_safari(self, app):
        info = self._apps.get(app) or {}
        host = self._apps.get(info.get("WIRHostApplicationIdentifierKey")) or info
        return host.get("WIRApplicationBundleIdentifierKey") == SAFARI

    def _safari_pages(self):
        found = []
        for app, listing in self._listings.items():
            if not self._is_safari(app):
                continue
            for page in listing.values():
                url = page.get("WIRURLKey") or ""
                if page.get("WIRTypeKey") in ("WIRTypeWeb", "WIRTypeWebPage") and url.startswith(("http", "file", "data")):  # data: is Safari's own error page
                    found.append({"app": app, "page": page["WIRPageIdentifierKey"], "url": url,
                                  "title": page.get("WIRTitleKey") or ""})
        return sorted(found, key=lambda p: -p["page"])  # newest tab first

    @property
    def attached(self):
        return self._page is not None

    def detach(self):
        self._page = None

    def attach(self, page):
        key = (page["app"], page["page"])
        if self._page:
            self._rpc("_rpc_forwardDidClose:", WIRApplicationIdentifierKey=self._page[0],
                      WIRPageIdentifierKey=self._page[1], WIRSenderKey=self._sender)
        with self._changed:
            self._sender, self._page, self._target = str(uuid.uuid4()).upper(), key, None
        self._rpc("_rpc_forwardSocketSetup:", WIRApplicationIdentifierKey=key[0], WIRPageIdentifierKey=key[1],
                  WIRSenderKey=self._sender, WIRAutomaticallyPause=False)
        if not self._wait(lambda: self._target, 10):
            self._page = None
            raise Gone("Safari did not hand over the page")

    # ---- commands

    def command(self, method, params, timeout=30):
        if not self._page:
            raise Gone("no page is attached")
        if not self._wait(lambda: self._target, 10):
            raise Gone("the page is not answering")
        with self._changed:
            target = self._target
            self._next += 2
            number = self._next
        inner = json.dumps({"id": number, "method": method, "params": params})
        outer = json.dumps({"id": number + 1, "method": "Target.sendMessageToTarget",
                            "params": {"targetId": target, "message": inner}})
        self._rpc("_rpc_forwardSocketData:", WIRApplicationIdentifierKey=self._page[0],
                  WIRPageIdentifierKey=self._page[1], WIRSenderKey=self._sender, WIRSocketDataKey=outer.encode())
        self._wait(lambda: number in self._replies or self._target != target, timeout)
        with self._changed:
            reply = self._replies.pop(number, None)
            moved = self._target != target
        if reply is None:
            raise Gone("the page navigated away" if moved else f"no answer to {method} in {timeout} s")
        if "error" in reply:
            raise Problem(f"{method}: {reply['error'].get('message')}")
        return reply["result"]

    def evaluate(self, expression, timeout=30):
        """The value of `expression`, awaited if it is a promise."""
        reply = self.command("Runtime.evaluate", {"expression": expression, "objectGroup": "thumbready"}, timeout)
        value = reply["result"]
        if not reply.get("wasThrown") and "objectId" in value:
            if value.get("className") == "Promise":
                reply = self.command("Runtime.awaitPromise",
                                     {"promiseObjectId": value["objectId"], "returnByValue": True}, timeout)
            else:
                reply = self.command("Runtime.callFunctionOn",
                                     {"objectId": value["objectId"], "returnByValue": True,
                                      "functionDeclaration": "function () { return this }"}, timeout)
            value = reply["result"]
        if reply.get("wasThrown"):
            raise Problem(f"JavaScript error in the page: {value.get('description') or value.get('value')}")
        return value.get("value")


def connect(path, tries=5):
    """The inspector socket exists a moment before anything listens on it."""
    for attempt in range(tries):
        try:
            return Inspector(path)
        except OSError as e:
            if attempt == tries - 1:
                raise Problem(f"cannot reach the simulator's Web Inspector: {e}")
            time.sleep(1)
