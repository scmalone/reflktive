"""U27 service status source: Statuspage JSON in, normalized provider
states and per-provider memory out. Fetch and clock are injected; every
body is synthetic JSON written here (no copied status-page content)."""
import json
import urllib.error

import pytest

from studio.sources import service_status as ss
from studio.sources.service_status import ServiceStatusSource, normalize_state

CLAUDE_SUMMARY = "https://status.claude.com/api/v2/summary.json"
OPENAI_SUMMARY = "https://status.openai.com/api/v2/summary.json"
OPENAI_INCIDENTS = "https://status.openai.com/api/v2/incidents.json"
API, CODE = "k8w3r06qmzrp", "yyzkbfz2thpt"
CODEX, CLI = "01KMP3KP5MGE23B80K1EK4S8PV", "01KMKFAMWKNQ84Z1766MV08ZDE"


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


def claude(api="operational", code="operational", incidents=()):
    return {
        "components": [
            {"id": API, "name": "Claude API (api.anthropic.com)", "status": api},
            {"id": CODE, "name": "Claude Code", "status": code},
            {"id": "other1", "name": "claude.ai", "status": "major_outage"},
        ],
        "incidents": list(incidents),
    }


def openai(codex="operational", cli="operational"):
    return {
        "components": [
            {"id": CODEX, "name": "Codex API", "status": codex},
            {"id": CLI, "name": "CLI", "status": cli},
            {"id": "login-a", "name": "Login", "status": "major_outage"},
            {"id": "login-b", "name": "Login", "status": "operational"},
        ],
    }


def incident(name, status="investigating", created="2026-09-27T10:00:00Z", components=()):
    return {"name": name, "status": status, "created_at": created,
            "components": [{"id": c} for c in components]}


class Feeds:
    """A fake fetch: per-URL (status, body) or an exception to raise."""

    def __init__(self, claude_body=None, openai_body=None, openai_incidents=None):
        self.responses = {
            CLAUDE_SUMMARY: (200, claude_body if claude_body is not None else claude()),
            OPENAI_SUMMARY: (200, openai_body if openai_body is not None else openai()),
            OPENAI_INCIDENTS: (200, {"incidents": list(openai_incidents or [])}),
        }
        self.calls = []

    def set(self, url, response):
        self.responses[url] = response

    def __call__(self, url, headers):
        self.calls.append((url, headers))
        response = self.responses[url]
        if isinstance(response, BaseException):
            raise response
        status, body = response
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        return status, {}, body


def poll(feeds, clock=None):
    return ServiceStatusSource(fetch=feeds, clock=clock or Clock()).poll()


def services(event, provider):
    return event["payload"]["providers"][provider]["services"]


@pytest.mark.parametrize("raw, word", [
    ("operational", "operational"),
    ("degraded_performance", "degraded"),
    ("partial_outage", "partial"),
    ("major_outage", "major"),
    ("under_maintenance", "maintenance"),
    ("something_new", "degraded"),
    (None, "degraded"),
])
def test_statuspage_states_normalize(raw, word):
    assert normalize_state(raw) == word


def test_healthy_poll_is_an_update_with_tracked_services_in_order():
    event = poll(Feeds())
    assert event["kind"] == "update"
    assert services(event, "claude") == [
        {"label": "Claude API", "state": "operational", "title": None},
        {"label": "Claude Code", "state": "operational", "title": None},
    ]
    assert services(event, "openai") == [
        {"label": "Codex API", "state": "operational", "title": None},
        {"label": "CLI", "state": "operational", "title": None},
    ]
    claude_entry = event["payload"]["providers"]["claude"]
    assert claude_entry["ok"] is True and claude_entry["error"] is None
    assert claude_entry["name"] == "Claude" and claude_entry["host"] == "status.claude.com"
    assert claude_entry["alert_since"] is None and claude_entry["major_since"] is None


def test_untracked_outages_and_duplicate_names_never_count():
    # claude.ai and one `Login` are down in the fixtures; neither is tracked.
    event = poll(Feeds())
    assert all(s["state"] == "operational" for p in ("claude", "openai") for s in services(event, p))


def test_missing_tracked_component_is_degraded_not_healthy():
    body = claude()
    body["components"] = [c for c in body["components"] if c["id"] != CODE]
    event = poll(Feeds(claude_body=body))
    assert services(event, "claude")[1] == {"label": "Claude Code", "state": "degraded", "title": None}


def test_claude_incident_title_attaches_through_its_components():
    body = claude(api="major_outage", code="partial_outage", incidents=[
        incident("Older API issue", created="2026-09-27T09:00:00Z", components=[API]),
        incident("Elevated errors for multiple models", created="2026-09-27T10:00:00Z", components=[API]),
        incident("Resolved one", status="resolved", created="2026-09-27T11:00:00Z", components=[API, CODE]),
        incident("Postmortem one", status="postmortem", created="2026-09-27T11:30:00Z", components=[CODE]),
    ])
    rows = services(poll(Feeds(claude_body=body)), "claude")
    assert rows[0] == {"label": "Claude API", "state": "major", "title": "Elevated errors for multiple models"}
    # Claude Code is down but no open incident names it.
    assert rows[1] == {"label": "Claude Code", "state": "partial", "title": None}


@pytest.mark.parametrize("title, attached", [
    ("Issues with Codex", True),
    ("Elevated error rates across API models", True),
    ("codex cli login loops", True),
    ("Mobile users unable to see Work Mode", False),
    ("Apicurio registry slow", False),
    ("Codexes of old", False),
])
def test_openai_title_attaches_only_when_it_names_a_tracked_service(title, attached):
    feeds = Feeds(openai_body=openai(codex="degraded_performance"),
                  openai_incidents=[incident(title)])
    row = services(poll(feeds), "openai")[0]
    assert row["state"] == "degraded"
    assert row["title"] == (title if attached else None)


def test_openai_ignores_closed_incidents_and_prefers_the_newest_match():
    feeds = Feeds(openai_body=openai(codex="major_outage", cli="partial_outage"), openai_incidents=[
        incident("Codex fixed", status="resolved", created="2026-09-27T12:00:00Z"),
        incident("Older Codex issue", created="2026-09-27T08:00:00Z"),
        incident("Newer CLI issue", created="2026-09-27T09:00:00Z"),
    ])
    rows = services(poll(feeds), "openai")
    assert [r["title"] for r in rows] == ["Newer CLI issue", "Newer CLI issue"]


def test_operational_services_carry_no_title():
    feeds = Feeds(openai_incidents=[incident("Issues with Codex")])
    assert services(poll(feeds), "openai")[0]["title"] is None


def test_requests_send_the_user_agent_and_skip_incidents_while_healthy():
    feeds = Feeds()
    poll(feeds)
    assert [url for url, _ in feeds.calls] == [CLAUDE_SUMMARY, OPENAI_SUMMARY]
    feeds = Feeds(openai_body=openai(cli="degraded_performance"))
    poll(feeds)
    assert [url for url, _ in feeds.calls] == [CLAUDE_SUMMARY, OPENAI_SUMMARY, OPENAI_INCIDENTS]
    assert all(h["User-Agent"] == ss.USER_AGENT for _, h in feeds.calls)


@pytest.mark.parametrize("response, message", [
    ((503, b""), "HTTP 503"),
    ((200, b"x" * (ss.MAX_BODY_BYTES + 1)), "response over 1 MB"),
    ((200, b"not json"), "unreadable status JSON"),
    ((200, b"[1, 2]"), "unreadable status JSON"),
    ((200, b"{}"), "no components in status JSON"),
    (TimeoutError(), "timed out"),
    (urllib.error.URLError(TimeoutError()), "timed out"),
    (urllib.error.URLError("nodename nor servname provided"), "fetch failed: nodename nor servname provided"),
])
def test_one_provider_failing_keeps_the_other(response, message):
    feeds = Feeds()
    feeds.set(OPENAI_SUMMARY, response)
    event = poll(feeds)
    assert event["kind"] == "update"
    openai_entry = event["payload"]["providers"]["openai"]
    assert openai_entry["ok"] is False and openai_entry["error"] == message
    assert openai_entry["failing_since"] == 1000.0
    assert event["payload"]["providers"]["claude"]["ok"] is True


@pytest.mark.parametrize("response", [(500, b""), (200, b"not json"), (200, b'{"incidents": 3}'), TimeoutError()])
def test_openai_incidents_failing_drops_only_the_title(response):
    feeds = Feeds(openai_body=openai(codex="major_outage"))
    feeds.set(OPENAI_INCIDENTS, response)
    entry = poll(feeds)["payload"]["providers"]["openai"]
    assert entry["ok"] is True and entry["failing_since"] is None
    assert entry["services"][0] == {"label": "Codex API", "state": "major", "title": None}


def test_incidents_order_parses_dates_across_offsets_and_fractions():
    feeds = Feeds(openai_body=openai(codex="major_outage"), openai_incidents=[
        # 09:30 UTC written with an offset sorts after 09:00:00.5 UTC.
        incident("Earlier Codex issue", created="2026-09-27T09:00:00.500Z"),
        incident("Later Codex issue", created="2026-09-27T11:30:00+02:00"),
        incident("Undated Codex issue", created=None),
    ])
    assert services(poll(feeds), "openai")[0]["title"] == "Later Codex issue"


def test_memory_across_polls_alert_major_resolve_and_failing():
    clock = Clock(1000.0)
    feeds = Feeds()
    source = ServiceStatusSource(fetch=feeds, clock=clock)
    entry = lambda: source.poll()["payload"]["providers"]["claude"]

    first = entry()
    assert first["alert_since"] is None and first["resolved_at"] is None

    feeds.set(CLAUDE_SUMMARY, (200, claude(api="degraded_performance")))
    clock.now = 1060.0
    assert entry()["alert_since"] == 1060.0

    feeds.set(CLAUDE_SUMMARY, (200, claude(api="major_outage", incidents=[
        incident("Elevated errors", components=[API])])))
    clock.now = 1120.0
    worse = entry()
    assert worse["alert_since"] == 1060.0 and worse["major_since"] == 1120.0

    clock.now = 1180.0
    assert entry()["major_since"] == 1120.0  # still major: unchanged

    # A failed poll keeps the last good states and the timers.
    feeds.set(CLAUDE_SUMMARY, (502, b""))
    clock.now = 1240.0
    failing = entry()
    assert failing["ok"] is False and failing["failing_since"] == 1240.0
    assert failing["services"][0]["state"] == "major"
    clock.now = 1300.0
    assert entry()["failing_since"] == 1240.0

    feeds.set(CLAUDE_SUMMARY, (200, claude(api="partial_outage")))
    clock.now = 1360.0
    back = entry()
    assert back["failing_since"] is None and back["major_since"] is None
    assert back["alert_since"] == 1060.0

    feeds.set(CLAUDE_SUMMARY, (200, claude()))
    clock.now = 1420.0
    resolved = entry()
    assert resolved["alert_since"] is None
    assert resolved["resolved_at"] == 1420.0
    assert resolved["resolved_title"] == "Elevated errors"

    feeds.set(CLAUDE_SUMMARY, (200, claude(code="degraded_performance")))
    clock.now = 1480.0
    again = entry()
    assert again["alert_since"] == 1480.0 and again["resolved_at"] is None
    assert again["resolved_title"] is None


def test_resolved_title_falls_back_to_the_service_label():
    clock = Clock(1000.0)
    feeds = Feeds(claude_body=claude(code="degraded_performance"))
    source = ServiceStatusSource(fetch=feeds, clock=clock)
    source.poll()
    feeds.set(CLAUDE_SUMMARY, (200, claude()))
    clock.now = 1060.0
    assert source.poll()["payload"]["providers"]["claude"]["resolved_title"] == "Claude Code"


def test_construction_fetches_nothing():
    calls = []
    ServiceStatusSource(fetch=lambda *a: calls.append(a))
    assert calls == []


def test_resolved_title_is_the_worst_services_incident():
    clock = Clock(1000.0)
    feeds = Feeds(claude_body=claude(api="degraded_performance", code="major_outage", incidents=[
        incident("API slow", components=[API]),
        incident("Code down", components=[CODE]),
    ]))
    source = ServiceStatusSource(fetch=feeds, clock=clock)
    source.poll()
    feeds.set(CLAUDE_SUMMARY, (200, claude()))
    clock.now = 1060.0
    assert source.poll()["payload"]["providers"]["claude"]["resolved_title"] == "Code down"
