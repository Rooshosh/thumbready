"""Everything that can be checked without a Mac."""
import json
import plistlib
import socket
import struct
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from thumbready import Problem, cli, report, simulator, steps
from thumbready.check import MAX_FIELDS, Check, Finding
from thumbready.inspector import Gone, connect
from thumbready.phone import Phone


class FakeSafari:
    """Speaks the simulator's side of the Web Inspector socket."""

    def __init__(self, path, answer):
        self.answer, self.target = answer, "page-1"
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(path)
        self.server.listen(1)
        threading.Thread(target=self.serve, daemon=True).start()

    def say(self, selector, **argument):
        body = plistlib.dumps({"__selector": selector, "__argument": argument}, fmt=plistlib.FMT_BINARY)
        self.conn.sendall(struct.pack(">I", len(body)) + body)

    def page_says(self, method, **params):
        self.say("_rpc_applicationSentData:", WIRDestinationKey=self.sender, WIRApplicationIdentifierKey="PID:7",
                 WIRMessageDataKey=json.dumps({"method": method, "params": params}).encode())

    def serve(self):
        self.conn, _ = self.server.accept()
        stream = self.conn.makefile("rb")
        while True:
            head = stream.read(4)
            if len(head) < 4:
                return
            frame = plistlib.loads(stream.read(struct.unpack(">I", head)[0]))
            selector, arg = frame["__selector"], frame["__argument"]
            if selector == "_rpc_getConnectedApplications:":
                self.say("_rpc_reportConnectedApplicationList:", WIRApplicationDictionaryKey={
                    "PID:7": {"WIRApplicationBundleIdentifierKey": "com.apple.mobilesafari"},
                    "PID:8": {"WIRApplicationBundleIdentifierKey": "com.example.other"}})
            elif selector == "_rpc_forwardGetListing:":
                assert arg["WIRApplicationIdentifierKey"] == "PID:7"
                self.say("_rpc_applicationSentListing:", WIRApplicationIdentifierKey="PID:7", WIRListingKey={
                    "1": {"WIRTypeKey": "WIRTypeWebPage", "WIRPageIdentifierKey": 1, "WIRURLKey": "https://example.com/"},
                    "2": {"WIRTypeKey": "WIRTypeJavaScript", "WIRPageIdentifierKey": 2}})
            elif selector == "_rpc_forwardSocketSetup:":
                self.sender = arg["WIRSenderKey"]
                self.page_says("Target.targetCreated", targetInfo={"targetId": self.target, "type": "page"})
            elif selector == "_rpc_forwardSocketData:":
                params = json.loads(arg["WIRSocketDataKey"])["params"]
                self.answer(self, params["targetId"], json.loads(params["message"]))

    def reply(self, number, **result):
        self.page_says("Target.dispatchMessageFromTarget", targetId=self.target,
                       message=json.dumps({"id": number, "result": result}))


@pytest.fixture
def safari():
    with tempfile.TemporaryDirectory() as folder:
        def start(answer):
            path = f"{folder}/s"
            fake = FakeSafari(path, answer)
            inspector = connect(path)
            pages = inspector.pages()
            assert [(p["page"], p["url"]) for p in pages] == [(1, "https://example.com/")]
            inspector.attach(pages[0])
            return fake, inspector
        yield start


def test_evaluate_returns_the_value(safari):
    _, inspector = safari(lambda s, target, m: s.reply(m["id"], result={"type": "number", "value": 42}))
    assert inspector.evaluate("6 * 7") == 42


def test_evaluate_awaits_a_promise(safari):
    def answer(s, target, m):
        if m["method"] == "Runtime.evaluate":
            s.reply(m["id"], result={"type": "object", "className": "Promise", "objectId": "p"})
        else:
            assert (m["method"], m["params"]["promiseObjectId"]) == ("Runtime.awaitPromise", "p")
            s.reply(m["id"], result={"type": "string", "value": "later"})
    assert safari(answer)[1].evaluate("later()") == "later"


def test_a_script_error_is_reported_as_one(safari):
    _, inspector = safari(lambda s, target, m: s.reply(
        m["id"], wasThrown=True, result={"type": "object", "objectId": "e", "description": "TypeError: no"}))
    with pytest.raises(Problem, match="TypeError: no"):
        inspector.evaluate("no()")


def test_commands_follow_the_page_to_its_new_process(safari):
    seen = []

    def answer(s, target, m):
        seen.append(target)
        if target == "page-1":  # navigate instead of answering
            s.target = "page-2"
            s.page_says("Target.didCommitProvisionalTarget", oldTargetId="page-1", newTargetId="page-2")
        else:
            s.reply(m["id"], result={"type": "boolean", "value": True})
    _, inspector = safari(answer)
    with pytest.raises(Gone, match="navigated"):
        inspector.evaluate("1")
    assert inspector.evaluate("1") is True
    assert seen == ["page-1", "page-2"]


def test_report_escapes_what_came_from_the_page(tmp_path):
    finding = Finding("covered", "<img src=x onerror=alert(1)>", "a & b", "fix", shot='x".png', boxes=[[0, 0, 201, 437, "cover"]])
    sim = SimpleNamespace(model="iPhone 17", version="27.0")
    page = report.write(tmp_path, "https://example.com/", {"title": "<b>Shop", "url": "https://example.com/?a=<b>"}, sim, (402, 874), [finding], {"touched": 1, "fields": 0, "found": 3})
    text = page.read_text()
    assert "<img src=x" not in text and "?a=<b>" not in text and "<b>Shop" not in text and "a &amp; b" in text and 'x&quot;.png' in text
    assert "left:0.00%;top:0.00%;width:50.00%;height:50.00%" in text
    assert "2 controls were not checked" in text
    assert json.loads((tmp_path / "report.json").read_text())["findings"][0]["kind"] == "covered"


def test_notes_alone_are_thumb_ready():
    assert report.verdict([Finding("small", "", "", "", level="note")]) == "Thumb-ready"
    assert report.verdict([Finding("zoom", "", "", "")]) == "1 problem"


class SlowPhone:
    """One text field, under 16 px, on a phone whose keyboard needs a while. `opens_after` counts looks at the screen."""
    size = (402, 874)
    documents = 1
    folded = False

    def __init__(self, opens_after):
        self.left, self.taps = opens_after, 0
        self.sim = SimpleNamespace(tap=self.tap, screenshot=lambda path: None)

    def tap(self, x, y):
        self.taps += 1

    def keys(self):
        self.left -= self.taps > 0
        return {"space": (200, 800, 780)} if self.left < 0 else {}

    def call(self, name, *args):
        field = {"id": 0, "selector": "input", "text": "", "x": 100, "y": 200, "box": [50, 190, 100, 20], "font": 14,
                 "scale": 1.14, "left": 0, "top": 0, "on": True, "by": None}
        return {"fields": [field], "cut": [], "frameAt": None, "focused": field, "where": field, "view": field}[name]

    def bring(self, e, to=None):
        return e

    def on_screen(self, x, y, view=None):
        return x, y + 62

    def zone(self):
        return 62, 780

    def open(self, url):
        pass

    def wake(self):
        pass

    def to_top(self):
        return 0

    def js(self, code):
        pass


@pytest.mark.parametrize("opens_after, expected", [(3, [("zoom", "problem")]), (10**9, [("no-keyboard", "problem")])])
def test_a_slow_keyboard_is_waited_for_and_a_missing_one_is_reported(monkeypatch, tmp_path, opens_after, expected):
    clock = [0.0]
    monkeypatch.setattr("time.time", lambda: clock[0])
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    check = Check(SlowPhone(opens_after), "http://x", tmp_path)
    check.fields()
    assert [(f.kind, f.level) for f in check.findings] == expected


class ManyFields:
    """Text fields whose keyboards open at once. `zoom` is a field index Safari zooms on."""
    size = (402, 874)
    documents = 1

    def __init__(self, n, zoom=None):
        self.fields = [{
            "id": i, "selector": f'input[name="f{i + 1}"]', "text": "", "x": 100, "y": 200,
            "box": [50, 190, 300, 40], "font": 13 if i == zoom else 16,
            "scale": 1.23 if i == zoom else 1, "left": 0, "top": 0, "on": True, "by": None,
        } for i in range(n)]
        self.sim = SimpleNamespace(tap=lambda *a: None, screenshot=lambda path: None)

    def keys(self):
        return {"space": (200, 800, 780)}

    def call(self, name, *args):
        if name == "fields":
            return self.fields
        if name in ("focused", "where"):
            return self.fields[args[0]]
        return None

    def bring(self, e):
        return e

    def on_screen(self, x, y, view=None):
        return x, y + 62

    def zone(self):
        return 62, 780

    def open(self, url):
        pass

    def js(self, code):
        pass


def freeze(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr("time.time", lambda: clock[0])
    monkeypatch.setattr("time.sleep", lambda s: clock.__setitem__(0, clock[0] + s))


@pytest.mark.parametrize("n, phrase", [
    (MAX_FIELDS, None),
    (MAX_FIELDS + 1, "1 field was not checked"),
    (MAX_FIELDS + 2, "2 fields were not checked"),
])
def test_fields_past_the_limit_are_said_to_be_unchecked(monkeypatch, tmp_path, n, phrase):
    assert MAX_FIELDS == 12  # README Limits states this number
    freeze(monkeypatch)
    check = Check(ManyFields(n), "http://x", tmp_path)
    check.fields()
    assert check.findings == []  # the limit is not a problem, so the check still passes
    assert (check.counts["fields"], check.counts["fields_found"]) == (min(n, MAX_FIELDS), n)
    counts = {**check.counts, "touched": n, "found": n}
    summary = report.summary(counts)
    assert report.verdict(check.findings) == "Thumb-ready"
    assert (phrase in summary) if phrase else "not checked" not in summary
    sim = SimpleNamespace(model="iPhone 17 Pro", version="27.0")
    page = report.write(tmp_path, "http://x/", {"title": "Fourteen fields", "url": "http://x/"}, sim, ManyFields.size, check.findings, counts)
    text = page.read_text()
    saved = json.loads((tmp_path / "report.json").read_text())
    assert "Thumb-ready" in text
    assert saved["counts"]["fields_found"] - saved["counts"]["fields"] == max(0, n - MAX_FIELDS)
    if phrase:
        assert phrase in text and phrase in f"{report.verdict(check.findings)}: {summary}"
    else:
        assert "not checked" not in text


def test_a_fault_in_a_checked_field_still_fails_when_later_fields_are_left_out(monkeypatch, tmp_path):
    freeze(monkeypatch)
    check = Check(ManyFields(MAX_FIELDS + 2, zoom=0), "http://x", tmp_path)
    check.fields()
    assert [(f.kind, f.level) for f in check.findings] == [("zoom", "problem")]
    assert report.verdict(check.findings) == "1 problem"
    assert "2 fields were not checked" in report.summary({**check.counts, "touched": 14, "found": 14})


@pytest.mark.parametrize("answer, expected, touched", [
    ("hit", [], 1), ("lost", [("no-answer", "problem")], 0), ("moved", [("moving", "note")], 0)])
def test_a_control_that_gave_no_verdict_is_not_a_pass(tmp_path, answer, expected, touched):
    button = {"id": 0, "selector": "button", "text": "Order", "x": 100, "y": 200, "box": [50, 180, 100, 40], "inSentence": False}
    replies = {"controls": [button], "frameAt": None, "arm": 1, "arrived": 1, "where": button,
               "view": {"scrollY": 0, "innerHeight": 700, "contentHeight": 700, "scale": 1, "left": 0, "top": 0}}
    phone = SlowPhone(0)
    phone.sim.tap_all = lambda points: None
    phone.call = lambda name, *args: [{"id": i, "result": answer} for i, _, _ in args[0]] if name == "touched" else replies[name]
    check = Check(phone, "http://x", tmp_path)
    check.controls()
    assert [(f.kind, f.level) for f in check.findings] == expected
    assert (check.counts["touched"], check.counts["found"]) == (touched, 1)


@pytest.mark.parametrize("failures, works", [(1, True), (3, False)])
def test_a_drag_cut_short_is_repeated(monkeypatch, failures, works):
    runs = []

    def run(args, **kw):
        runs.append(args)
        ok = len(runs) > failures
        return SimpleNamespace(returncode=0 if ok else 1, stdout="", stderr="" if ok else "Error: Input stopped. Some input may have been sent")
    monkeypatch.setattr(simulator, "run", run)
    monkeypatch.setattr("time.sleep", lambda s: None)
    sim = simulator.Simulator.__new__(simulator.Simulator)
    sim._axe, sim.udid = "axe", "U"
    if works:
        sim.drag(0, 500, 0, 100)
        assert len(runs) == 2
    else:
        with pytest.raises(Problem, match="Input stopped"):
            sim.drag(0, 500, 0, 100)


def test_a_finger_left_down_by_a_cut_off_run_is_lifted(monkeypatch, tmp_path):
    folder = tmp_path / f"axe-hid-{simulator.os.getuid()}"
    folder.mkdir()
    ours, other = folder / "a.quarantine.json", folder / "b.quarantine.json"
    ours.write_text('{"simulatorUDID": "OURS"}')
    other.write_text('{"simulatorUDID": "SOMEONE-ELSE"}')
    (folder / "c.quarantine.json").write_text("not json")
    calls = []
    monkeypatch.setattr(simulator, "temporary_folders", lambda: [tmp_path, tmp_path])
    monkeypatch.setattr(simulator, "simctl", lambda *a, **kw: calls.append((a[0], ours.exists())))
    sim = simulator.Simulator.__new__(simulator.Simulator)
    sim.udid = "OURS"
    sim.axe = lambda *a: calls.append((a[-2], ours.exists()))
    sim.lift_stuck_finger()
    assert calls == [("shutdown", True), ("boot", False), ("bootstatus", False), ("--hardware-keyboard", False)]  # the record goes only once the phone is off
    assert other.exists()
    calls.clear()
    sim.lift_stuck_finger()
    assert calls == []


def test_the_phone_gets_the_newest_ios_it_can_run(monkeypatch):
    def runtime(version, *phones, platform="iOS"):
        return {"version": version, "identifier": f"com.apple.CoreSimulator.SimRuntime.{platform}-{version.replace('.', '-')}",
                "isAvailable": True, "supportedDeviceTypes": [{"name": p, "identifier": p} for p in phones]}
    listed = {"runtimes": [runtime("26.10", "iPhone 17"), runtime("27.0", "iPhone 17", "iPhone 16"), runtime("26.9", "iPhone 17"),
                           runtime("27.1", "iPhone Duo"), runtime("28.0", "Apple Watch", platform="watchOS")]}
    monkeypatch.setattr(simulator, "simctl", lambda *args: SimpleNamespace(stdout=json.dumps(listed)))
    assert simulator.newest_runtime("iPhone 17")["version"] == "27.0"
    assert simulator.newest_runtime("iPhone Duo")["version"] == "27.1"
    with pytest.raises(Problem, match="iPhone 16, iPhone 17, iPhone Duo"):
        simulator.newest_runtime("iPhone 99")


@pytest.mark.parametrize("command, error, tries, works", [
    ("describe-ui", "Accessibility preparation deadline expired after framework loading", 2, True),
    ("tap", "Error: deadline expired", 1, False),
    ("tap", "Error: The input was refused. No input was sent.", 2, True),
    ("batch", "Step 2 failed: The input was refused. No input was sent.", 1, False),
    ("draw", "AXe lost contact with its input service, so the result is unknown.", 1, False),
    ("batch", "Step 3 failed: [tap]\nInput stopped. Some input may have been sent", 1, False)])
def test_only_what_is_harmless_twice_is_repeated(monkeypatch, command, error, tries, works):
    calls = []

    def run(args, **kw):
        calls.append(args)
        return SimpleNamespace(returncode=len(calls) == 1, stderr=error, stdout="")
    monkeypatch.setattr(simulator, "run", run)
    monkeypatch.setattr("time.sleep", lambda s: None)
    sim = simulator.Simulator.__new__(simulator.Simulator)
    sim.udid, sim._axe = "OURS", "axe"
    if works:
        sim.axe(command)
    else:
        with pytest.raises(simulator.CutOff if "Input stopped" in error or "unknown" in error else Problem):
            sim.axe(command)
    assert len(calls) == tries


@pytest.mark.parametrize("first_visit, cuts, tries, works", [(True, 1, 2, True), (True, 2, 3, True), (True, 3, 3, False), (False, 1, 1, False)])
def test_a_check_starts_over_twice_after_a_cut_off_touch_and_a_run_never_does(monkeypatch, first_visit, cuts, tries, works):
    restarts = []
    sim = SimpleNamespace(lock=lambda: None, lift_stuck_finger=lambda: None, forget_sites=lambda: None, shutdown=lambda: None,
                          restart=lambda: restarts.append(1))
    monkeypatch.setattr(cli.Simulator, "boot", lambda device: (sim, True))
    monkeypatch.setattr(cli, "Phone", lambda sim: SimpleNamespace(close=lambda: None))
    seen = []

    def tap(text):
        seen.append(text)
        if len(seen) <= cuts:
            raise (simulator.TimedOut if len(seen) == 2 else simulator.CutOff)("cut off or hanging")

    def work(phone):  # through the steps, which add the line number and must not hide what kind of error it was
        s = steps.Steps(phone, None)
        s.do_tap = tap
        s.run("tap button")
        return "done"
    args = SimpleNamespace(device="iPhone 17", keep=True)
    if works:
        assert cli.with_phone(args, work, first_visit) == "done"
    else:
        with pytest.raises(simulator.CutOff, match="line 1"):
            cli.with_phone(args, work, first_visit)
    assert (len(seen), len(restarts)) == (tries, tries - 1)


def test_a_hanging_simulator_is_not_waited_for_all_day(monkeypatch):
    calls = []

    def run(args, **kw):
        calls.append(args)
        raise simulator.TimedOut("did not finish in 60 s")
    monkeypatch.setattr(simulator, "run", run)
    monkeypatch.setattr("time.sleep", lambda s: None)
    sim = simulator.Simulator.__new__(simulator.Simulator)
    sim.udid, sim._axe = "OURS", "axe"
    for command, tries in (("settings", 5), ("describe-ui", 2), ("tap", 1)):
        calls.clear()
        with pytest.raises(simulator.TimedOut):
            sim.axe(command)
        assert len(calls) == tries


def test_steps_name_the_line_that_failed():
    with pytest.raises(Problem, match="line 3: there is no step called 'click'"):
        steps.Steps(None, Path(".")).run("# a comment\n\nclick button")


@pytest.mark.parametrize("labels, showing", [(["q", "space"], True), (["1", "2"], True), ([".", "/", ".com", "return"], True), (["Buy", "Menu"], False)])
def test_every_kind_of_keyboard_is_recognised(labels, showing):
    keys = [{"type": "Button", "id": "", "label": label, "frame": (i * 40, 600, 38, 40)} for i, label in enumerate(labels)]
    phone = SimpleNamespace(size=(402, 874), sim=SimpleNamespace(elements=lambda: keys))
    assert bool(Phone.keys(phone)) == showing


@pytest.mark.parametrize("error, works", [("ReferenceError: Can't find variable: __thumbready", True), ("TypeError: null is not an object", False)])
def test_a_page_replaced_at_the_wrong_moment_is_asked_again(error, works):
    phone, answers = Phone.__new__(Phone), ["new", Problem(error), "new", 42]
    phone.documents = 0

    def js(code):
        answer = answers.pop(0)
        if isinstance(answer, Problem):
            raise answer
        return answer
    phone.js = js
    if works:
        assert (phone.call("view"), phone.documents) == (42, 2)
    else:
        with pytest.raises(Problem):
            phone.call("view")


def test_a_field_is_not_skipped_or_counted_twice_when_the_page_hides_another(monkeypatch, tmp_path):
    freeze(monkeypatch)
    phone, tapped = ManyFields(4), []
    phone.sim.tap = lambda x, y: tapped.append(phone.aim)

    def bring(e):
        phone.aim = e["selector"]
        phone.shown = phone.fields[1:]  # scrolling away from the top hides the first
        return e
    phone.shown, phone.bring, real = phone.fields, bring, phone.call
    phone.call = lambda name, *args: phone.shown if name == "fields" else real(name, *args)
    check = Check(phone, "http://x", tmp_path)
    check.fields()
    assert tapped == [f["selector"] for f in phone.fields]
    assert (check.counts["fields"], check.findings) == (4, [])


def test_a_field_out_of_reach_is_said_to_be_so(monkeypatch, tmp_path):
    freeze(monkeypatch)
    phone = ManyFields(2)
    phone.on_screen = lambda x, y, view=None: (x, 2000)
    check = Check(phone, "http://x", tmp_path)
    check.fields()
    assert [(f.kind, f.level, len(f.elements)) for f in check.findings] == [("not-reached", "note", 2)]


@pytest.mark.parametrize("full, opened, limited", [(False, MAX_FIELDS, True), (True, MAX_FIELDS + 5, False)])
def test_full_lifts_the_limits_and_a_limited_check_knows_it(monkeypatch, tmp_path, full, opened, limited):
    freeze(monkeypatch)
    check = Check(ManyFields(MAX_FIELDS + 5), "http://x", tmp_path, full=full)
    check.fields()
    assert (check.counts["fields"], check.limited()) == (opened, limited)


@pytest.mark.parametrize("places, hash, expected", [
    ([0], "", []), ([4086, 0], "", [("opens-down", "problem")]), ([4086, 4086], "", [("opens-down", "note")]), ([4086], "#visit", [])])
def test_a_page_that_opens_in_the_wrong_place_is_told_from_one_that_means_to(tmp_path, places, hash, expected):
    phone, left = SlowPhone(0), list(places)
    phone.open = lambda url: setattr(phone, "at", left.pop(0))
    phone.call = lambda name: {"scrollY": phone.at}
    phone.js = lambda code: hash
    check = Check(phone, "http://x", tmp_path)
    check.first_visit()
    assert [(f.kind, f.level) for f in check.findings] == expected
    assert not left
