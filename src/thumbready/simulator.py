"""The simulator thumbready owns, and AXe, which puts fingers on its screen."""
import fcntl
import hashlib
import io
import json
import os
import plistlib
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request
from pathlib import Path

from . import Problem

PREFIX = "thumbready "
CACHE = Path(os.environ.get("THUMBREADY_HOME", "~/.cache/thumbready")).expanduser()
DEFAULT_DEVICE = "iPhone 17"

# AXe (https://github.com/cameroncooke/AXe, GPL-3.0) is a separate program: it is
# downloaded on first use and run as a command, never linked or redistributed.
AXE_VERSION = "2.3.0"
HARMLESS = ("settings", "describe-ui")  # AXe commands that can be repeated without touching anything twice
AXE_URL = f"https://github.com/cameroncooke/AXe/releases/download/v{AXE_VERSION}/AXe-macOS-v{AXE_VERSION}-universal.tar.gz"
AXE_SHA256 = "30ce35792b98bf65374383ff68c764a55241402b4948f8bf660b156ddcb0357a"


class TimedOut(Problem):
    pass


class CutOff(Problem):
    """A touch was stopped halfway, which happens on a very busy Mac. What it did is unknown, so it is never repeated blindly."""


def run(args, timeout=120, check=True):
    try:
        done = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError:
        raise Problem(f"{args[0]} is not installed; thumbready needs a Mac with Xcode")
    except subprocess.TimeoutExpired:
        raise TimedOut(f"{Path(args[0]).name} {' '.join(map(str, args[1:3]))} did not finish in {timeout} s")
    if check and done.returncode:
        raise Problem(f"{' '.join(map(str, args[:3]))} failed: {(done.stderr or done.stdout).strip()[:500]}")
    return done


def simctl(*args, **kw):
    return run(["xcrun", "simctl", *args], **kw)


def axe_path():
    """AXe from $THUMBREADY_AXE, or our own verified download."""
    chosen = os.environ.get("THUMBREADY_AXE")
    if chosen:
        return Path(chosen)
    home = CACHE / f"axe-{AXE_VERSION}"
    if not (home / "axe").exists():
        print(f"thumbready: downloading AXe {AXE_VERSION} (25 MB, once)", flush=True)
        with urllib.request.urlopen(AXE_URL, timeout=120) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != AXE_SHA256:
            raise Problem("the AXe download does not match its checksum; nothing was installed")
        CACHE.mkdir(parents=True, exist_ok=True)
        part = CACHE / f"axe-{AXE_VERSION}.{os.getpid()}"
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(part)
        try:
            part.rename(home)
        except OSError:  # another thumbready finished first
            shutil.rmtree(part)
    return home / "axe"


def require_xcode():
    found = re.search(r"Xcode (\d+)", run(["xcodebuild", "-version"]).stdout)
    if not found or int(found[1]) < 27:
        raise Problem(f"thumbready needs Xcode 27 or later; this Mac is using {found[0] if found else 'none'}. "
                      "Choose another with xcode-select or DEVELOPER_DIR.")


def newest_runtime(model):
    """The newest iOS that this phone can run. Not simply the newest: some releases are for one new phone only."""
    listed = json.loads(simctl("list", "runtimes", "-j").stdout)["runtimes"]
    ios = [r for r in listed if r.get("isAvailable") and ".iOS-" in r["identifier"]]
    if not ios:
        raise Problem("no iOS simulator is installed; run `xcodebuild -downloadPlatform iOS`")
    fits = [r for r in ios if any(d["name"] == model for d in r["supportedDeviceTypes"])]
    if not fits:
        phones = sorted({d["name"] for r in ios for d in r["supportedDeviceTypes"] if d["name"].startswith("iPhone")})
        raise Problem(f"no installed iOS runs on {model!r}. You can use: {', '.join(phones)}")
    return max(fits, key=lambda r: [int(n) for n in re.findall(r"\d+", r["version"])])


class Simulator:
    def __init__(self, udid, model, version):
        self.udid, self.model, self.version = udid, model, version
        self._axe = axe_path()

    # ---- lifecycle

    @classmethod
    def boot(cls, model=DEFAULT_DEVICE):
        """Our simulator of this model, created on first use. Returns (simulator, was already running)."""
        require_xcode()
        runtime = newest_runtime(model)
        kind = next(d["identifier"] for d in runtime["supportedDeviceTypes"] if d["name"] == model)
        listed = json.loads(simctl("list", "devices", "-j").stdout)["devices"].get(runtime["identifier"], [])
        ours = next((d for d in listed if d["name"] == PREFIX + model), None)
        if ours:
            udid, state = ours["udid"], ours["state"]
        else:
            udid = simctl("create", PREFIX + model, kind, runtime["identifier"]).stdout.strip()
            state = "Shutdown"
        sim = cls(udid, model, runtime["version"])
        if state != "Booted":
            sim._write_preferences()
            sim._start()
        sim._show_keyboard()
        return sim, state == "Booted"

    def _start(self):
        simctl("boot", self.udid, check=False)  # "already booting" is fine; bootstatus decides
        simctl("bootstatus", self.udid, "-b", timeout=600)

    def _show_keyboard(self):
        """Without this, iOS hides the software keyboard, which is half of what we measure."""
        self.axe("settings", "set", "--hardware-keyboard", "off")

    def lift_stuck_finger(self):
        """A run that is cut off in the middle of a touch leaves AXe refusing every later one on this phone, because
        the finger may still be down. A restart lifts it, and then AXe's record of it can go. Call with the lock held."""
        if any(udid == self.udid for _, udid in stuck_records()):
            print("thumbready: an earlier run was cut off in the middle of a touch; restarting the simulator", flush=True)
            self.restart()

    def restart(self):
        simctl("shutdown", self.udid, check=False)
        for path, udid in stuck_records():
            if udid == self.udid:
                path.unlink(missing_ok=True)
        self._start()
        self._show_keyboard()

    def _write_preferences(self):
        """Autocorrect and first-run sheets would change what a check types and taps."""
        folder = Path(f"~/Library/Developer/CoreSimulator/Devices/{self.udid}/data/Library/Preferences").expanduser()
        folder.mkdir(parents=True, exist_ok=True)
        keyboard = {"KeyboardAutocapitalization": False, "KeyboardAutocorrection": False,
                    "KeyboardCheckSpelling": False, "SmartQuotesEnabled": False, "SmartDashesEnabled": False,
                    "KeyboardPeriodShortcut": False, "DidShowContinuousPathIntroduction": True}
        for name in ("com.apple.keyboard.preferences", "com.apple.Preferences"):
            path = folder / f"{name}.plist"
            try:
                values = plistlib.loads(path.read_bytes())
            except (OSError, plistlib.InvalidFileException):
                values = {}
            path.write_bytes(plistlib.dumps({**values, **keyboard}, fmt=plistlib.FMT_BINARY))

    def forget_sites(self):
        """Close Safari's tabs and drop its cookies, storage and caches: the next visit is a first visit."""
        app = simctl("get_app_container", self.udid, "com.apple.mobilesafari", "data").stdout.strip()
        simctl("terminate", self.udid, "com.apple.mobilesafari", check=False)
        device = Path(f"~/Library/Developer/CoreSimulator/Devices/{self.udid}/data").expanduser()
        if device not in Path(app).parents:
            raise Problem(f"Safari's data is not where it should be: {app}")
        for kind in ("Cookies", "WebKit", "Caches", "HTTPStorages"):
            shutil.rmtree(Path(app) / "Library" / kind, ignore_errors=True)
        for tabs in (device / "Library/Safari").glob("*Tabs.db*"):
            tabs.unlink()
        for tabs in (device / "Library/Safari").glob("BrowserState.db*"):
            tabs.unlink()

    def shutdown(self):
        simctl("shutdown", self.udid, check=False)

    def lock(self):
        """One command at a time per phone. Released when the process ends."""
        CACHE.mkdir(parents=True, exist_ok=True)
        self._lock = open(CACHE / f"{self.udid}.lock", "a")
        try:
            fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(f"thumbready: waiting for another run on the {self.model}", flush=True)
            fcntl.flock(self._lock, fcntl.LOCK_EX)

    # ---- screen and fingers (coordinates are screen points)

    def axe(self, *args, check=True, timeout=60):
        hung = 0
        for pause in (2, 5, 10, 20, 0):  # just after a boot, and on slow CI machines, the first calls can time out
            try:
                done = run([self._axe, *args, "--udid", self.udid], timeout=timeout, check=False)
                late = "timed out" in done.stderr.lower() or args[0] in HARMLESS and "deadline expired" in done.stderr
                refused = "No input was sent" in done.stderr and args[0] != "batch"  # of a batch, only the last step was refused
                if done.returncode == 0 or not (late or refused):
                    break
            except TimedOut:  # a touch may have landed all the same, so only repeat what is harmless twice
                hung += 1
                # `settings` is the first call after a boot, when a slow Mac may need minutes. Reading the screen comes
                # later: if that hangs twice, it stays hung until the simulator restarts.
                if args[0] not in HARMLESS or not pause or args[0] == "describe-ui" and hung > 1:
                    raise
            time.sleep(pause)
        if done.returncode and "quarantined" in done.stderr:
            raise CutOff("a touch was cut off halfway and the simulator needs a restart; the next thumbready command does that")
        if done.returncode and ("result is unknown" in done.stderr or check and "Input stopped" in done.stderr):
            raise CutOff(f"axe {args[0]} was cut off halfway, so some of the touches may have landed; is this Mac very busy? "
                         f"{done.stderr.strip()[:300]}")
        if check and done.returncode:
            raise Problem(f"axe {args[0]} failed: {(done.stderr or done.stdout).strip()[:500]}")
        return done

    def tap(self, x, y):
        self.axe("tap", "-x", f"{x:.1f}", "-y", f"{y:.1f}")

    def tap_label(self, words, wait=8):
        """Tap by accessibility label, which also reaches into frames from other sites."""
        end = time.time() + wait
        while True:
            shown = json.loads(self.axe("describe-ui", "--agent", "--web", "--view", "navigation").stdout)
            shown = ((shown.get("data") or {}).get("capture")) or {}
            rows = [row.split("|") for row in shown.get("rows", [])]  # ref|actions|role|label|value
            match = [r for r in rows if len(r) > 3 and "tap" in r[1] and words.lower() in r[3].lower()]
            if match:
                ref = min(match, key=lambda r: len(r[3]))[0]
                self.axe("tap", "--agent", "--snapshot-id", shown["snapshotID"], "--ref", ref)
                return
            if time.time() > end:
                raise Problem(f"nothing on screen is labelled {words!r}")
            time.sleep(0.5)

    def tap_all(self, points):
        steps = [part for x, y in points for part in ("--step", f"tap -x {x:.1f} -y {y:.1f}")]
        if steps:
            self.axe("batch", *steps, timeout=60 + 2 * len(points))

    def drag(self, x1, y1, x2, y2):
        """A finger that comes to rest before it lifts. Lifted while moving, it would be a flick,
        and the page would coast on: 300 points of finger moved a page 500."""
        rest = [(x2 + (i + 1) % 2, y2) for i in range(60)]
        stroke = [f"{x:.0f},{y:.0f}" for x, y in [(x1, y1), (x2, y2), *rest]]
        for last in (False, False, True):
            done = self.axe("draw", *stroke, "--duration", "0.9", "--post-delay", "0.2", check=last)
            if done.returncode == 0:
                return
            if "Input stopped" not in done.stderr:
                raise Problem(f"axe draw failed: {done.stderr.strip()[:500]}")
            time.sleep(2)  # cut short on a busy Mac; safe to repeat, since callers measure where the page ended up

    def elements(self):
        """Every native element on screen, flattened: type, label, id, frame (x, y, width, height)."""
        found = []

        def walk(node):
            for n in node if isinstance(node, list) else [node]:
                f = n.get("frame") or {}
                found.append({"type": n.get("type"), "label": n.get("AXLabel"), "id": n.get("AXUniqueId") or "",
                              "frame": tuple(f.get(k) or 0 for k in ("x", "y", "width", "height"))})
                walk(n.get("children") or [])

        walk(json.loads(self.axe("describe-ui").stdout))
        return found

    def screenshot(self, path):
        simctl("io", self.udid, "screenshot", "--type=png", path)

    def open_url(self, url):
        # A cold Safari can take longer than simctl waits; the caller checks the page itself.
        simctl("openurl", self.udid, url, check=False, timeout=120)

    def inspector_socket(self):
        path = simctl("getenv", self.udid, "RWI_LISTEN_SOCKET").stdout.strip()
        if not path:
            raise Problem("this simulator has no Web Inspector socket")
        return path


def temporary_folders():
    """AXe asks macOS for the user's own folder, which $TMPDIR need not name. It falls back to /tmp."""
    asked = run(["getconf", "DARWIN_USER_TEMP_DIR"], check=False).stdout.strip()
    return [f for f in (asked, "/tmp") if f]


def stuck_records():
    """AXe's notes about touches it could not finish: (file, simulator)."""
    found = []
    for path in {p.resolve() for folder in temporary_folders() for p in Path(folder).glob(f"axe-hid-{os.getuid()}/*.quarantine.json")}:
        try:
            found.append((path, json.loads(path.read_text()).get("simulatorUDID")))
        except (OSError, ValueError, AttributeError):
            continue
    return found


def owned():
    devices = json.loads(simctl("list", "devices", "-j").stdout)["devices"]
    return [d for group in devices.values() for d in group if d["name"].startswith(PREFIX)]
