from unittest.mock import patch

from studio import render


def test_shutdown_is_safe_after_its_executor_has_already_stopped():
    with patch.object(render._executor, "submit", side_effect=RuntimeError("executor shutdown")):
        render.shutdown()


class FakeBrowser:
    def __init__(self):
        self.connected = True

    def is_connected(self):
        return self.connected


class FakePlaywright:
    def __init__(self, launched):
        self.launched = launched
        self.stopped = False
        self.chromium = self

    def launch(self):
        browser = FakeBrowser()
        self.launched.append(browser)
        return browser

    def stop(self):
        self.stopped = True


def _fake_playwright_factory(monkeypatch):
    launched, started = [], []

    def start():
        playwright = FakePlaywright(launched)
        started.append(playwright)
        return playwright

    monkeypatch.setattr(render, "sync_playwright", lambda: type("Starter", (), {"start": staticmethod(start)})())
    monkeypatch.setattr(render, "_browser", None)
    monkeypatch.setattr(render, "_playwright", None)
    return launched, started


def test_get_browser_reuses_a_connected_browser(monkeypatch):
    launched, _ = _fake_playwright_factory(monkeypatch)
    first = render._get_browser()
    assert render._get_browser() is first
    assert len(launched) == 1


def test_get_browser_relaunches_after_chromium_dies(monkeypatch):
    # A dead headless Chromium used to fail every render until Studio restarted,
    # freezing the panel on its last frame.
    launched, started = _fake_playwright_factory(monkeypatch)
    first = render._get_browser()
    first.connected = False

    second = render._get_browser()

    assert second is not first
    assert second.is_connected()
    assert len(launched) == 2
    assert started[0].stopped
