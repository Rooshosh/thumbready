import argparse
import re
import sys
import time
from pathlib import Path

from . import Problem, __version__, report, simulator, steps
from .check import Check
from .phone import Phone
from .simulator import DEFAULT_DEVICE, CutOff, Simulator, TimedOut


def folder(url):
    site = re.sub(r"[^a-z0-9.-]+", "-", url.split("//")[-1].lower()).strip("-")[:60]
    return Path("thumbready-report") / f"{site}-{time.strftime('%H%M%S')}"


def read(source):
    return sys.stdin.read() if source == "-" else Path(source).read_text()


def with_phone(args, work, first_visit=False):
    """`first_visit` work starts from nothing and submits nothing, so when a touch is cut off, or the simulator
    hangs, it can start over. Twice at most."""
    sim, running = Simulator.boot(args.device)
    sim.lock()
    try:
        sim.lift_stuck_finger()
        for last in (False, False, True) if first_visit else (True,):
            if first_visit:
                sim.forget_sites()
            phone = None
            try:
                phone = Phone(sim)
                return work(phone)
            except (CutOff, TimedOut) as e:
                if last:
                    raise type(e)(f"{e}. If this happens again, stop the simulator with `thumbready down` and try once more")
                what = "a touch was cut off halfway" if isinstance(e, CutOff) else "the simulator hangs"
                print(f"thumbready: {what}; restarting the simulator and starting the check over", flush=True)
            finally:
                if phone:
                    phone.close()
            sim.restart()  # the finger may still be down, and AXe does not always leave a record of it
    finally:
        if not running and not args.keep:
            sim.shutdown()


def cmd_check(args):
    out = args.out or folder(args.url)
    out.mkdir(parents=True, exist_ok=True)
    before = read(args.before) if args.before else None
    started = time.time()

    def work(phone):
        def log(doing):
            print(f"  {time.time() - started:4.0f} s  {doing}", flush=True)
        visits = []

        def prepare():
            """A check loads the page more than once, and a site may remember that its banner was closed."""
            visits.append(1)
            if before:
                try:
                    steps.Steps(phone, out).run(before)
                except Problem as e:
                    if len(visits) == 1 or isinstance(e, (CutOff, TimedOut)):
                        raise
        check = Check(phone, args.url, out, prepare, log, args.full)
        findings = check.run()
        page = report.write(out, args.url, check.page, phone.sim, phone.size, findings, check.counts)
        print(f"\n“{check.page['title']}” at {check.page['url']}")
        print(f"{report.verdict(findings)}: {report.summary(check.counts)}\n")
        for f in findings:
            print(f"{'✗' if f.level == 'problem' else '·'} {f.title}\n  {f.detail}\n  Fix: {f.fix}\n")
        if check.limited() and not args.full:
            print("Not all of this page was checked. `--full` checks the rest, however long it takes (20 minutes at most).\n")
        print(f"Report: {page}")
        return int(any(f.level == "problem" for f in findings))

    print(f"{args.device}, starting", flush=True)
    return with_phone(args, work, first_visit=True)


def cmd_run(args):
    text = read(args.steps)
    return with_phone(args, lambda phone: steps.Steps(phone, args.out or Path(".")).run(text)) or 0


def cmd_up(args):
    sim, running = Simulator.boot(args.device)
    print(f"{sim.model}, iOS {sim.version}, is {'already ' if running else ''}running. Stop it with `thumbready down`.")


def cmd_down(args):
    phones = [d for d in simulator.owned() if d["state"] != "Shutdown"]
    for d in phones:
        simulator.simctl("shutdown", d["udid"], check=False)
    if args.delete:
        phones = simulator.owned()
        for d in phones:
            simulator.simctl("delete", d["udid"])
    print(f"{'Deleted' if args.delete else 'Stopped'}: {', '.join(d['name'] for d in phones) or 'nothing'}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="thumbready", description="Check a website with real touches in real iOS Safari.")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    device = argparse.ArgumentParser(add_help=False)
    device.add_argument("--device", default=DEFAULT_DEVICE, help=f"an iPhone Xcode can simulate (default: {DEFAULT_DEVICE})")
    shared = argparse.ArgumentParser(add_help=False, parents=[device])
    shared.add_argument("--keep", action="store_true", help="leave the simulator running, so the next command starts at once")
    shared.add_argument("--out", type=Path, help="folder for the report and screenshots")

    p = commands.add_parser("check", parents=[shared], help="touch every control and open the keyboard in every field; exit 1 if something is in the way")
    p.add_argument("url")
    p.add_argument("--before", metavar="FILE", help="steps to run after each page load, such as closing a cookie banner")
    p.add_argument("--full", action="store_true", help="check all of a long page: no limit on controls and fields, and up to 20 minutes")
    p.set_defaults(work=cmd_check)
    p = commands.add_parser("run", parents=[shared], help="use a page step by step",
                            formatter_class=argparse.RawDescriptionHelpFormatter, epilog="steps:\n" + steps.HELP)
    p.add_argument("steps", help="a file with one step per line, or - for standard input")
    p.set_defaults(work=cmd_run)
    p = commands.add_parser("up", parents=[device], help="start the simulator and leave it running")
    p.set_defaults(work=cmd_up)
    p = commands.add_parser("down", help="stop the simulators thumbready started")
    p.add_argument("--delete", action="store_true", help="also delete them, freeing a few GB each")
    p.set_defaults(work=cmd_down)

    args = parser.parse_args(argv)
    if sys.platform != "darwin":
        print("thumbready: iOS Safari only runs on a Mac with Xcode", file=sys.stderr)
        return 2
    try:
        return args.work(args) or 0
    except Problem as e:
        print(f"thumbready: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
