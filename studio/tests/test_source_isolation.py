"""Contract guard (2026-09-22): sources have lazy first contact.

Importing `studio.sources.builtin` constructs every built-in source. None of
them may touch the machine or the network while doing so: priming belongs in
the first `poll()`. This test catches any psutil call made at import or
construction time.
"""
import importlib

import studio.sources.builtin as builtin
import studio.sources.system as system


class Recorder:
    def __init__(self):
        self.calls: list[str] = []

    def __getattr__(self, name):
        def record(*args, **kwargs):
            self.calls.append(name)
            return None

        return record


def test_builtin_import_and_construction_make_no_psutil_call(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(system, "psutil", recorder)
    try:
        importlib.reload(builtin)
        assert recorder.calls == []
    finally:
        monkeypatch.undo()
        importlib.reload(builtin)


def test_builtin_import_and_construction_fetch_no_status_page(monkeypatch):
    # U27: the service status source stores its fetch and fetches only in poll().
    import studio.sources.service_status as service_status

    calls = []
    monkeypatch.setattr(service_status.urllib.request, "urlopen", lambda *a, **k: calls.append(a))
    try:
        importlib.reload(builtin)
        assert calls == []
        assert any(isinstance(s, service_status.ServiceStatusSource) for s in builtin.BUILTIN_SOURCES)
    finally:
        monkeypatch.undo()
        importlib.reload(builtin)


def test_builtin_import_and_construction_fetch_no_news_feed(monkeypatch):
    # U25: the news source stores its fetch and fetches only in poll().
    import studio.sources.news as news

    calls = []
    monkeypatch.setattr(news.urllib.request, "urlopen", lambda *a, **k: calls.append(a))
    try:
        importlib.reload(builtin)
        assert calls == []
        assert any(isinstance(s, news.NewsSource) for s in builtin.BUILTIN_SOURCES)
    finally:
        monkeypatch.undo()
        importlib.reload(builtin)


def test_builtin_import_and_construction_fetch_no_espn_page(monkeypatch):
    # U28: the sports scores source stores its fetch and fetches only in poll().
    import studio.sources.sports_scores as sports_scores

    calls = []
    monkeypatch.setattr(sports_scores.urllib.request, "urlopen", lambda *a, **k: calls.append(a))
    try:
        importlib.reload(builtin)
        assert calls == []
        assert any(isinstance(s, sports_scores.SportsScoresSource) for s in builtin.BUILTIN_SOURCES)
    finally:
        monkeypatch.undo()
        importlib.reload(builtin)
