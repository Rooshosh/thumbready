"""The checks. Each finding is something a finger or the keyboard ran into, not a guess from the CSS."""
import re
import time
from dataclasses import dataclass, field

from . import Problem

MAX_CONTROLS = 120
MAX_FIELDS = 12
PATIENCE = 120  # seconds for the first pass over the controls
CONSENT = re.compile(r"cookie|consent|gdpr|privacy|samtykke|informasjonskapsl|personvern|datenschutz|einwillig|rgpd|confidentialit|privacidad|privacybeleid", re.I)
FULL_PATIENCE = 1200  # the same with --full: a page that grows as one scrolls has no end


@dataclass
class Finding:
    kind: str
    title: str
    detail: str
    fix: str
    level: str = "problem"  # or "note", which never fails a check
    elements: list = field(default_factory=list)
    shot: str = None
    boxes: list = field(default_factory=list)  # screen points: [x, y, width, height, role]


def name(e):
    return f"{e['selector']}" + (f" “{e['text']}”" if e.get("text") else "")


def names(elements, limit=3):
    listed = ", ".join(name(e) for e in elements[:limit])
    return listed + (f" and {len(elements) - limit} more" if len(elements) > limit else "")


def count(n, one, many=None):
    return f"{n} {one if n == 1 else many or one + 's'}"


class Moved(Exception):
    """The page was replaced by a new document in the middle of a check."""


class Check:
    def __init__(self, phone, url, out, prepare=lambda: None, log=print, full=False):
        self.max_controls, self.max_fields, self.patience = (float("inf"), None, FULL_PATIENCE) if full else (MAX_CONTROLS, MAX_FIELDS, PATIENCE)
        self.phone, self.url, self.out, self.prepare, self.log = phone, url, out, prepare, log
        self.findings, self.counts, self._shots = [], {"touched": 0, "fields": 0}, 0
        self.silent, self.restless = [], []

    def run(self):
        self.first_visit()
        self.page = self.phone.js("({title: document.title, url: location.href})")
        self.shot("page")
        self.log("scrolling sideways")
        if not self.sideways():
            self.log("touching every control")
            for attempt in range(2):
                try:
                    self.controls()
                    break
                except Moved:
                    if attempt:
                        raise Problem("the page keeps loading itself again, so its controls cannot be checked")
                    self.log("the page loaded itself again; starting over")
                    self.load()
        self.log("opening the keyboard in every field")
        self.fields()
        if not self.counts["touched"] and not self.counts["fields"] and not self.findings:
            self.findings.append(Finding(
                "nothing", "There was nothing to touch", f"No link, button or field was within reach on “{self.page['title']}”.",
                "Look at the screenshot: is this the page you meant, or an error page?", shot="page.png"))
        self.findings.sort(key=lambda f: f.level != "problem")
        return self.findings

    def limited(self):
        """Did a limit, and not the page, keep a part of it from being checked?"""
        return "stopped_at" in self.counts or self.max_fields is not None and self.counts.get("fields_found", 0) > self.max_fields

    def first_visit(self):
        """Safari has just started, as on many a visitor's phone. Does the page open at its beginning?"""
        p = self.phone
        p.open(self.url)
        down = p.call("view")["scrollY"]
        if down > 40 and not p.js("location.hash"):
            shot = self.shot()
            p.open(self.url)
            again = p.call("view")["scrollY"]
            if abs(again - down) > 40:
                self.findings.append(Finding(
                    "opens-down", f"On a first visit the page opens {down} px down",
                    f"In a Safari that had just started, the page came up {down} px from its beginning. Opened again, it was at {again} px.",
                    "When Safari has just started, the page has a window of 0 by 0 px for a moment. Do not scroll or place things "
                    "from innerHeight, innerWidth or svh until they are above 0.", shot=shot))
            else:
                self.findings.append(Finding(
                    "opens-down", f"The page opens {down} px down", "It does so on every visit, not at its beginning.",
                    "Fine if it is meant that way, as in a chat.", level="note", shot=shot))
        self.prepare()

    def load(self):
        self.phone.open(self.url)
        self.prepare()

    def shot(self, label=None):
        self._shots += 1
        file = f"{label or f'{self._shots:02d}'}.png"
        self.phone.sim.screenshot(self.out / file)
        return file

    def outline(self, e, role="problem", view=None):
        v = view or self.phone.call("view")
        left, top, w, h = e["box"]
        x, y = self.phone.on_screen(left, top, v)
        return [round(x), round(y), round(w * v["scale"]), round(h * v["scale"]), role]

    # ---- does the page slide sideways?

    def sideways(self):
        """Returns True when the page is a shrunken desktop layout, where touch checks mean nothing."""
        p = self.phone
        v = p.call("view")
        if v["layoutWidth"] > v["screenWidth"] * 1.2 and v["scale"] < 0.9:
            self.findings.append(Finding(
                "desktop-layout", "The phone gets a shrunken desktop page",
                f"Safari laid the page out {v['layoutWidth']} px wide and shrank it to fit a {v['screenWidth']} px screen.",
                'Add <meta name="viewport" content="width=device-width, initial-scale=1"> to the page.',
                shot=self.shot()))
            return True
        if v["contentWidth"] <= v["layoutWidth"] + 1:
            return False
        w, h = p.size
        moved = 0
        for at in (0.5, 0.3, 0.7):
            p.sim.drag(w * 0.85, h * at, w * 0.15, h * at)
            now = p.call("view")
            moved = now["scrollX"] + now["left"]
            if moved > 1:
                break
        wide = p.call("wide")
        if moved > 1:
            self.findings.append(Finding(
                "sideways", "The page slides sideways",
                f"Dragging a finger to the left moved the page {round(moved)} px. The content is {v['contentWidth']} px wide on a "
                f"{v['layoutWidth']} px screen" + (f"; what sticks out: {names(wide)}." if wide else "."),
                "Make the listed element fit the screen: max-width: 100%, or let its row wrap.",
                elements=wide, boxes=[self.outline(e) for e in wide[:3]], shot=self.shot()))
            p.sim.drag(w * 0.15, h * at, w * 0.85, h * at)
        return False

    # ---- does every control get the touch aimed at it?

    def controls(self):
        p = self.phone
        latest, tested, covered = {}, set(), {}
        self.silent, self.restless = [], []  # controls whose touch never arrived, and controls that would not hold still
        p.wake()
        above = p.to_top()  # wherever the page or the steps before this left it
        document, started = p.documents, time.time()
        while True:
            view, (top, bottom) = p.call("view"), p.zone()
            aim, suspects = [], []
            at_end = view["scrollY"] + view["innerHeight"] >= view["contentHeight"] - 2
            for c in p.call("controls"):
                latest[c["id"]] = c
                x, y = p.on_screen(c["x"], c["y"], view)
                edge = p.folded and bottom - 24 < y < bottom
                if edge and not at_end:
                    continue  # the next screen has it higher up, away from Safari's bar
                if c["id"] not in tested and 2 < x < p.size[0] - 2 and top + 2 < y < bottom - 2 and len(tested) < self.max_controls:
                    tested.add(c["id"])
                    frame = p.call("frameAt", c["id"])
                    if frame or edge:
                        suspects.append((c, frame))  # looked at alone, further up if the page allows
                    else:
                        aim.append((c, x, y))
            for (c, _, _), result in zip(aim, self.touch(aim)):
                if result["result"] != "hit":
                    suspects.append((c, result.get("by")))
            for c, by in suspects:
                self.look_again(c, by, covered)
            if suspects:  # back to where we were, or the controls in between would be skipped
                away = view["scrollY"] - p.call("view")["scrollY"]
                if abs(away) > 40:
                    p.scroll(away)
            now = p.call("view")
            ended = now["scrollY"] + now["innerHeight"] >= now["contentHeight"] - 2 or not p.scroll((bottom - top) * 0.7, near=80)
            if p.documents != document:
                raise Moved
            if ended or time.time() - started > self.patience or len(tested) >= self.max_controls:
                break
        if not ended:
            self.counts["stopped_at"] = round(100 * (now["scrollY"] + now["innerHeight"]) / now["contentHeight"])
        self.counts["touched"] = len(tested) - len(self.silent) - len(self.restless)
        self.counts["found"] = len(latest)
        for by, under, shot, boxes in covered.values():
            if self.soon_gone(by):
                self.findings.append(Finding(
                    "covered", f"{count(len(under), 'control is', 'controls are')} under the cookie notice until it is closed",
                    f"While the notice is open, nothing brings {names(under)} out from under {name(by)}.",
                    "Nothing to fix if people close it anyway. Otherwise give the page room at its end for as long as the notice is open.",
                    level="note", elements=under + [by], shot=shot, boxes=boxes))
                continue
            self.findings.append(Finding(
                "covered", f"{count(len(under), 'control')} cannot be tapped: something is on top",
                f"A touch aimed at {names(under)} landed on {name(by)} instead.",
                f"Move {by['selector']} away, or give it pointer-events: none if it is only decoration. If it is a banner "
                "people close first, close it with --before and check again.",
                elements=under + [by], shot=shot, boxes=boxes))
        if above > 40:
            self.findings.append(Finding(
                "no-way-up", "The page does not scroll up to its beginning",
                f"Dragging down left it {above} px from there. What is above was not checked.",
                "Look for a script or scroll snapping that moves the page back.", shot=self.shot()))
        if self.silent:
            self.findings.append(Finding(
                "no-answer", f"{count(len(self.silent), 'control')} did not answer a touch",
                f"Two touches aimed at {names(self.silent)} never reached the page, so whether a finger can use "
                f"{'it' if len(self.silent) == 1 else 'them'} is not known.",
                "Check again when the Mac is less busy. If it stays, look at what Safari shows on top of the page there.",
                elements=self.silent))
        if self.restless:
            self.findings.append(Finding(
                "moving", f"{count(len(self.restless), 'control')} moved away from the finger",
                f"{names(self.restless)} moved or disappeared while being touched, twice, so the check says nothing about "
                f"{'it' if len(self.restless) == 1 else 'them'}.",
                "Fine for a carousel. Otherwise try it on a phone and see.", level="note", elements=self.restless))
        if ended:
            self.under_safari(tested)
        small = [c for c in latest.values() if c["id"] in tested and not c["inSentence"] and not c.get("roomy") and min(c["box"][2:]) < 24]
        if small:
            self.findings.append(Finding(
                "small", f"{count(len(small), 'control is', 'controls are')} smaller than a fingertip",
                f"Under 24 px on one side: {names(small)}.",
                "WCAG 2.2 asks for 24 by 24 px, or space around it; Apple recommends 44 by 44. Padding counts.",
                level="note", elements=small))

    def soon_gone(self, by):
        """A cookie notice along an edge, which people close. One that fills the screen keeps the page from being checked at all, so that is no note."""
        return bool(by.get("closes") and by.get("aside") and by["pinned"] and CONSENT.search(f"{by['selector']} {by['text']}"))

    def look_again(self, c, by, covered):
        """Once is not proof: a carousel moves, a header hides, a bar covers what happens to be behind it just then.
        Aim again, at this one alone, mid-screen. If something that stays put on the screen is still on top, try higher
        up and lower down too: only what is covered wherever the page can put it is covered."""
        p = self.phone
        top, bottom = p.zone()
        if by and by["id"] in covered and len(covered[by["id"]][1]) >= 3:
            y, h = (by.get("box") or (0, 0, 0, 0))[1::2]
            whole = p.on_screen(0, y)[1] <= top + 5 and p.on_screen(0, y + h)[1] >= bottom - 5
            if whole or not by["pinned"]:
                covered[by["id"]][1].append(c)  # the same thing in the way, proven three times already
                return
        proof, stood = None, []
        for place in (0.5, 0.25, 0.75):
            e = p.bring(c, place)
            x, y = p.on_screen(e["x"], e["y"]) if e and "x" in e else (0, 0)
            if not (top < y < bottom and 0 < x < p.size[0]):
                if proof:
                    continue
                self.restless.append(e or c)
                return
            if any(abs(y - before) < 25 for before in stood):
                continue  # the page goes no further
            stood.append(y)
            by = p.call("frameAt", e["id"])
            if not by:
                result = self.touch([(e, x, y)])[0]
                if result["result"] != "covered":
                    if result["result"] != "hit":
                        (self.silent if result["result"] == "lost" else self.restless).append(e)
                    return
                by = result["by"]
            if not proof:
                proof = by, e
                if by["id"] not in covered:
                    proof += self.shot(), [self.outline(e)] + ([self.outline(by, "cover")] if by.get("box") else [])
            if e["pinned"] or not by["pinned"]:
                break  # they move together, so another place shows nothing new
        by, e, *picture = proof
        if by["id"] not in covered:
            covered[by["id"]] = (by, [], *picture)
        covered[by["id"]][1].append(e)

    def touch(self, aim):
        """Touch each point with the page's own handlers held back, and say what each touch hit."""
        if not aim:
            return []
        p = self.phone
        p.call("arm", True)
        try:
            p.sim.tap_all([(x, y) for _, x, y in aim])
            p.call("arrived", len(aim))
            return p.call("touched", [[c["id"], c["x"], c["y"]] for c, _, _ in aim])
        finally:
            p.call("arm", False)

    def under_safari(self, tested):
        """The page scrolls no further. What is still behind Safari's bar never comes out."""
        p = self.phone
        view, (top, bottom) = p.call("view"), p.zone()
        stuck = []
        for c in p.call("controls"):
            x, y = p.on_screen(c["x"], c["y"], view)
            if c["id"] not in tested and bottom - 2 <= y <= p.size[1] and 0 < x < p.size[0]:
                stuck.append(c)
        # Much more page below means scrolling is locked, by a consent dialog for instance, and that is no fault.
        if stuck and view["contentHeight"] - view["scrollY"] - view["innerHeight"] < 120:
            self.findings.append(Finding(
                "under-safari", f"{count(len(stuck), 'control sits', 'controls sit')} under Safari's own bar",
                f"{names(stuck)} stayed behind the address bar all the way to the end of the page, so a touch there goes to Safari.",
                "Add padding-bottom: env(safe-area-inset-bottom) plus room for the bar, and size full-height layouts with 100dvh, not 100vh.",
                elements=stuck, shot=self.shot(), boxes=[self.outline(c) for c in stuck[:4]]))

    # ---- can you see what you type?

    def fields(self):
        p = self.phone
        self.load()
        todo = p.call("fields")
        cut = p.call("cut")
        if cut:
            e = p.bring(cut[0]) or cut[0]
            self.findings.append(Finding(
                "cut-off", f"The end of {count(len(cut), 'field')} is cut off",
                f"{names(cut)} {'is' if len(cut) == 1 else 'are'} wider than the panel around {'it' if len(cut) == 1 else 'them'}, by up to {max(c['over'] for c in cut)} px.",
                "Date and time fields: Safari on iPhone ignores box-sizing: border-box there and adds the padding on top of the width; "
                "appearance: none stops that. Other fields: give them max-width: 100%, or let the row wrap.",
                elements=cut, shot=self.shot(), boxes=[self.outline(e)]))
        self.counts["fields_found"] = len(todo)
        zoomed, hidden, over, unchecked = [], [], [], []
        covered = {(e["selector"], e["text"]) for f in self.findings if f.kind == "covered" for e in f.elements}
        unreached = []
        for name, first in list(self.named(todo).items())[:self.max_fields]:
            if name[:2] in covered:
                continue
            # Ids belong to a document, and a zoom makes us load a new one. Places in the list do not last either: a page
            # may hide a field while it scrolls.
            found = self.named(p.call("fields")).get(name)
            if not found:
                self.load()
                found = self.named(p.call("fields")).get(name)
            e = found and p.bring(found)
            x, y = p.on_screen(e["x"], e["y"]) if e and "x" in e else (0, 0)
            top, bottom = p.zone()
            if not (top < y < bottom and 0 < x < p.size[0]) or p.call("frameAt", e["id"]):
                unreached.append(first)
                continue
            now, keys = self.open_keyboard(e, x, y)
            if not keys:
                unchecked.append(e)  # said out loud below: skipping it in silence would look like a pass
                p.js("document.activeElement?.blur(), 1")
                continue
            self.counts["fields"] += 1
            edge = min(k[2] for k in keys.values())
            middle = p.on_screen(now["x"], now["y"], now)[1]
            if now["scale"] > 1.02:
                zoomed.append((now, None if zoomed else self.evidence(now)))
            if not (top - 1 <= middle <= edge):
                hidden.append((now, self.evidence(now)))
            elif now["by"]:
                over.append((now, self.evidence(now, now["by"])))
            if now["scale"] > 1.02:
                self.load()  # Safari does not zoom back out
            else:
                p.js("document.activeElement?.blur(), 1")
                time.sleep(0.6)
        if unreached:
            self.findings.append(Finding(
                "not-reached", f"{count(len(unreached), 'field')} could not be reached",
                f"{names(unreached)} did not come within reach by scrolling, so what happens while typing there is not checked.",
                "Fine if the page shows it later. Otherwise try it on a phone and see.", level="note", elements=unreached))
        if unchecked:
            self.findings.append(Finding(
                "no-keyboard", f"The keyboard did not open in {count(len(unchecked), 'field')}",
                f"Tapping {names(unchecked)} did not bring up the keyboard, so what happens while typing there is not checked.",
                "Fine if the field opens something of its own, such as a date picker. Otherwise tap it on a phone and see.",
                level="note" if self.counts["fields"] else "problem", elements=unchecked))
        if zoomed:
            sizes = sorted({f"{e['font']:g} px" for e, _ in zoomed})
            shot, boxes = zoomed[0][1]
            self.findings.append(Finding(
                "zoom", f"Safari zooms in when you tap {count(len(zoomed), 'field')}",
                f"Tapping {names([e for e, _ in zoomed])} zoomed the page to {zoomed[0][0]['scale']:.2f}×, and it stays zoomed. "
                f"The text there is {', '.join(sizes)}.",
                "Give inputs a font-size of at least 16px.",
                elements=[e for e, _ in zoomed], shot=shot, boxes=boxes))
        for e, (shot, boxes) in hidden:
            self.findings.append(Finding(
                "keyboard", "You cannot see what you type", f"With the keyboard open, {name(e)} is outside the part of the page you can see.",
                "Avoid position: fixed around the field, or place it from visualViewport while the keyboard is open.",
                elements=[e], shot=shot, boxes=boxes))
        for e, (shot, boxes) in over:
            self.findings.append(Finding(
                "typing-covered", "Something covers the field while you type",
                f"With the keyboard open, {name(e['by'])} is on top of {name(e)}.",
                f"Hide {e['by']['selector']} while a field has focus.", elements=[e, e["by"]], shot=shot, boxes=boxes))

    @staticmethod
    def named(fields):
        """The fields by selector, text and which of its kind it is, in the order of the page."""
        found = {}
        for f in fields:
            n = 1
            while (f["selector"], f["text"], n) in found:
                n += 1
            found[f["selector"], f["text"], n] = f
        return found

    def open_keyboard(self, e, x, y, patience=8):
        """Tap a field and wait until it has focus and the keyboard is up. Slow machines need seconds."""
        p = self.phone
        for _ in range(2):
            p.sim.tap(x, y)
            end = time.time() + patience
            while time.time() < end:
                time.sleep(0.5)
                if p.keys():
                    now = p.call("focused", e["id"])  # comes back once the page has stopped moving
                    if now and now["on"]:
                        return now, p.keys()
            again = p.call("where", e["id"])
            if not again:
                break
            x, y = p.on_screen(again["x"], again["y"])
        return None, None

    def evidence(self, e, by=None):
        return self.shot(), [self.outline(e, view=e)] + ([self.outline(by, "cover", e)] if by else [])
