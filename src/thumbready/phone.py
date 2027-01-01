"""Safari on the simulated phone, used the way a person does: look, scroll, tap, type."""
import json
import time
from importlib import resources

from . import Problem
from .inspector import Gone, connect

PAGE_JS = resources.files(__package__).joinpath("page.js").read_text()

# A transparent sheet over the whole page takes one touch and tells where it landed,
# which gives the page's position on screen without the page noticing.
# Shown whatever the page says: Dawn, the theme many Shopify shops are built on, hides every empty div.
SHEET = """(() => { const d = document.createElement('div'); d.id = '__thumbready_sheet';
  d.style.cssText = 'display:block!important;position:fixed;inset:0;z-index:2147483647;touch-action:none';
  window.__thumbready_spot = null;
  const stop = e => { if (e.cancelable) e.preventDefault(); e.stopPropagation(); };
  d.addEventListener('touchstart', e => { const t = e.changedTouches[0]; window.__thumbready_spot = [t.clientX, t.clientY]; stop(e); }, {passive: false});
  for (const type of ['touchend', 'mousedown', 'mouseup', 'click']) d.addEventListener(type, stop, {passive: false});
  ([...document.querySelectorAll('dialog:modal')].pop() ?? document.documentElement).appendChild(d); return 1; })()"""
SHEET_OFF = "document.getElementById('__thumbready_sheet')?.remove(), window.__thumbready_spot"

SAFARI_BARS = ("BackButton", "ForwardButton", "CapsuleNavigationBar", "TabOverviewButton", "MoreMenuButton",
               "TabBarItemTitle", "ShareButton", "StopButton", "ReloadButton", "NewTabButton", "BookmarksButton")


class Phone:
    def __init__(self, sim):
        self.sim = sim
        self.inspector = connect(sim.inspector_socket())
        self._page = None
        self.documents = 0  # how many times a fresh document has been met; element ids do not outlive one
        self._origin = {}
        self.size = self._screen_size()

    def close(self):
        self.inspector.close()

    def _screen_size(self):
        x, y, w, h = self.sim.elements()[0]["frame"]
        return w, h

    # ---- JavaScript

    def _attach(self):
        """The tab we were on, or at first the one Safari is showing. False when there is no such page."""
        pages = [p for p in self.inspector.pages() if self._page in (None, p["page"])]
        for p in pages:
            try:
                self.inspector.attach(p)
                if p["page"] == self._page or self.inspector.evaluate("!document.hidden", 5):
                    self._page = p["page"]
                    return True
            except Gone:
                continue
        return False

    def js(self, expression):
        for attempt in range(3):
            try:
                if not self.inspector.attached and not self._attach():
                    raise Problem("Safari has no web page open")
                return self.inspector.evaluate(expression)
            except Gone:
                if attempt == 2:
                    raise
                self.inspector.detach()
                time.sleep(0.5)

    def call(self, name, *args):
        """A function from page.js, which is loaded into the document if it is not there yet."""
        for last in (False, False, True):
            if self.js(PAGE_JS) == 'new':
                self.documents += 1
            try:
                return self.js(f"__thumbready.{name}({', '.join(json.dumps(a) for a in args)})")
            except Problem as e:  # the page was replaced between the two lines, so nothing has run yet
                if last or "find variable: __thumbready" not in str(e):
                    raise

    # ---- navigation

    def open(self, url):
        """Go there in the tab on screen, as if the address had been typed, and wait for a fresh document."""
        if self.inspector.attached or self._attach():
            self.js("window.__thumbready_old = 1")
            self.js(f"""setTimeout(() => {{ const u = {json.dumps(url)}, page = h => h.split('#')[0];
              u.includes('#') && page(location.href) === page(u) ? location.reload() : location.assign(u) }}, 50), 1""")
        else:
            self.sim.open_url(url)
        started = seen = time.time()
        asked_again = False
        while time.time() < started + 60:
            time.sleep(0.4)
            try:
                if self.inspector.attached or self._attach():
                    seen = time.time()
                    if self.inspector.evaluate("document.readyState === 'complete' && !window.__thumbready_old && location.href !== 'about:blank'", 5):
                        if self.inspector.evaluate("location.protocol === 'data:'"):
                            why = self.inspector.evaluate("document.body.innerText.trim()").replace("\u00a0", " ")
                            raise Problem(f"could not open {url}. {why}")
                        return self.settle()
            except Gone:
                self.inspector.detach()
            if self._page is not None and time.time() > seen + 8:
                self._page = None
                if asked_again:
                    raise Problem(f"Safari could not open {url}")
                # A heavy page can keep Safari from answering for that long, so ask once more before giving up.
                asked_again, seen = True, time.time()
                self.sim.open_url(url)
            if self._page is None and not asked_again and time.time() > started + 20:
                asked_again = True  # Safari's very first launch can swallow the address
                self.sim.open_url(url)
        raise Problem(f"{url} did not finish loading in Safari within 60 s")

    def settle(self, limit=6):
        """Until the page has a window and its height and place have held still for half a second.
        Safari shows the first page after a cold start in a window of 0 by 0 for a moment."""
        last, same, end = None, 0, time.time() + limit
        while same < 2 and time.time() < end:
            time.sleep(0.25)
            now = self.js("[innerHeight, document.documentElement.scrollHeight, Math.round(scrollY)]")
            same, last = (same + 1 if now == last and now[0] else 0), now

    def to_top(self):
        """Scroll to the beginning of the page. Returns how far from it the page stays."""
        for _ in range(3):
            away = self.call("view")["scrollY"]
            if away <= 12 or not self.scroll(-away):
                break
        return self.call("view")["scrollY"]

    # ---- geometry

    def wake(self):
        """Make Safari send touches to page.js in this document. It does not notice listeners that were added to a page
        at rest; the sheet that measures the origin is a change it does notice. Every new document needs this once."""
        self.call("view")
        self._origin.clear()
        self.origin()

    def origin(self):
        """Where the page's (0, 0) is on screen, measured. In landscape Safari's top bar comes and goes with scrolling."""
        key = self.size if self.size[1] > self.size[0] else (self.size, self.js("scrollY"))
        if key not in self._origin:
            x, y = self.size[0] / 2, self.size[1] / 2
            for attempt in range(5):
                time.sleep(attempt / 2)
                self.js(SHEET)
                try:
                    self.sim.tap(x, y)
                    self.js("""new Promise(done => { const end = performance.now() + 5000,
                        look = () => window.__thumbready_spot || performance.now() > end ? done(1) : setTimeout(look, 50); look() })""")
                    time.sleep(0.1)  # the sheet should still be there when the finger lifts
                finally:
                    spot = self.js(SHEET_OFF)
                if spot:
                    break
            else:
                raise Problem("a touch in the middle of the screen never reached the page; is something in front of it?")
            v = self.call("view")
            self._origin[key] = (x - (spot[0] - v["left"]) * v["scale"], y - (spot[1] - v["top"]) * v["scale"])
        return self._origin[key]

    def on_screen(self, x, y, view=None):
        """A point in page (viewport) coordinates, as a point on the screen."""
        v = view or self.call("view")
        ox, oy = self.origin()
        return ox + (x - v["left"]) * v["scale"], oy + (y - v["top"]) * v["scale"]

    def zone(self):
        """The part of the screen (top, bottom) where a touch goes to the page, not to Safari's own bars."""
        top, bottom = self.origin()[1], self.size[1] - 20  # the home indicator owns the last strip
        elements = self.sim.elements()
        # Folded to a small capsule, the bar also takes touches just above it: they unfold it and the page hears nothing.
        self.folded = not any(e["id"].startswith("BackButton") and e["frame"][3] for e in elements)
        for e in elements:
            if e["id"].startswith(SAFARI_BARS) and e["frame"][3]:
                y, h = e["frame"][1], e["frame"][3]
                if y > self.size[1] / 2:
                    bottom = min(bottom, y)
                else:
                    top = max(top, y + h)
        return top, bottom

    # ---- fingers

    def scroll(self, points, near=12):
        """Drag the page up by `points` (negative: down), give or take `near`. Returns how far it moved.

        Never scrolls with JavaScript: Safari turns a touch into a click using its
        own record of the scroll position, and a scripted scroll leaves that stale.
        """
        before = self.call("view")["scrollY"]
        points = max(points, -before)  # a drag down at the very top is pull-to-refresh
        w, h = self.size
        moved = 0
        for _ in range(3 + int(abs(points) / (h * 0.3))):  # and not for ever, whatever the page does meanwhile
            # iOS ignores the first ten points or so of each drag, and a finger that moves only a little may be taken
            # for a long press. So the last few points are left, unless a few were all that was asked for.
            if abs(points - moved) <= (max(near, 40) if moved else near):
                break
            step = max(-h * 0.56, min(h * 0.56, points - moved))
            for x in (w * 0.5, w * 0.12):  # a map may own the middle; nearer the edge is Safari's Back gesture
                self.sim.drag(x, h * 0.5 + step / 2, x, h * 0.5 - step / 2)
                now = self.call("rest") - before
                gained = (now - moved) * (1 if step > 0 else -1)
                if gained > 3:
                    break
            moved = now
            if gained <= 3:  # the end of the page; Safari's spring back is not progress
                break
        return moved

    def bring(self, element, to=None):
        """Scroll until the element is comfortably on screen, or about as far down it as `to` says (0 to 1), as far as
        the page goes. Returns its description, or None if it is gone."""
        was = None
        for _ in range(4):
            e = self.call("where", element["id"])
            if not e:
                return None
            y = self.on_screen(e["x"], e["y"])[1]
            top, bottom = self.zone()
            goal = top + (bottom - top) * (to or 0.5)
            # What sticks to its section still has to be scrolled to, until it no longer follows the page.
            stays = e["pinned"] and (top < y < bottom or was is not None and abs(y - was) < 3)
            was = y
            if stays or (abs(y - goal) <= 60 if to else top + 60 <= y <= bottom - 60):
                return e
            if abs(self.scroll(y - goal, near=40 if to else 60)) <= 3:
                return self.call("where", element["id"])
        return e

    def find(self, query, wait=6):
        end = time.time() + wait
        while True:
            e = self.call("find", query)
            if e:
                return e
            if time.time() > end:
                raise Problem(f"nothing visible matches {query}")
            time.sleep(0.4)

    def tap(self, query):
        e = self.bring(self.find(query))
        if not e:
            raise Problem(f"{query} disappeared before it could be tapped")
        x, y = self.on_screen(e["x"], e["y"])
        top, bottom = self.zone()
        if not (top <= y <= bottom and 0 <= x <= self.size[0]):
            raise Problem(f"{query} is off screen or under Safari's own bar; a finger cannot reach it")
        self.sim.tap(x, y)
        time.sleep(0.4)
        try:
            if self.inspector.evaluate("document.hidden", 5):  # it opened a new tab; follow it there
                self.inspector.detach()
                self._page = None
        except Gone:
            pass  # it opened a new page in this tab
        return e

    def keys(self):
        """The software keyboard's keys: label -> centre. Empty when it is not showing."""
        keys = {}
        for e in self.sim.elements():
            x, y, w, h = e["frame"]
            if e["type"] == "Button" and e["label"] and w and h and self.size[1] * 0.3 < y < self.size[1]:
                if not e["id"].startswith(SAFARI_BARS):
                    keys.setdefault(e["label"], (x + w / 2, y + h / 2, y))
        # Letters, digits, or the one for web addresses, which has no space bar.
        return keys if {"space", "1", "/", ".com"} & keys.keys() else {}

    def type(self, text):
        """Tap the text out on the software keyboard."""
        keys = self.keys()
        if not keys:
            raise Problem("the keyboard is not showing; tap a field first")
        waiting = []

        def flush():
            self.sim.tap_all(waiting)
            waiting.clear()

        def switch(*names):
            nonlocal keys
            flush()
            k = next((keys[n] for n in names if n in keys), None)
            if k:
                self.sim.tap(*k[:2])
                keys = self.keys()
            return bool(k)

        for ch in text:
            name = {" ": "space", "\n": "return"}.get(ch, ch)
            if ch.isalpha():
                if not ({"a", "A"} & set(keys)):
                    switch("letters", "ABC")
                k = keys.get(ch.lower()) or keys.get(ch.upper())
                if k and ch.isupper() and "shift" in keys:
                    waiting.append(keys["shift"][:2])
            else:
                k = keys.get(name)
                for layer in (("numbers",), ("symbols",)):
                    if not k and switch(*layer):
                        k = keys.get(name)
            if k:
                waiting.append(k[:2])
            else:
                flush()  # no such key on a US keyboard, e.g. ø
                self.js(f"document.execCommand('insertText', false, {json.dumps(ch)})")
        flush()
        time.sleep(0.3)
        return self.js("document.activeElement?.value ?? null")

    def rotate(self, landscape):
        if landscape != (self.size[0] > self.size[1]):
            self.sim.axe("rotate", "left" if landscape else "right")
            time.sleep(1)
            self.size = self._screen_size()

    def history(self, forward=False):
        button = "ForwardButton" if forward else "BackButton"
        if self.sim.axe("tap", "--id", button, "--wait-timeout", "1", check=False).returncode:
            self.sim.axe("gesture", "swipe-from-right-edge" if forward else "swipe-from-left-edge")
        time.sleep(1.5)
