"""U27 service status overlay: pages, toast text, and the server overlay
with its two Console switches. Payloads are synthetic."""
import json

import pytest
from fastapi.testclient import TestClient

from studio import service_alert as sa
from studio.display import DEFAULT_SETTINGS, InvalidOpError, load_settings, validate_setting
from studio.events import Event
from studio.server import create_app
from studio.sources import SourceRegistry
from studio.store import SceneStore
from studio.tests.test_display import FakeClock

NOW = 100_000.0


def svc(label, state="operational", title=None):
    return {"label": label, "state": state, "title": title}


def provider(name, host, rows, **times):
    entry = {"name": name, "host": host, "ok": True, "error": None,
             "failing_since": None, "alert_since": None, "major_since": None,
             "resolved_at": None, "resolved_title": None, "services": rows}
    entry.update(times)
    return entry


def payload(claude_rows=None, openai_rows=None, claude_times=None, openai_times=None):
    return {"providers": {
        "claude": provider("Claude", "status.claude.com",
                           claude_rows or [svc("Claude API"), svc("Claude Code")], **(claude_times or {})),
        "openai": provider("OpenAI", "status.openai.com",
                           openai_rows or [svc("Codex API"), svc("CLI")], **(openai_times or {})),
    }}


def test_healthy_payload_draws_nothing():
    assert sa.alert_view(payload(), NOW) is None
    assert sa.overlay_html(payload(), NOW) == ""
    assert sa.toast_text(payload(), NOW, 30) is None


@pytest.mark.parametrize("bad", [None, {}, {"providers": []}, {"providers": {"x": "y"}}, "text"])
def test_malformed_payload_draws_nothing(bad):
    assert sa.alert_view(bad, NOW) is None
    assert sa.toast_text(bad, NOW, 30) is None


def test_major_page_names_worst_service_title_age_and_others():
    data = payload(
        claude_rows=[svc("Claude API", "major", "Elevated errors for multiple models"),
                     svc("Claude Code", "partial")],
        claude_times={"alert_since": NOW - 38 * 60 - 5, "major_since": NOW - 10},
    )
    assert sa.alert_view(data, NOW) == [{
        "tone": "major", "kicker": "Claude API", "word": "Major outage",
        "title": "Elevated errors for multiple models",
        "meta": "38 min · also Claude Code", "badge": None,
    }]


@pytest.mark.parametrize("state, tone, word", [
    ("partial", "warn", "Partial outage"),
    ("degraded", "warn", "Degraded"),
    ("maintenance", "maint", "Maintenance"),
    ("unheard_of", "warn", "Degraded"),
])
def test_every_non_operational_state_shows(state, tone, word):
    page = sa.alert_view(payload(openai_rows=[svc("Codex API", state), svc("CLI")]), NOW)[0]
    assert (page["tone"], page["word"], page["kicker"]) == (tone, word, "Codex API")


def test_missing_title_points_at_the_status_host():
    page = sa.alert_view(payload(openai_rows=[svc("Codex API", "degraded"), svc("CLI")]), NOW)[0]
    assert page["title"] == "See status.openai.com"
    assert page["meta"] == ""  # no alert_since, no others


def test_worst_service_leads_even_when_listed_second():
    page = sa.alert_view(payload(claude_rows=[svc("Claude API", "maintenance"),
                                              svc("Claude Code", "major", "Code down")]), NOW)[0]
    assert (page["kicker"], page["title"], page["meta"]) == ("Claude Code", "Code down", "also Claude API")


def test_pages_sort_by_severity_then_unknown_then_resolved():
    data = {"providers": {
        "a": provider("A", "a.example", [svc("A1", "degraded")]),
        "b": provider("B", "b.example", [svc("B1", "major")]),
        "c": provider("C", "c.example", [svc("C1")], resolved_at=NOW - 60),
        "d": provider("D", "d.example", [svc("D1")], failing_since=NOW - 1000, ok=False),
    }}
    assert [p["kicker"] for p in sa.alert_view(data, NOW)] == ["B1", "A1", "D", "C"]


@pytest.mark.parametrize("seconds, text", [
    (0, "now"), (59, "now"), (60, "1 min"), (3599, "59 min"),
    (3600, "1 h"), (3659, "1 h"), (3660, "1 h 1 min"), (3600 + 5 * 60, "1 h 5 min"), (-5, "now"),
])
def test_age_text(seconds, text):
    assert sa.age_text(seconds) == text


@pytest.mark.parametrize("failing_for, badge", [(299, None), (300, "5 min old"), (6 * 60, "6 min old")])
def test_badge_on_an_alert_whose_provider_is_failing(failing_for, badge):
    data = payload(openai_rows=[svc("Codex API", "major"), svc("CLI")],
                   openai_times={"failing_since": NOW - failing_for, "ok": False})
    assert sa.alert_view(data, NOW)[0]["badge"] == badge


@pytest.mark.parametrize("failing_for, shown", [(899, False), (900, True)])
def test_unknown_after_fifteen_minutes_of_failing_while_healthy(failing_for, shown):
    data = payload(openai_times={"failing_since": NOW - failing_for, "ok": False})
    pages = sa.alert_view(data, NOW)
    if not shown:
        assert pages is None
        return
    assert pages == [{"tone": "unknown", "kicker": "OpenAI", "word": "Status unknown",
                      "title": "Can't reach status.openai.com", "meta": "15 min", "badge": None}]


def test_unknown_with_no_data_ever():
    data = {"providers": {"openai": provider("OpenAI", "status.openai.com", [],
                                             failing_since=NOW - 1000, ok=False)}}
    assert sa.alert_view(data, NOW)[0]["word"] == "Status unknown"


@pytest.mark.parametrize("ago, meta", [(0, "just now"), (120, "2 min ago"), (299, "4 min ago"), (300, None)])
def test_resolved_line_holds_five_minutes(ago, meta):
    data = payload(claude_times={"resolved_at": NOW - ago, "resolved_title": "Elevated errors"})
    pages = sa.alert_view(data, NOW)
    if meta is None:
        assert pages is None
        return
    assert pages == [{"tone": "resolved", "kicker": "Claude", "word": "Resolved",
                      "title": "Elevated errors", "meta": meta, "badge": None}]


@pytest.mark.parametrize("since_ago, meta", [(59, "now"), (60, "1 min"), (3599, "59 min"), (3600, "1 h")])
def test_alert_meta_age_boundaries(since_ago, meta):
    data = payload(openai_rows=[svc("Codex API", "degraded"), svc("CLI")],
                   openai_times={"alert_since": NOW - since_ago})
    assert sa.alert_view(data, NOW)[0]["meta"] == meta


@pytest.mark.parametrize("failing_for, word", [(899, "Resolved"), (900, "Status unknown")])
def test_failing_long_enough_outranks_an_open_resolved_hold(failing_for, word):
    data = payload(claude_times={"resolved_at": NOW - 60, "resolved_title": "Elevated errors",
                                 "failing_since": NOW - failing_for, "ok": False})
    assert sa.alert_view(data, NOW)[0]["word"] == word


@pytest.mark.parametrize("silent_for, badge", [(299, None), (300, "5 min old")])
def test_a_silent_source_badges_the_alert_like_a_failing_one(silent_for, badge):
    data = payload(claude_rows=[svc("Claude API", "major"), svc("Claude Code")])
    assert sa.alert_view(data, NOW, updated_at=NOW - silent_for)[0]["badge"] == badge


def test_a_silent_source_goes_unknown_after_fifteen_minutes():
    pages = sa.alert_view(payload(), NOW, updated_at=NOW - 900)
    assert [(p["kicker"], p["word"]) for p in pages] == [("Claude", "Status unknown"), ("OpenAI", "Status unknown")]
    assert sa.alert_view(payload(), NOW, updated_at=NOW - 899) is None


def test_resolved_without_title_uses_first_service():
    data = payload(claude_times={"resolved_at": NOW - 60})
    assert sa.alert_view(data, NOW)[0]["title"] == "Claude API"


def test_paging_cuts_every_ten_seconds_from_wall_clock():
    data = payload(claude_rows=[svc("Claude API", "major"), svc("Claude Code")],
                   openai_rows=[svc("Codex API", "degraded"), svc("CLI")])
    base = 1_000_000.0  # a multiple of 10 and of 20
    kicker = lambda t: sa.page_for(sa.alert_view(data, t), t)["kicker"]
    assert [kicker(base), kicker(base + 9.9), kicker(base + 10), kicker(base + 20)] == [
        "Claude API", "Claude API", "Codex API", "Claude API"]


def test_overlay_html_escapes_once_and_carries_tone_and_badge():
    data = payload(openai_rows=[svc("Codex API", "partial", "<b>Codex</b> & co"), svc("CLI")],
                   openai_times={"failing_since": NOW - 400, "ok": False, "alert_since": NOW - 120})
    markup = sa.overlay_html(data, NOW)
    assert markup.startswith('<div class="status-alert tone-warn">')
    assert '<div class="state-pill status-badge">6 min old</div>' in markup
    assert '<div class="status-title">&lt;b&gt;Codex&lt;/b&gt; &amp; co</div>' in markup
    assert '<div class="status-meta">2 min</div>' in markup
    assert "&amp;amp;" not in markup


def test_overlay_html_omits_empty_meta():
    markup = sa.overlay_html(payload(openai_rows=[svc("Codex API", "degraded"), svc("CLI")]), NOW)
    assert "status-meta" not in markup and "status-badge" not in markup


@pytest.mark.parametrize("since_ago, text", [
    (0, "Claude API · major outage · Elevated errors"),
    (29.9, "Claude API · major outage · Elevated errors"),
    (30, None),
])
def test_toast_window(since_ago, text):
    data = payload(claude_rows=[svc("Claude API", "major", "Elevated errors"), svc("Claude Code")],
                   claude_times={"major_since": NOW - since_ago})
    assert sa.toast_text(data, NOW, 30) == text


def test_toast_omits_a_missing_title_and_needs_major_since():
    rows = [svc("Codex API", "major"), svc("CLI")]
    assert sa.toast_text(payload(openai_rows=rows, openai_times={"major_since": NOW}), NOW, 30) == \
        "Codex API · major outage"
    assert sa.toast_text(payload(openai_rows=rows), NOW, 30) is None


# --- settings and the server overlay ---


def test_status_switches_default_on_and_validate():
    assert DEFAULT_SETTINGS["status_alert_enabled"] is True
    assert DEFAULT_SETTINGS["status_toast_enabled"] is True
    assert validate_setting("status_alert_enabled", False) is False
    with pytest.raises(InvalidOpError):
        validate_setting("status_toast_enabled", "off")


def test_status_switches_load_from_settings_file(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"status_alert_enabled": False, "status_toast_enabled": False}))
    loaded = load_settings(path)
    assert loaded["status_alert_enabled"] is False and loaded["status_toast_enabled"] is False


def _client(tmp_path, clock):
    store = SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None)
    registry = SourceRegistry(clock=clock)
    app = create_app(store, render_hook=lambda: b"png", source_registry=registry, rules_path=None,
                     settings_path=tmp_path / "settings.json", scene_tick_seconds=0)
    return TestClient(app, base_url="http://127.0.0.1"), registry


def _push(registry, data, at):
    registry.ingest(Event(source_id="service_status", kind="update", at=at, payload=data))


def test_render_draws_overlay_and_red_toast_then_switches_remove_them(tmp_path):
    clock = FakeClock(NOW)
    client, registry = _client(tmp_path, clock)
    assert "status-alert" not in client.get("/render").text
    _push(registry, payload(claude_rows=[svc("Claude API", "major", "Elevated errors"), svc("Claude Code")],
                            claude_times={"alert_since": NOW - 60, "major_since": NOW - 5}), NOW)
    page = client.get("/render").text
    assert '<div class="status-alert tone-major">' in page
    assert '<div class="work-toast status-toast">Claude API · major outage · Elevated errors</div>' in page
    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "setDisplaySetting", "key": "status_toast_enabled", "value": False})
        assert ws.receive_json()["display"]["alerts"]["status_toast_enabled"] is False
        page = client.get("/render").text
        assert "status-toast" not in page and "status-alert" in page
        ws.send_json({"type": "setDisplaySetting", "key": "status_alert_enabled", "value": False})
        assert ws.receive_json()["display"]["alerts"]["status_alert_enabled"] is False
    assert "status-alert" not in client.get("/render").text
    saved = json.loads((tmp_path / "settings.json").read_text())
    assert saved["status_alert_enabled"] is False and saved["status_toast_enabled"] is False


def test_healthy_payload_renders_no_overlay(tmp_path):
    client, registry = _client(tmp_path, FakeClock(NOW))
    _push(registry, payload(), NOW)
    page = client.get("/render").text
    assert "status-alert" not in page and "status-toast" not in page


def test_status_toast_takes_the_strip_over_the_agent_work_toast(tmp_path):
    clock = FakeClock(NOW)
    client, registry = _client(tmp_path, clock)
    registry.ingest(Event(source_id="agent:test:demo", kind="done", at=NOW - 1))
    assert "finished work" in client.get("/render").text
    _push(registry, payload(claude_rows=[svc("Claude API", "major"), svc("Claude Code")],
                            claude_times={"major_since": NOW - 1}), NOW)
    page = client.get("/render").text
    assert page.count('class="work-toast') == 1
    assert '<div class="work-toast status-toast">Claude API · major outage</div>' in page


def test_stale_snapshot_badges_the_headline_on_render(tmp_path):
    clock = FakeClock(NOW)
    client, registry = _client(tmp_path, clock)
    _push(registry, payload(claude_rows=[svc("Claude API", "major"), svc("Claude Code")]), NOW - 400)
    assert '<div class="state-pill status-badge">6 min old</div>' in client.get("/render").text


# --- U29: the component kicker wraps; alert text sizes from the panel --------


def test_widgets_css_wraps_kicker_and_shrinks_alert_text():
    from pathlib import Path

    css = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()

    def rule(selector):
        index = css.index(selector + "{")
        return css[index:css.index("}", index)]

    assert "container-type:size" in rule(".status-alert")
    kicker = rule(".status-kicker")
    assert "font-size:max(16px,min(18px,3.8cqh))" in kicker
    assert "overflow-wrap:anywhere" in kicker and "-webkit-line-clamp:2" in kicker
    assert "nowrap" not in kicker and "text-overflow" not in kicker
    title = rule(".status-title")
    assert "font-size:max(16px,min(19px,4cqh))" in title
    assert "-webkit-line-clamp:2" in title and "nowrap" not in title
