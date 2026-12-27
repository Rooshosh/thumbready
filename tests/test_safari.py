"""The real thing: Safari in a simulator, against pages whose faults we know. Needs a Mac with Xcode.

    THUMBREADY_SAFARI=1 pytest tests/test_safari.py
"""
import functools
import http.server
import json
import os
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
    done = subprocess.run([sys.executable, "-m", "thumbready", *map(str, args)], text=True, capture_output=True, **kw)
    print(done.stdout, done.stderr)
    return done


@pytest.mark.parametrize("page, problems", [
    ("good", {}),
    ("broken", {"sideways": ["div.prices"], "covered": ["button.order", "div.badge"],
                "zoom": ['input[name="name"]', 'input[name="email"]']}),
    ("shell", {"under-safari": ["a", "a", "a"]}),
])
def test_check_finds_exactly_the_known_faults(site, tmp_path, page, problems):
    done = thumbready("check", f"{site}/{page}.html", "--keep", "--out", tmp_path)
    found = json.loads((tmp_path / "report.json").read_text())
    assert {f["kind"]: [e["selector"] for e in f["elements"]] for f in found["findings"] if f["level"] == "problem"} == problems
    assert done.returncode == bool(problems)
    assert all((tmp_path / f["shot"]).stat().st_size for f in found["findings"] if f["shot"])


def test_steps_use_the_page_like_a_customer(site, tmp_path):
    steps = (SITE / "order.steps").read_text().replace("{site}", site)
    done = thumbready("run", "-", "--keep", "--out", tmp_path, input=steps)
    assert done.returncode == 0
    assert (tmp_path / "order.png").exists()
