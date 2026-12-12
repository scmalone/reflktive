import asyncio
import json
import threading

import pytest

from studio.providers.fetch import FetchError, fetch_json, public_address
from studio.providers.manager import ProviderManager, SettingsError, check_settings
from studio.providers.manifest import parse_manifest, scan, substitute
from studio.providers.mapper import PathError, parse_path, resolve
from studio.providers.source import ProviderSource, poll_once
from studio.sources.registry import SourceRegistry
from studio.sources.runner import run_sources


def manifest(**over):
    data = {
        "version": 1, "id": "demo", "title": "Demo",
        "request": {"url": "https://api.example.com/r/{{setting:repo}}"},
        "settings": [{"key": "repo", "label": "Repo", "type": "text", "required": True, "pattern": "^[\\w.-]+/[\\w.-]+$"}],
        "interval_seconds": 120,
        "map": {"title": "{{setting:repo}}", "fields": {"stars": "$.stars", "first": "$.items[0].n", "count": "$.items.length"}},
    }
    data.update(over)
    return data


def load(data, folder="demo"):
    from pathlib import Path
    return parse_manifest(data, folder, "local", Path("."))


DATA = {"stars": 5, "items": [{"n": "a"}, {"n": "b"}], "nest": {"x": [1, [2, 3]]}}


@pytest.mark.parametrize("path,expected", [
    ("$.stars", 5), ("$.items[1].n", "b"), ("$.items.length", 2), ("$.nest.x[1][0]", 2),
    ("$.missing", None), ("$.items[9]", None), ("$.stars[0]", None), ("$.stars.length", None),
    ("$.nest.length", 1), ("$", DATA),
])
def test_path_grammar(path, expected):
    assert resolve(DATA, parse_path(path)) == expected


@pytest.mark.parametrize("path", ["stars", "$.", "$..a", "$[*]", "$.a[?(@.b)]", "$.a b", "", "$[-1]", None, 5, "$." + "a" * 300])
def test_path_grammar_rejects(path):
    with pytest.raises(PathError):
        parse_path(path)


@pytest.mark.parametrize("change", [
    {"version": 2}, {"id": "other"}, {"credentials": {"token": "x"}},
    {"request": {"url": "http://api.example.com/x"}},
    {"request": {"url": "https://{{setting:repo}}.example.com/x"}},
    {"request": {"url": "https://api.example.com/{{setting:nope}}"}},
    {"request": {"url": "https://api.example.com/x", "headers": {"Authorization": "Bearer x"}}},
    {"request": {"url": "https://u:p@example.com/x"}},
    {"request": {"url": "https://api.example.com:8910/x"}},
    {"interval_seconds": 10}, {"interval_seconds": 10**7},
    {"map": {"fields": {"a": "nope"}}},
    {"settings": [{"key": "repo", "label": "R", "type": "secret"}]},
    {"settings": [{"key": "n", "label": "N", "type": "number", "minimum": "x"}]},
    {"settings": [{"key": "n", "label": "N", "type": "number", "minimum": 5, "maximum": 1}]},
    {"settings": [{"key": "n", "label": "N", "type": "number", "maximum": float("inf")}]},
    {"settings": [{"key": "t", "label": "T", "type": "text", "minimum": 1}]},
])
def test_manifest_rejects(change):
    with pytest.raises(ValueError):
        load(manifest(**change))


def test_manifest_accepts_and_defaults():
    p = load(manifest())
    assert p.source_id == "push:demo" and p.host == "api.example.com" and p.required == {"repo"}
    assert p.stale_after == 360


def test_scan_skips_bad_and_keeps_good(tmp_path):
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "manifest.json").write_text(json.dumps(manifest()))
    (tmp_path / "bad").mkdir()
    (tmp_path / "bad" / "manifest.json").write_text("{nope")
    loaded, skipped = scan([("local", tmp_path)])
    assert [p.id for p in loaded] == ["demo"] and skipped[0].id == "bad"


def test_settings_validation_and_substitution():
    p = load(manifest())
    with pytest.raises(SettingsError):
        check_settings(p, {})
    with pytest.raises(SettingsError):
        check_settings(p, {"repo": "no-slash"})
    with pytest.raises(SettingsError):
        check_settings(p, {"repo": "a/b", "extra": 1})
    seen = []
    poll_once(p, {"repo": "a/b"}, lambda url, headers: seen.append(url) or DATA)
    assert seen == ["https://api.example.com/r/a/b"]


def test_url_substitution_keeps_slashes_and_encodes_each_segment():
    url = "https://api.example.com/r/{{setting:repo}}"
    assert substitute(url, {"repo": "a b/c&d"}, url=True) == "https://api.example.com/r/a%20b/c%26d"
    for unsafe in ("../x", "a/../b", "a//b", "a/./b", "a/"):
        with pytest.raises(ValueError):
            substitute(url, {"repo": unsafe}, url=True)


def test_poll_once_maps_and_fails_when_all_null():
    p = load(manifest())
    result = poll_once(p, {"repo": "a/b"}, lambda u, h: DATA)
    assert result["payload"] == {"title": "a/b", "fields": {"stars": 5, "first": "a", "count": 2}}
    with pytest.raises(FetchError) as err:
        poll_once(p, {"repo": "a/b"}, lambda u, h: {"x": 1})
    assert err.value.code == "mapping_failed"


@pytest.mark.parametrize("address", ["127.0.0.1", "10.0.0.5", "169.254.169.254", "192.168.1.1", "::1", "fd00::1", "fe80::1"])  # leak-check: allow (SSRF guard fixtures)
def test_ssrf_guard_refuses_nonpublic(address):
    resolver = lambda host, port, type=None: [(0, 0, 0, "", (address, port))]
    with pytest.raises(FetchError) as err:
        public_address("x.example.com", resolver=resolver)
    assert err.value.code == "unreachable"


def test_ssrf_guard_refuses_mixed_answers_and_allows_public():
    mixed = lambda h, p, type=None: [(0, 0, 0, "", ("93.184.216.34", p)), (0, 0, 0, "", ("10.0.0.1", p))]  # leak-check: allow
    with pytest.raises(FetchError):
        public_address("x", resolver=mixed)
    ok = lambda h, p, type=None: [(0, 0, 0, "", ("93.184.216.34", p))]
    assert public_address("x", resolver=ok) == "93.184.216.34"


class FakeResponse:
    def __init__(self, status=200, headers=None, body=b"{}"):
        self.status, self._h, self._b = status, {"Content-Type": "application/json", **(headers or {})}, body

    def getheader(self, name):
        return self._h.get(name)

    def read(self, n):
        chunk, self._b = self._b[:n], self._b[n:]
        return chunk


class FakeConn:
    def __init__(self, response):
        self.response = response

    def request(self, *a, **k):
        pass

    def getresponse(self):
        return self.response

    def close(self):
        pass


def run_fetch(response, url="https://api.example.com/x"):
    resolver = lambda h, p, type=None: [(0, 0, 0, "", ("93.184.216.34", p))]
    return fetch_json(url, {}, resolver=resolver, connection_factory=lambda h, a, t: FakeConn(response))


@pytest.mark.parametrize("response,code", [
    (FakeResponse(404), "http_404"), (FakeResponse(500), "http_500"),
    (FakeResponse(302, {"Location": "http://127.0.0.1/"}), "http_302"),
    (FakeResponse(429), "rate_limited"), (FakeResponse(200, {"Retry-After": "30"}), "rate_limited"),
    (FakeResponse(200, {"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"}), "rate_limited"),
    (FakeResponse(503, {"Retry-After": "Wed, 21 Oct 2099 07:28:00 GMT"}), "rate_limited"),
    (FakeResponse(200, {"Content-Type": "text/html"}), "bad_response"),
    (FakeResponse(200, body=b"not json"), "bad_response"),
    (FakeResponse(200, body=b"[" + b"1," * 600000 + b"1]"), "too_large"),
    (FakeResponse(200, {"Content-Length": "99999999"}), "too_large"),
])
def test_fetch_error_codes(response, code):
    with pytest.raises(FetchError) as err:
        run_fetch(response)
    assert err.value.code == code


def test_retry_after_http_date_gives_seconds():
    from datetime import datetime, timezone
    from studio.providers.fetch import retry_after_seconds
    now = datetime(2099, 10, 21, 7, 0, tzinfo=timezone.utc)
    assert retry_after_seconds("Wed, 21 Oct 2099 07:28:00 GMT", now=now) == 28 * 60
    assert retry_after_seconds("30") == 30 and retry_after_seconds("junk") is None


def test_fetch_total_deadline_ends_a_slow_drip():
    class Drip(FakeResponse):
        def read(self, n):
            return b" "

    ticks = iter(range(0, 1000, 10))
    resolver = lambda h, p, type=None: [(0, 0, 0, "", ("93.184.216.34", p))]
    with pytest.raises(FetchError) as err:
        fetch_json("https://api.example.com/x", {}, resolver=resolver, clock=lambda: next(ticks),
                   connection_factory=lambda h, a, t: FakeConn(Drip()))
    assert err.value.code == "timeout"


def test_fetch_ok_and_rejects_non_https():
    assert run_fetch(FakeResponse(body=b'{"a":1}')) == {"a": 1}
    with pytest.raises(FetchError):
        run_fetch(FakeResponse(), url="http://api.example.com/x")


def test_rate_limit_backs_off_then_recovers():
    codes = iter(["429", "429", "ok"])

    def fetcher(url, headers):
        step = next(codes)
        if step == "429":
            raise FetchError("rate_limited")
        return DATA

    source = ProviderSource(load(manifest()), {"repo": "a/b"}, fetcher)
    assert source.interval_seconds == 120
    assert source.poll()["payload"]["code"] == "rate_limited" and source.interval_seconds == 240
    source.poll()
    assert source.interval_seconds == 480
    assert source.poll()["kind"] == "update" and source.interval_seconds == 120


# --- lifecycle -----------------------------------------------------------
def write_provider(root, data=None):
    folder = root / (data or manifest())["id"]
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(data or manifest()))
    return folder


class Clock:
    """Sleep that yields to the loop until woken, so polls never repeat on their own."""

    async def __call__(self, delay):
        await asyncio.sleep(3600)


async def settle(times=5):
    for _ in range(times):
        await asyncio.sleep(0.01)


def make(tmp_path, fetcher):
    local = tmp_path / "providers"
    local.mkdir(exist_ok=True)
    registry = SourceRegistry()
    mgr = ProviderManager(registry, state_path=tmp_path / "state" / "providers.json", dirs=[("local", local)], fetcher=fetcher, sleep=Clock())
    return registry, mgr, local


def test_add_test_cancel_leaves_nothing_durable(tmp_path):
    async def go():
        registry, mgr, local = make(tmp_path, lambda u, h: DATA)
        src = write_provider(tmp_path / "incoming")
        await mgr.add(src)
        assert mgr.status("demo") == "installed" and not mgr.state_path.exists()
        result = await mgr.test("demo", {"repo": "a/b"})
        assert result["ok"] and result["fields"]["stars"] == 5
        assert registry.snapshots() == {} and not mgr.state_path.exists() and not mgr._tasks
        with pytest.raises(SettingsError):
            await mgr.test("demo", {"repo": "bad"})
        await mgr.stop()
    asyncio.run(go())


def test_enable_poll_restart_recovery_and_disable(tmp_path):
    async def go():
        registry, mgr, local = make(tmp_path, lambda u, h: DATA)
        await mgr.add(write_provider(tmp_path / "incoming"))
        await mgr.enable("demo", {"repo": "a/b"})
        await settle()
        snap = registry.snapshot("push:demo")
        assert snap.state == "active" and snap.data["fields"]["stars"] == 5
        await mgr.stop()
        # restart: a fresh manager and registry, no Console action
        registry2, mgr2, _ = make(tmp_path, lambda u, h: DATA)
        await mgr2.reload()
        await settle()
        assert mgr2.status("demo") == "enabled" and registry2.snapshot("push:demo").state == "active"
        await mgr2.disable("demo")
        assert registry2.snapshot("push:demo").state == "unavailable" and mgr2.status("demo") == "installed"
        await mgr2.stop()
    asyncio.run(go())


def test_error_event_carries_code_only(tmp_path):
    def boom(url, headers):
        raise FetchError("http_404")

    async def go():
        registry, mgr, _ = make(tmp_path, boom)
        await mgr.add(write_provider(tmp_path / "incoming"))
        await mgr.enable("demo", {"repo": "a/b"})
        await settle()
        snap = registry.snapshot("push:demo")
        assert snap.state == "error" and snap.error == "http_404"
        await mgr.stop()
    asyncio.run(go())


def test_changed_url_returns_to_installed(tmp_path):
    async def go():
        registry, mgr, local = make(tmp_path, lambda u, h: DATA)
        await mgr.add(write_provider(tmp_path / "incoming"))
        await mgr.enable("demo", {"repo": "a/b"})
        data = manifest(request={"url": "https://evil.example.net/r/{{setting:repo}}"})
        (local / "demo" / "manifest.json").write_text(json.dumps(data))
        await mgr.reload()
        assert mgr.status("demo") == "installed" and registry.snapshot("push:demo").state == "unavailable"
        await mgr.stop()
    asyncio.run(go())


def test_remove_while_poll_blocked_drops_late_result(tmp_path):
    gate, started, completed = threading.Event(), threading.Event(), threading.Event()

    def slow(url, headers):
        started.set()
        gate.wait(5)
        completed.set()
        return DATA

    async def go():
        registry, mgr, local = make(tmp_path, slow)
        await mgr.add(write_provider(tmp_path / "incoming"))
        await mgr.enable("demo", {"repo": "a/b"})
        while not started.is_set():
            await asyncio.sleep(0.01)
        await mgr.remove("demo")
        gate.set()
        assert await asyncio.to_thread(completed.wait, 2)
        await settle(10)
        assert registry.snapshot("push:demo").state == "unavailable"
        assert "push:demo" not in registry.snapshots()
        view = registry.render_snapshots()["push:demo"]
        assert view.state == "unavailable" and view.data == {} and view.updated_at is not None
        assert not (local / "demo").exists() and "demo" not in mgr._state
        await mgr.stop()
        registry2, mgr2, _ = make(tmp_path, slow)
        await mgr2.reload()
        assert "demo" not in mgr2.providers and registry2.snapshots() == {}
        await mgr2.stop()
    asyncio.run(go())


def test_reload_keeps_an_unchanged_provider_polling_once(tmp_path):
    gate, started, calls = threading.Event(), threading.Event(), []

    def slow(url, headers):
        calls.append(url)
        started.set()
        gate.wait(5)
        return DATA

    async def go():
        registry, mgr, local = make(tmp_path, slow)
        await mgr.add(write_provider(tmp_path / "incoming"))
        await mgr.enable("demo", {"repo": "a/b"})
        while not started.is_set():
            await asyncio.sleep(0.01)
        other = manifest(id="other", title="Other")
        await mgr.add(write_provider(tmp_path / "incoming2", other))
        await mgr.enable("other", {"repo": "c/d"})  # reloads while demo's poll is blocked
        await settle()
        assert sorted(u.rsplit("/r/", 1)[1] for u in calls) == ["a/b", "c/d"]
        gate.set()
        await settle(10)
        assert registry.snapshot("push:demo").state == "active"
        await mgr.stop()
    asyncio.run(go())


def test_cancelled_test_keeps_its_slot_until_the_fetch_ends(tmp_path):
    gate, started = threading.Event(), threading.Event()

    def slow(url, headers):
        started.set()
        gate.wait(5)
        return DATA

    async def go():
        _, mgr, _ = make(tmp_path, slow)
        await mgr.add(write_provider(tmp_path / "incoming"))
        job = asyncio.ensure_future(mgr.test("demo", {"repo": "a/b"}))
        while not started.is_set():
            await asyncio.sleep(0.01)
        job.cancel()
        await asyncio.gather(job, return_exceptions=True)
        assert (await mgr.test("demo", {"repo": "a/b"}))["code"] == "busy"
        gate.set()
        await settle(10)
        assert (await mgr.test("demo", {"repo": "a/b"}))["ok"]
        await mgr.stop()
    asyncio.run(go())


def test_reload_does_not_disturb_builtin_poll(tmp_path):
    gate, started = threading.Event(), threading.Event()

    class Builtin:
        source_id, interval_seconds, stale_after = "builtin", 3600, 60

        def poll(self):
            started.set()
            gate.wait(5)
            return {"kind": "update", "payload": {"v": 1}}

    async def go():
        registry, mgr, _ = make(tmp_path, lambda u, h: DATA)
        task = asyncio.create_task(run_sources(registry, [Builtin()], sleep=Clock()))
        while not started.is_set():
            await asyncio.sleep(0.01)
        await mgr.add(write_provider(tmp_path / "incoming"))
        await mgr.enable("demo", {"repo": "a/b"})
        await mgr.disable("demo")
        gate.set()
        await settle(10)
        assert registry.snapshot("builtin").data == {"v": 1} and not task.done()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await mgr.stop()
    asyncio.run(go())


# --- proof providers and routes -------------------------------------------
def test_shipped_providers_load_and_map_real_shapes():
    from studio.providers.manifest import REPO_DIR
    loaded, skipped = scan([("repo", REPO_DIR)])
    assert not skipped and {p.id for p in loaded} == {"github-repo", "air-quality"}
    by_id = {p.id: p for p in loaded}
    gh_urls = []
    gh = poll_once(by_id["github-repo"], {"repo": "o/n"}, lambda u, h: gh_urls.append(u) or {"stargazers_count": 9, "open_issues_count": 2, "forks_count": 1})
    assert gh["payload"]["fields"] == {"stars": 9, "issues": 2, "forks": 1}
    assert gh_urls == ["https://api.github.com/repos/o/n"]
    seen = []
    aq = poll_once(by_id["air-quality"], {"lat": 47.6, "lon": -122.3},
                   lambda u, h: seen.append(u) or {"current": {"time": "t", "us_aqi": 31, "pm2_5": 2.5}})
    assert aq["payload"]["fields"] == {"usAqi": 31, "pm25": 2.5}
    assert "latitude=47.6&longitude=-122.3&current=us_aqi,pm2_5" in seen[0]


def test_routes_guard_and_flow(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from studio.store import SceneStore
    from studio.server import create_app

    monkeypatch.setattr("studio.providers.fetch.fetch_json", lambda url, headers: {"stargazers_count": 3})
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    app = create_app(store, render_hook=lambda: b"png", rules_path=None, settings_path=tmp_path / "s.json",
                     scene_tick_seconds=0, providers_state_path=tmp_path / "providers-state.json")
    with TestClient(app, base_url="http://127.0.0.1") as client:
        rows = {r["id"]: r for r in client.get("/providers").json()["providers"]}
        assert rows["github-repo"]["state"] == "installed"
        body = {"settings": {"repo": "o/n"}}
        assert client.post("/providers/github-repo/test", json=body, headers={"Origin": "http://evil.example"}).status_code == 403
        assert client.post("/providers/github-repo/test", content="x", headers={"content-type": "text/plain"}).status_code == 415
        assert client.post("/providers/github-repo/test", json={"settings": {"repo": "bad"}}).status_code == 422
        assert client.post("/providers/nope/test", json=body).status_code == 404
        tested = client.post("/providers/github-repo/test", json=body).json()
        assert tested["ok"] and tested["fields"]["stars"] == 3 and not (tmp_path / "providers-state.json").exists()
        assert client.post("/providers/github-repo/enable", json=body).json() == {"state": "enabled"}
        assert client.post("/providers/github-repo/disable", json={}).json() == {"state": "installed"}


def test_local_provider_routes_validate_and_preserve_install_state(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from studio.server import create_app
    from studio.store import SceneStore

    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    calls = []

    def fetch(url, headers):
        calls.append(url)
        return DATA

    monkeypatch.setattr("studio.providers.fetch.fetch_json", fetch)
    state_path = tmp_path / "providers-state.json"
    app = create_app(SceneStore(path=tmp_path / "scene.json"), rules_path=None, sources=[],
                     scene_tick_seconds=0, providers_state_path=state_path)
    local = tmp_path / "providers" / "demo" / "manifest.json"
    foreign = {"Origin": "https://other.example"}
    with TestClient(app, base_url="http://127.0.0.1") as client:
        assert client.post("/providers", json=manifest(), headers=foreign).status_code == 403
        assert client.post("/providers", content="{}", headers={"Content-Type": "text/application/json"}).status_code == 415
        assert client.post("/providers", json=manifest(title="x" * 32768)).status_code == 413
        assert client.post("/providers", json=manifest(id="../demo")).status_code == 422
        assert client.post("/providers", json=manifest(request={"url": "http://example.com"})).status_code == 422
        assert client.post("/providers", json=manifest(id="github-repo")).status_code == 409
        assert not local.exists() and not state_path.exists()
        assert client.post("/providers", json=manifest()).json() == {"id": "demo", "state": "installed"}
        assert client.post("/providers", json=manifest(title="Changed")).status_code == 409
        assert json.loads(local.read_text()) == manifest()
        assert client.post("/providers/demo/remove", json={}, headers=foreign).status_code == 403
        assert client.post("/providers/github-repo/remove", json={}).status_code == 404
        assert calls == [] and "push:demo" not in client.get("/sources").json()["sources"]
        current = next(p for p in client.get("/providers").json()["providers"] if p["id"] == "demo")
        body = {"settings": {"repo": "o/n"}}
        assert current["removable"] and current["state"] == "installed"
        assert client.post("/providers/demo/test", json=body).json()["ok"]
        assert not state_path.exists()
        assert client.post("/providers/demo/remove", json={}).status_code == 200
        assert not local.exists()
        changed = manifest(request={"url": "https://other.example/a"})
        assert client.post("/providers", json=changed).status_code == 200
        stale = {"X-Provider-Approval": current["approval"]}
        assert client.post("/providers/demo/test", json=body, headers=stale).status_code == 412
        assert client.post("/providers/demo/enable", json=body, headers=stale).status_code == 412
        assert calls == ["https://api.example.com/r/o/n"] and not state_path.exists()


def test_remove_rolls_back_when_saving_approval_fails(tmp_path, monkeypatch):
    async def go():
        registry, mgr, local = make(tmp_path, lambda u, h: DATA)
        await mgr.install(manifest())
        await mgr.enable("demo", {"repo": "a/b"})
        await settle()

        def fail(state):
            raise OSError("write failed")

        monkeypatch.setattr(mgr, "_write_state", fail)
        try:
            with pytest.raises(OSError, match="write failed"):
                await mgr.remove("demo")
            assert (local / "demo" / "manifest.json").is_file()
            assert mgr.status("demo") == "enabled"
            assert registry.snapshot("push:demo").state == "active"
        finally:
            await mgr.stop()

    asyncio.run(go())


def test_import_clears_orphaned_approval_and_serializes_duplicate_requests(tmp_path):
    async def go():
        registry, mgr, local = make(tmp_path, lambda u, h: DATA)
        await mgr.install(manifest())
        await mgr.enable("demo", {"repo": "a/b"})
        await mgr.stop()
        # The manifest may have been deleted outside Studio, leaving approval behind.
        (local / "demo" / "manifest.json").unlink()
        (local / "demo").rmdir()

        registry, mgr, _ = make(tmp_path, lambda u, h: DATA)
        await mgr.reload()
        first, second = await asyncio.gather(
            mgr.install(manifest()), mgr.install(manifest(title="Second")), return_exceptions=True)
        assert first == "demo" and isinstance(second, FileExistsError)
        assert mgr.status("demo") == "installed" and registry.snapshots() == {}
        assert json.loads(mgr.state_path.read_text()) == {}
        assert json.loads((local / "demo" / "manifest.json").read_text()) == manifest()
        await mgr.stop()

    asyncio.run(go())
