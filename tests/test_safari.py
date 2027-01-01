"""The real thing: Safari in a simulator, against pages whose faults we know. Needs a Mac with Xcode.

    THUMBREADY_SAFARI=1 pytest tests/test_safari.py
"""
import functools
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(not os.environ.get("THUMBREADY_SAFARI"), reason="set THUMBREADY_SAFARI=1 on a Mac")
SITE = Path(__file__).parent / "site"


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture(scope="module")
def site():
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=SITE))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}"
    server.shutdown()


def thumbready(*args, **kw):
    device = os.environ.get("THUMBREADY_DEVICE", "iPhone 17")
    done = subprocess.run([sys.executable, "-m", "thumbready", *map(str, args), "--device", device], text=True, capture_output=True, **kw)
    print(done.stdout, done.stderr)
    return done


@pytest.mark.parametrize("page, problems", [
    ("good", {}),
    ("address", {}),
    ("broken", {"sideways": ["div.prices"], "covered": ["button.order", "div.badge"],
                "zoom": ['input[name="name"]', 'input[name="email"]']}),
    ("shell", {"under-safari": ["a", "a", "a"]}),
    ("sticky", {"zoom": ['input[name="small"]']}),
    ("first-visit", {"opens-down": []}),
    ("chat", {}),
    ("dialog", {"covered": ["button.order", "dialog"]}),
    ("bar", {}),
    ("bar-end", {"covered": ["button", "button.send", "div.bar"]}),
    ("shop", {}),
    ("window", {"covered": ["button.order", "div.consent"]}),
    ("window-low", {"covered": ["button.order", "div.consent"]}),
    ("cards", {"covered": ["a.cake", "a.offers"], "cut-off": ['input[name="when"]']}),
])
def test_check_finds_exactly_the_known_faults(site, tmp_path, page, problems):
    done = thumbready("check", f"{site}/{page}.html", "--keep", "--out", tmp_path)
    found = json.loads((tmp_path / "report.json").read_text())
    assert {f["kind"]: [e["selector"] for e in f["elements"]] for f in found["findings"] if f["level"] == "problem"} == problems
    assert done.returncode == bool(problems)
    counts, out_of_reach = found["counts"], len(problems.get("under-safari", []))  # those are reported, not touched
    assert (counts["touched"] + out_of_reach, counts["fields"]) == (counts["found"], counts["fields_found"])
    assert all((tmp_path / f["shot"]).stat().st_size for f in found["findings"] if f["shot"])


def test_what_the_big_shop_systems_do_is_not_held_against_them(site, tmp_path):
    thumbready("check", f"{site}/shop.html", "--keep", "--out", tmp_path)
    found = json.loads((tmp_path / "report.json").read_text())
    assert {f["kind"]: [e["selector"] for e in f["elements"]] for f in found["findings"]} == {
        "covered": ["button.news", "div.cookies"], "small": ["a.tiny"]}
    assert found["counts"]["touched"] == 4  # not the links that only a screen reader meets


def test_a_banner_is_in_the_way_until_it_is_closed_and_every_check_is_a_first_visit(site, tmp_path):
    steps = tmp_path / "banner.steps"
    steps.write_text("tap text=accept cookies")
    url = f"{site}/banner.html"
    closed = thumbready("check", url, "--keep", "--out", tmp_path / "closed", "--before", steps)
    assert closed.returncode == 0
    met = thumbready("check", url, "--keep", "--out", tmp_path / "met")
    assert met.returncode == 1
    assert "5 controls cannot be tapped" in met.stdout and "div#banner" in met.stdout


def test_faults_are_found_when_the_first_steps_load_the_page_again(site, tmp_path):
    steps = tmp_path / "again.steps"
    steps.write_text(f"tap h1\nopen {site}/broken.html")
    done = thumbready("check", f"{site}/broken.html", "--keep", "--out", tmp_path, "--before", steps)
    assert "5 controls touched" in done.stdout and "landed on div.badge" in done.stdout


def test_a_page_that_does_not_load_is_not_a_pass(tmp_path):
    with socket.socket() as s:  # a port nobody listens on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    done = thumbready("check", f"http://127.0.0.1:{port}/", "--keep", "--out", tmp_path)
    assert done.returncode == 2
    assert "could not open" in done.stderr


def test_an_error_page_is_named_and_not_a_pass(site, tmp_path):
    done = thumbready("check", f"{site}/no-such-page.html", "--keep", "--out", tmp_path)
    assert done.returncode == 1
    assert "Error response" in done.stdout


def test_steps_use_the_page_like_a_customer(site, tmp_path):
    steps = (SITE / "order.steps").read_text().replace("{site}", site)
    done = thumbready("run", "-", "--keep", "--out", tmp_path, input=steps)
    assert done.returncode == 0
    assert (tmp_path / "order.png").exists()
