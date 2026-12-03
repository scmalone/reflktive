"""U28 sports scores widget tests: rendering from the source payload, the
logo route, and the sports toast strip in `work_toast_html`.

Widget renders go through `widget_html` so the dispatch branch is covered.
Payloads here are POSTed shapes (the gate's), so every value is validated
the way the renderer must treat untrusted snapshot data. Raw-HTML
assertions write `&#x27;` where the text carries an apostrophe
(html.escape); the browser gate reads textContent and sees the raw text.
Local-time expectations run against TZ=UTC (module fixture).
"""
import base64
import json
import re
import time

import pytest
from fastapi.testclient import TestClient

from studio.display import DEFAULT_SETTINGS
from studio.scene import Region
from studio.server import create_app
from studio.sources import SourceRegistry
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot
from studio.store import SceneStore
from studio.widgets import widget_html

NOW = 1_790_000_000.0
DAY = (NOW // 86400) * 86400
PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class FakeClock:
    def __init__(self, now=NOW):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def utc_zone(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    yield
    time.tzset()


def local_hhmm(epoch):
    tm = time.localtime(epoch)
    hour12 = tm.tm_hour % 12 or 12
    return f"{hour12}:{tm.tm_min:02d} {'AM' if tm.tm_hour < 12 else 'PM'}"


def local_date(epoch):
    tm = time.localtime(epoch)
    return f"{('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')[tm.tm_wday]} {tm.tm_mon}/{tm.tm_mday}"


def side(abbr, name, score, color, record=None, logo=None, followed=False):
    return {"abbr": abbr, "name": name, "record": record, "score": score,
            "color": color, "logo": logo, "followed": followed}


def game(state, clock_text, away, home, second=None, event_id="1130906", start=None):
    return {"id": event_id, "state": state, "start": start, "clock": clock_text,
            "second": second, "away": away, "home": home}


def team(key, label, sport, game=None, last=None, next=None):
    return {"key": key, "label": label, "sport": sport, "game": game,
            "last": last, "next": next}


def payload(teams, events=None, failing_since=None):
    return {"failing_since": failing_since, "teams": teams, "events": events or []}


def ctx(now=0.0, data=None):
    sources = {}
    if data is not None:
        sources["sports_scores"] = SourceSnapshot(
            source_id="sports_scores", state="active", data=data, updated_at=1000.0)
    return RenderContext(now=now, sources=sources)


def render(data=None, now=0.0, width_percent=100):
    return widget_html(Region(widget="sports_scores"), context=ctx(now, data),
                       width_percent=width_percent)


ATX_LIVE = team("atx", "Austin FC", "soccer", game=game(
    "in", "86'",
    side("SD", "San Diego FC", "3", "697a7c", "8-8-11"),
    side("ATX", "Austin FC", "3", "00b140", "7-10-10",
         logo="team-logos/usa.1-20906.png", followed=True),
    second="Ramírez 86' · Ramírez 82' · Vázquez 73'"))


# --- choice branches and empty lines ---


def test_no_snapshot_renders_not_loaded():
    assert '<div class="sports-empty">Scores not loaded yet</div>' in widget_html(
        Region(widget="sports_scores"))


def test_malformed_or_empty_teams_render_no_scores_data():
    for data in ({}, {"teams": []}, {"teams": "nope"}, {"teams": [None, 3]}):
        assert '<div class="sports-empty">No scores data</div>' in render(data), data


def test_live_game_full_layout():
    html = render(payload([ATX_LIVE, team("phx", "Suns", "basketball")]))
    assert 'data-layout="full"' in html and "sports-bug" in html
    # away side first, then the middle, then home
    assert html.index("San Diego FC") < html.index("sports-mid") < html.index(">ATX<")
    assert '<div class="sports-score">3–3</div>' in html
    assert "<div class=\"sports-clock\">86&#x27;</div>" in html
    assert ("Ramírez 86&#x27; · Ramírez 82&#x27; · Vázquez 73&#x27;" in html)
    assert '<div class="sports-record">Austin FC · 7-10-10</div>' in html
    assert '<div class="sports-record">San Diego FC · 8-8-11</div>' in html
    # the logo mark draws the img; the no-logo mark shows the abbreviation
    assert '<img src="team-logos/usa.1-20906.png" alt="ATX">' in html
    assert ">SD</div>" in html
    # the wash rides the side; the mark inherits it
    assert html.count("--team:#00b140") == 1
    assert "--team:#697a7c" in html


def test_pre_game_shows_start_time_and_empty_score():
    start = DAY + 19 * 3600 + 30 * 60
    pre = game("pre", local_hhmm(start),
               side("POR", "Trail Blazers", None, "e03a3e", "0-0"),
               side("PHX", "Suns", None, "29127a", "0-0", followed=True),
               second="ESPN", start=start)
    html = render(payload([team("atx", "Austin FC", "soccer"),
                           team("phx", "Suns", "basketball", game=pre)]))
    assert '<div class="sports-clock">7:30 PM</div>' in html
    assert '<div class="sports-score"></div>' in html
    assert '<div class="sports-second">ESPN</div>' in html


def test_finals_show_only_when_no_game_is_live():
    final = game("post", "FT",
                 side("SD", "San Diego FC", "3", "697a7c", "8-8-11"),
                 side("ATX", "Austin FC", "3", "00b140", "7-10-10", followed=True))
    live = game("in", "45'+2'",
                side("POR", "Trail Blazers", "61", "e03a3e", "0-0"),
                side("PHX", "Suns", "58", "29127a", "0-0", followed=True))
    both = payload([team("atx", "Austin FC", "soccer", game=final),
                    team("phx", "Suns", "basketball", game=live)])
    html = render(both)
    assert "45&#x27;+2&#x27;" in html and "FT" not in html  # live beats final
    html = render(payload([team("atx", "Austin FC", "soccer", game=final),
                           team("phx", "Suns", "basketball")]))
    assert ">FT<" in html  # a lone final still draws


def test_paging_cuts_on_the_wall_clock():
    atx = game("in", "86'", side("SD", "San Diego FC", "3", "697a7c", "8-8-11"),
               side("ATX", "Austin FC", "3", "00b140", "7-10-10", followed=True))
    phx = game("in", "8:22 · 2nd", side("POR", "Trail Blazers", "61", "e03a3e", "0-0"),
               side("PHX", "Suns", "58", "29127a", "0-0", followed=True), second="ESPN")
    data = payload([team("atx", "Austin FC", "soccer", game=atx),
                    team("phx", "Suns", "basketball", game=phx)])
    assert "86&#x27;" in render(data, now=0.0)
    assert "8:22 · 2nd" in render(data, now=10.0)
    assert "86&#x27;" in render(data, now=20.0)


def test_draw_dims_neither_side_but_a_loss_dims_the_trailer():
    draw = game("post", "FT", side("SD", "San Diego FC", "3", "697a7c", "8-8-11"),
                side("ATX", "Austin FC", "3", "00b140", "7-10-10", followed=True))
    assert "data-dim" not in render(payload([team("atx", "Austin FC", "soccer", game=draw)]))

    loss = game("post", "Final", side("PHX", "Suns", "58", "29127a", "0-0", followed=True),
                side("POR", "Trail Blazers", "61", "e03a3e", "0-0"))
    html = render(payload([team("atx", "Austin FC", "soccer"),
                           team("phx", "Suns", "basketball", game=loss)]))
    assert '<div class="sports-side" data-dim' in html  # the 58 side trails
    assert html.count("data-dim") == 1


def test_half_layout_keeps_one_markup():
    html = render(payload([ATX_LIVE, team("phx", "Suns", "basketball")]), width_percent=50)
    assert 'data-layout="half"' in html
    assert '<div class="sports-score">3–3</div>' in html  # same markup; CSS hides it
    assert html.count('<div class="sports-pts">3</div>') == 2
    assert "sports-clock" in html


# --- last/next card ---


def card_data():
    # ATX's next game is sooner, so the full card is ATX's (last + next with
    # the Suns' next on the third line). The packet's real fixture dates do
    # the opposite (Suns next Mon 10/5 before ATX Sat 10/10) and the gate
    # S5 covers that side of the rule.
    return payload([
        team("atx", "Austin FC", "soccer",
             last={"result": "D", "us": "3", "them": "3", "opponent": "San Diego",
                   "home": True, "start": DAY - 86400 + 19 * 3600},
             next={"start": DAY + 8 * 86400 + 19.5 * 3600, "opponent": "Nashville",
                   "home": True, "venue": "Q2 Stadium", "network": None, "preseason": False}),
        team("phx", "Suns", "basketball",
             next={"start": DAY + 13 * 86400 + 18 * 3600, "opponent": "Detroit",
                   "home": False, "venue": None, "network": None, "preseason": True}),
    ])


def test_full_card_shows_last_next_and_the_other_teams_line():
    html = render(card_data())
    assert '<div class="sports-kicker">Last</div>' in html
    assert '<div class="sports-big">D 3–3</div>' in html
    assert '<div class="sports-line">vs San Diego</div>' in html
    last_start = DAY - 86400 + 19 * 3600
    assert f'<div class="sports-meta">{local_date(last_start)}</div>' in html
    assert '<div class="sports-kicker">Next</div>' in html
    next_start = DAY + 8 * 86400 + 19.5 * 3600
    assert f'<div class="sports-big">{local_date(next_start)}</div>' in html
    assert '<div class="sports-line">vs Nashville</div>' in html
    assert (f'<div class="sports-meta">{local_hhmm(next_start)} · Q2 Stadium</div>') in html
    suns_start = DAY + 13 * 86400 + 18 * 3600
    third = f"Suns next · {local_date(suns_start)} at Detroit"
    assert f'<div class="sports-third">{third}</div>' in html


def test_half_card_is_the_two_stacked_next_blocks():
    html = render(card_data(), width_percent=50)
    assert "sports-last" not in html and "sports-third" not in html
    assert '<div class="sports-kicker">Austin FC · Next</div>' in html
    assert '<div class="sports-kicker">Suns · Next</div>' in html
    atx_start = DAY + 8 * 86400 + 19.5 * 3600
    assert f'<div class="sports-meta">vs Nashville · {local_hhmm(atx_start)} · Q2 Stadium</div>' in html
    suns_start = DAY + 13 * 86400 + 18 * 3600
    assert (f'<div class="sports-meta">at Detroit · {local_hhmm(suns_start)} · preseason</div>'
            in html)


def test_team_with_neither_last_nor_next_renders_the_empty_line():
    data = payload([team("atx", "Austin FC", "soccer"), team("phx", "Suns", "basketball")])
    assert '<div class="sports-empty">No games scheduled</div>' in render(data)


# --- escaping and colors ---


def test_text_values_are_escaped_once():
    evil_second = "<script>alert(1)</script>"
    sneaky = game("in", "86'", side("<u>x</u>", "San Diego <b>FC</b>", "3", "697a7c"),
                  side("ATX", "Austin FC", "3", "00b140", followed=True),
                  second=evil_second)
    html = render(payload([team("atx", "Austin FC", "soccer", game=sneaky)]))
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<u>" not in html and "&lt;u&gt;" in html
    assert "San Diego &lt;b&gt;FC&lt;/b&gt;" in html


def test_bad_colors_render_the_neutral_wash():
    sneaky = game("in", "86'", side("SD", "San Diego FC", "3", '"onload="x'),
                  side("ATX", "Austin FC", "3", "00b140", followed=True))
    html = render(payload([team("atx", "Austin FC", "soccer", game=sneaky)]))
    assert "--team:#00b140" in html
    assert "onload" not in html
    assert "data-neutral" in html


def test_css_block_never_goes_below_the_16px_floor():
    css = _sports_css_block()
    sizes = [int(size) for size in re.findall(r"font-size:(\d+)px", css)]
    assert sizes and min(sizes) >= 16


def _sports_css_block():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "static" / "widgets.css").read_text()
    return text[text.index("Sports scores (U28)"):].split("/* Selected Weather templates.", 1)[0]


# --- server: the logo route ---


REGION_DEFAULTS = {"sizeMode": "contain", "alignH": "center", "alignV": "center",
                   "photoIndex": 0, "settings": {}}


def make_client(tmp_path, scene=None, clock=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    scene = scene or {"canvas": {"width": 1280, "height": 480},
                      "split": {"orientation": "vertical", "percent": 50},
                      "layout": "full",
                      "regions": [{"widget": "clock", **REGION_DEFAULTS}, None]}
    (tmp_path / "scene.json").write_text(json.dumps(scene))
    app = create_app(
        SceneStore(path=tmp_path / "scene.json", schedule=lambda delay, fn: None),
        render_hook=lambda: b"png",
        source_registry=SourceRegistry(clock=clock or FakeClock()),
        rules_path=None,
        settings_path=tmp_path / "settings.json",
        scene_tick_seconds=0,
    )
    return TestClient(app, base_url="http://127.0.0.1")


def test_team_logo_route_serves_the_cached_png(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    (tmp_path / "team-logos").mkdir()
    (tmp_path / "team-logos" / "usa.1-20906.png").write_bytes(PNG_1PX)
    client = make_client(tmp_path)
    resp = client.get("/team-logos/usa.1-20906.png")
    assert resp.status_code == 200 and resp.content == PNG_1PX


def test_team_logo_route_refuses_traversal_and_absent_files(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    (tmp_path / "team-logos").mkdir()
    (tmp_path / "team-logos" / "usa.1-20906.png").write_bytes(PNG_1PX)
    client = make_client(tmp_path)
    # Presence first: the route exists and serves, so the refusals below are
    # the route's own work and not a missing route's vacuous 404.
    assert client.get("/team-logos/usa.1-20906.png").status_code == 200
    assert client.get("/team-logos/../../studio/server.py").status_code == 404
    assert client.get("/team-logos/absent.png").status_code == 404


# --- server: the sports toast strip ---


def goal_event(age=5.0):
    return {"at": NOW - age, "kind": "goal", "team": "atx",
            "text": "GOAL · Ramírez 86' · ATX 3, SD 3", "color": "00b140",
            "logo": "team-logos/usa.1-20906.png"}


def post_scores(client, data):
    resp = client.post("/events", json={"source_id": "sports_scores", "kind": "update",
                                        "payload": data})
    assert resp.status_code == 200


def provider(name, host, rows, **times):
    entry = {"name": name, "host": host, "ok": True, "error": None, "failing_since": None,
             "alert_since": None, "major_since": None, "resolved_at": None,
             "resolved_title": None, "services": rows}
    entry.update(times)
    return entry


def post_status(client, providers):
    client.post("/events", json={"source_id": "service_status", "kind": "update",
                                 "payload": {"providers": providers}})


def test_goal_toast_renders_color_logo_and_text(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    (tmp_path / "team-logos").mkdir()
    (tmp_path / "team-logos" / "usa.1-20906.png").write_bytes(PNG_1PX)
    client = make_client(tmp_path)
    post_scores(client, payload([team("atx", "Austin FC", "soccer")], events=[goal_event()]))
    html = client.get("/render").text
    assert '<div class="work-toast sports-toast" style="--team:#00b140">' in html
    assert '<img class="sports-toast-logo" src="team-logos/usa.1-20906.png">' in html
    assert "GOAL · Ramírez 86&#x27; · ATX 3, SD 3" in html


def test_toast_suppressed_while_a_scores_region_is_on_screen(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    split = {"canvas": {"width": 1280, "height": 480},
             "split": {"orientation": "vertical", "percent": 50}, "layout": "split",
             "regions": [{"widget": "sports_scores", **REGION_DEFAULTS},
                         {"widget": "clock", **REGION_DEFAULTS}]}
    client = make_client(tmp_path / "split", scene=split)
    post_scores(client, payload([team("atx", "Austin FC", "soccer")], events=[goal_event()]))
    assert "sports-toast" not in client.get("/render").text
    # Presence counterpart: the same payload toasts over a clock scene, so
    # the silence above is the suppression and not a missing feature.
    clock_client = make_client(tmp_path / "full")
    post_scores(clock_client, payload([team("atx", "Austin FC", "soccer")], events=[goal_event()]))
    assert "sports-toast" in clock_client.get("/render").text


def test_newest_eligible_event_wins_and_old_events_do_not_show(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    client = make_client(tmp_path)
    events = [goal_event(age=20.0),
              {"at": NOW - 5.0, "kind": "final", "team": "atx",
               "text": "Final · ATX 3, SD 3", "color": "00b140", "logo": None}]
    post_scores(client, payload([team("atx", "Austin FC", "soccer")], events=events))
    html = client.get("/render").text
    assert "Final · ATX 3, SD 3" in html and "GOAL ·" not in html

    post_scores(client, payload([team("atx", "Austin FC", "soccer")],
                                events=[goal_event(age=DEFAULT_SETTINGS["toast_seconds"] + 1)]))
    assert "sports-toast" not in client.get("/render").text


def test_sports_toast_precedence_outage_then_agent(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    client = make_client(tmp_path)
    post_scores(client, payload([team("atx", "Austin FC", "soccer")], events=[goal_event()]))
    post_status(client, {
        "claude": provider("Claude", "status.claude.com",
                           [{"label": "Claude API", "state": "major", "title": "Elevated errors"}],
                           alert_since=NOW - 60, major_since=NOW - 5),
        "openai": provider("OpenAI", "status.openai.com", []),
    })
    client.post("/events", json={"source_id": "agent:test:demo", "kind": "done",
                                 "payload": {"session_name": "Deploy staging"}})

    html = client.get("/render").text
    assert "status-toast" in html and "sports-toast" not in html  # outage over sports
    assert "Deploy staging" not in html

    post_status(client, {
        "claude": provider("Claude", "status.claude.com", []),
        "openai": provider("OpenAI", "status.openai.com", []),
    })
    html = client.get("/render").text
    assert "sports-toast" in html and "Deploy staging" not in html  # sports over agent

    post_scores(client, payload([team("atx", "Austin FC", "soccer")],
                                events=[goal_event(age=1000.0)]))
    html = client.get("/render").text
    assert "Deploy staging finished work" in html and "sports-toast" not in html


def test_unknown_event_kinds_and_future_timestamps_never_toast(tmp_path, monkeypatch):
    # Review fix (blind review Lows 1-2): only goal/final events are toast
    # material, and an `at` in the future is not inside the toast window.
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    client = make_client(tmp_path)
    events = [
        {"at": NOW - 5.0, "kind": "banana", "team": "atx", "text": "A banana",
         "color": "00b140", "logo": None},
        {"at": NOW + 100000.0, "kind": "goal", "team": "atx", "text": "From the future",
         "color": "00b140", "logo": None},
    ]
    post_scores(client, payload([team("atx", "Austin FC", "soccer")], events=events))
    assert "sports-toast" not in client.get("/render").text


def test_toast_switches_filter_goal_and_final_events(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    client = make_client(tmp_path)

    with client.websocket_connect("ws://127.0.0.1/ws") as ws:
        alerts = ws.receive_json()["display"]["alerts"]
        assert alerts["scores_goal_toast_enabled"] is True
        assert alerts["scores_final_toast_enabled"] is True

        post_scores(client, payload([team("atx", "Austin FC", "soccer")], events=[goal_event()]))
        ws.send_json({"type": "setDisplaySetting", "key": "scores_goal_toast_enabled",
                      "value": False})
        ws.receive_json()
        assert "sports-toast" not in client.get("/render").text

        final = {"at": NOW - 5.0, "kind": "final", "team": "phx",
                 "text": "Final · PHX 112, POR 104", "color": "29127a", "logo": None}
        post_scores(client, payload([team("atx", "Austin FC", "soccer")], events=[final]))
        assert "Final · PHX 112, POR 104" in client.get("/render").text  # final kept

        ws.send_json({"type": "setDisplaySetting", "key": "scores_final_toast_enabled",
                      "value": False})
        ws.receive_json()
        assert "sports-toast" not in client.get("/render").text


# --- U29: the second line wraps; single-line labels shrink -------------------


def test_widgets_css_wraps_second_line_and_shrinks_single_line_text():
    css = _sports_css_block()

    def rule(selector):
        match = re.search(re.escape(selector) + r"\{([^}]*)\}", css)
        assert match, selector
        return match.group(1)

    assert "container-type:size" in rule(".sports-fill")
    second = rule(".sports-second")
    assert "overflow-wrap:anywhere" in second and "-webkit-line-clamp:2" in second
    assert "nowrap" not in second and "text-overflow" not in second
    assert "max-width:520px" not in second
    assert "font-size:max(16px,min(24px,2cqw))" in second
    for selector in (".sports-abbr", ".sports-record", ".sports-clock"):
        text = rule(selector)
        assert "white-space:nowrap" in text, selector
        assert "cqh" in text and "max(16px," in text, selector
