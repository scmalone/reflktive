"""Synthetic per-install preferences; never read the owner's runtime files."""
import json
import subprocess
from unittest.mock import patch

import pytest

from studio.runtime import data_dir
from studio.sources.public_settings import (InvalidPublicSettings, load_public_settings, save_public_section,
                                            public_settings_summary, validate_public_section, weather_settings,
                                            sports_settings, usage_settings)
from studio.sources.weather import OpenMeteoSource
from studio.sources.sports_scores import SportsScoresSource
from studio.sources.usage import QuotaUsageSource
from studio.tests.source_preferences import SPORTS_TEAMS
from studio.tests.test_weather_source import RECORDED


def configure(value):
    path = data_dir() / "source-settings.json"
    path.write_text(json.dumps(value))
    return path


def test_fresh_install_does_not_poll_unconfigured_optional_sources():
    def unexpected(*args, **kwargs):
        pytest.fail("unconfigured optional source performed I/O")
    with patch("studio.sources.usage.subprocess.run", side_effect=unexpected):
        assert OpenMeteoSource(fetch_json=unexpected).poll() == {"kind": "error", "payload": {"message": "weather not configured"}}
        assert SportsScoresSource(fetch=unexpected, spawn=unexpected).poll() == {"kind": "error", "payload": {"message": "sports not configured"}}
        assert QuotaUsageSource().poll()["kind"] == "unavailable"


@pytest.mark.parametrize("value", [None, [], "wrong", {"weather": {"location": "91,0", "place": "Bad"}}, {"weather": {"location": "0,181", "place": "Bad"}}, {"weather": {"location": "nan,0", "place": "Bad"}}, {"weather": {"location": "0,0", "place": ""}}])
def test_invalid_weather_configuration_is_unavailable(value):
    configure(value)
    assert weather_settings() is None
    assert OpenMeteoSource(fetch_json=lambda _: pytest.fail("network attempted")).poll()["kind"] == "error"


def test_invalid_json_and_utf8_fail_closed():
    path = configure({})
    for content in (b"{broken", b"\xff\xfe"):
        path.write_bytes(content)
        assert load_public_settings() == {}


def test_weather_configuration_survives_new_source_instances():
    configure({"weather": {"location": "12.5,-34.5", "place": "Example City"}})
    urls = []
    def fetch(url):
        urls.append(url)
        return RECORDED
    for _ in range(2):
        payload = OpenMeteoSource(fetch_json=fetch).poll()["payload"]
        assert payload["place"] == "Example City"
    assert len(urls) == 2
    assert all("latitude=12.5&longitude=-34.5" in url for url in urls)


def test_sports_require_opt_in_and_safe_url_components():
    team = dict(SPORTS_TEAMS[1])
    configure({"sports": {"enabled": False, "teams": [team]}})
    assert sports_settings() == ()
    configure({"sports": {"enabled": True, "teams": [dict(team, team_id="../../secret")]}})
    assert sports_settings() == ()
    configure({"sports": {"enabled": True, "teams": [team, team]}})
    assert sports_settings() == ()


def test_only_configured_sports_leagues_are_polled():
    from studio.tests.test_sports_scores_source import respond, base_routes, FakeClock
    configure({"sports": {"enabled": True, "teams": [SPORTS_TEAMS[1]]}})
    fetch = respond(base_routes())
    source = SportsScoresSource(fetch=fetch, clock=FakeClock(), spawn=lambda *args: None)
    assert source.poll()["kind"] == "update"
    assert fetch.calls
    assert all("soccer" not in url for url in fetch.calls)
    assert source._teams == (SPORTS_TEAMS[1],)


@pytest.mark.parametrize("usage", [{}, {"enabled": False}, {"enabled": True, "providers": []}, {"enabled": True, "providers": ["unknown"]}, {"enabled": True, "providers": ["codex", "codex"]}, {"enabled": True, "executable": ""}])
def test_invalid_usage_settings_never_execute(usage):
    configure({"usage": usage})
    with patch("studio.sources.usage.subprocess.run", side_effect=AssertionError("must not spawn")):
        assert usage_settings() is None
        assert QuotaUsageSource().poll()["kind"] in {"error", "unavailable"}


def test_configured_usage_preserves_argument_boundaries_and_provider_selection():
    configure({"usage": {"enabled": True, "executable": "/synthetic tools/quota-axi", "providers": ["claude"]}})
    report = {"providers": [{"provider": "claude", "windows": [{"id": "weekly", "percentRemaining": 50}]}]}
    with patch("studio.sources.usage.subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(report).encode(), stderr=b"")) as run:
        assert QuotaUsageSource().poll()["payload"]["rings"][0]["provider"] == "claude"
    assert run.call_count == 1
    assert run.call_args.args[0] == ["/synthetic tools/quota-axi", "--provider", "claude", "--json", "--no-credential-refresh"]
    assert "shell" not in run.call_args.kwargs


def test_source_section_save_preserves_siblings_and_unknown_keys(tmp_path):
    path = tmp_path / "source-settings.json"
    path.write_text(json.dumps({"weather": {"old": True}, "private_extension": {"x": 1}, "usage": {"enabled": False}}))
    section = {"location": "30.2672,-97.7431", "place": "Austin, Texas"}
    assert validate_public_section("weather", section)
    save_public_section("weather", section, path)
    saved = json.loads(path.read_text())
    assert saved == {"weather": section, "private_extension": {"x": 1}, "usage": {"enabled": False}}


def test_malformed_source_settings_are_not_replaced(tmp_path):
    path = tmp_path / "source-settings.json"
    path.write_text("{broken")
    with pytest.raises(InvalidPublicSettings):
        save_public_section("weather", {"location": "30, -97", "place": "Austin"}, path)
    assert path.read_text() == "{broken"


def test_usage_browser_save_cannot_choose_command_and_preserves_custom_path(tmp_path):
    path = tmp_path / "source-settings.json"
    original = {"usage": {"enabled": True, "executable": "/private/custom/quota", "providers": ["codex"]}, "other": 1}
    path.write_text(json.dumps(original))
    assert not validate_public_section("usage", {"enabled": True, "providers": ["codex"], "executable": "/tmp/other"})
    save_public_section("usage", {"enabled": False, "providers": ["codex"], "retain_executable": True}, path)
    saved = json.loads(path.read_text())
    assert saved["usage"]["executable"] == "/private/custom/quota"
    assert saved["usage"]["enabled"] is False
    assert saved["other"] == 1
    summary = public_settings_summary(path)
    assert "/private/custom/quota" not in json.dumps(summary)
    assert summary["usage"]["custom_executable"] is True
