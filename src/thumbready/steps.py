"""A small language for using a page by hand: one step per line, `#` for comments."""
import json
import shlex
import time

from . import Problem

HELP = """\
open URL                 go there and wait for it to load
tap CSS | tap text=WORDS  scroll to it and touch it
tap label=WORDS          touch by accessibility label: consent frames, date pickers, Safari itself
type TEXT                on the software keyboard, into the field that has focus
key return|delete        one key
done                     put the keyboard away
scroll down|up [POINTS]  drag the page (default 400)
back | forward           Safari's history
rotate landscape|portrait
wait SECONDS
shot NAME.png            screenshot
eval JAVASCRIPT          print the result
expect JAVASCRIPT        stop with an error unless it becomes true within 6 s"""


class Steps:
    def __init__(self, phone, out):
        self.phone, self.out = phone, out

    def run(self, text):
        for number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            word, _, rest = line.partition(" ")
            step = getattr(self, "do_" + word, None)
            if not step:
                raise Problem(f"line {number}: there is no step called {word!r}. Steps:\n{HELP}")
            try:
                result = step(rest.strip())
            except Problem as e:
                raise Problem(f"line {number}, {line}: {e}")
            print(line if result is None else f"{line}\n  {result}", flush=True)

    def do_open(self, url):
        self.phone.open(url)

    def do_tap(self, query):
        if query.startswith("label="):
            self.phone.sim.axe("tap", "--label", query[6:], "--wait-timeout", "8")
            time.sleep(0.6)
            return None
        e = self.phone.tap(query)
        return f"{e['selector']} {e['text']!r}"

    def do_type(self, text):
        value = self.phone.type(" ".join(shlex.split(text)) if text[:1] in "'\"" else text)
        return f"the field now reads {value!r}"

    def do_key(self, key):
        found = self.phone.keys()
        spot = next((found[k] for k in ([key, "go", "search", "next", "done", "send"] if key == "return" else [key]) if k in found), None)
        if not spot:
            raise Problem("that key is not showing")
        self.phone.sim.tap(*spot[:2])

    def do_done(self, _):
        self.phone.js("document.activeElement?.blur(), 1")
        time.sleep(1)  # Safari scrolls the page back as the keyboard leaves

    def do_scroll(self, rest):
        way, _, points = rest.partition(" ")
        if way not in ("down", "up"):
            raise Problem("scroll down or up")
        points = float(points or 400)
        return f"moved {self.phone.scroll(points if way == 'down' else -points)} px"

    def do_back(self, _):
        self.phone.history()

    def do_forward(self, _):
        self.phone.history(forward=True)

    def do_rotate(self, way):
        if way not in ("landscape", "portrait"):
            raise Problem("rotate landscape or portrait")
        self.phone.rotate(way == "landscape")

    def do_wait(self, seconds):
        time.sleep(float(seconds))

    def do_shot(self, name):
        self.out.mkdir(parents=True, exist_ok=True)
        path = self.out / (name or "shot.png")
        self.phone.sim.screenshot(path)
        return path

    def do_eval(self, code):
        return json.dumps(self.phone.js(code), ensure_ascii=False)

    def do_expect(self, code):
        end = time.time() + 6
        while not (value := self.phone.js(code)):
            if time.time() > end:
                raise Problem(f"it stayed {json.dumps(value)}")
            time.sleep(0.3)
