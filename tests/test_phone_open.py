"""Opening a page, with a Safari that does not answer for a while."""
import pytest

from thumbready import Problem, phone


class Clock:
    now = 0.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class Safari:
    """Silent until it has been asked `needed` times; each try to attach then costs ten seconds."""
    attached = False

    def __init__(self, clock, needed):
        self.clock, self.needed, self.asked = clock, needed, 0

    def open_url(self, url):
        self.asked += 1

    def attach(self):
        if self.asked >= self.needed:
            self.attached = True
            return True
        self.clock.sleep(10)
        return False

    def evaluate(self, expression, timeout=30):
        return "data:" not in expression

    def detach(self):
        self.attached = False


def opening(monkeypatch, needed):
    clock = Clock()
    monkeypatch.setattr(phone, "time", clock)
    safari = Safari(clock, needed)
    it = phone.Phone.__new__(phone.Phone)
    it.sim = it.inspector = safari
    it._page, it._attach, it.settle = 1, safari.attach, lambda: "open"
    return it, safari


def test_a_page_that_keeps_safari_busy_is_asked_for_once_more(monkeypatch):
    it, safari = opening(monkeypatch, 2)
    assert it.open("https://heavy.example/") == "open"
    assert safari.asked == 2


def test_a_page_that_never_opens_is_given_up_on(monkeypatch):
    it, safari = opening(monkeypatch, 9)
    with pytest.raises(Problem):
        it.open("https://heavy.example/")
    assert safari.asked == 2
