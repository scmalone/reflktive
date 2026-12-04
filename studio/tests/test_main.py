import os
from unittest.mock import patch

from studio import main
from studio.recorder import EventRecorder


def _main_create_app(argv):
    with patch("studio.main.FrameSender"), patch("studio.main.uvicorn.run"), patch(
        "studio.main.atexit.register"
    ), patch("studio.main.create_app") as create_app:
        with patch("sys.argv", ["studio", *argv]):
            main.main()
    return create_app


def test_no_panel_mode_does_not_start_the_privileged_sender():
    with patch("studio.main.FrameSender") as frame_sender, patch("studio.main.uvicorn.run") as run, patch(
        "studio.main.atexit.register"
    ):
        with patch("sys.argv", ["studio", "--no-panel"]):
            main.main()

    frame_sender.assert_not_called()
    assert run.call_args.kwargs["host"] == "127.0.0.1"


def test_demo_sources_flag_passes_demo_sources(monkeypatch, tmp_path):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    create_app = _main_create_app(["--no-panel", "--demo-sources"])
    sources = create_app.call_args.kwargs["sources"]
    assert [(s.source_id, s.interval_seconds, s.stale_after) for s in sources] == [
        ("weather", 10, 300),
        ("ai_usage", 5, 300),
        ("push:demo", 5, 300),
        ("system", 5, 30),
        ("news", 30, 300),
        ("sports_scores", 5, 300),
    ]


def test_without_demo_sources_flag_passes_sources_none(monkeypatch, tmp_path):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    create_app = _main_create_app(["--no-panel"])
    assert create_app.call_args.kwargs["sources"] is None


def test_disable_builtin_sources_env_passes_an_empty_source_list(monkeypatch, tmp_path):
    # U11/U15 kill-switch for the gates: a populated BUILTIN_SOURCES would
    # poll real sources (quota-axi, live weather) at startup, so the env var
    # starts Studio with no sources at all instead.
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("THERMALRIGHT_DISABLE_BUILTIN_SOURCES", "1")
    create_app = _main_create_app(["--no-panel"])
    assert create_app.call_args.kwargs["sources"] == []


def test_disable_builtin_sources_env_keeps_demo_sources(monkeypatch, tmp_path):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("THERMALRIGHT_DISABLE_BUILTIN_SOURCES", "1")
    create_app = _main_create_app(["--no-panel", "--demo-sources"])
    sources = create_app.call_args.kwargs["sources"]
    assert [s.source_id for s in sources] == ["weather", "ai_usage", "push:demo", "system", "news",
                                              "sports_scores"]


def test_panel_startup_does_not_wait_for_resolution_handshake(monkeypatch, tmp_path):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    with patch("studio.main.FrameSender") as frame_sender, patch("studio.main.uvicorn.run"), patch(
        "studio.main.atexit.register"
    ), patch("studio.main.create_app") as create_app:
        with patch("sys.argv", ["studio"]):
            main.main()

    frame_sender.assert_called_once_with(
        device="0416:5302", expected_resolution=(1280, 480), lazy_start=True
    )
    frame_sender.return_value.read_resolution.assert_not_called()
    assert create_app.call_args.kwargs["panel_connected_at_start"] is False



def run_main_capturing_create_app(monkeypatch, *argv):
    monkeypatch.setattr("sys.argv", ["studio", *argv])
    with patch("studio.main.create_app") as create_app, patch(
        "studio.main.FrameSender"
    ), patch("studio.main.uvicorn.run"), patch("studio.main.atexit.register"):
        main.main()
    return create_app.call_args.kwargs["event_recorder"]


def test_main_records_events_into_the_data_dir_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))

    event_recorder = run_main_capturing_create_app(monkeypatch, "--no-panel")

    assert isinstance(event_recorder, EventRecorder)
    assert event_recorder.directory == tmp_path / "events"


def test_main_no_record_events_passes_none(tmp_path, monkeypatch):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))

    event_recorder = run_main_capturing_create_app(
        monkeypatch, "--no-panel", "--no-record-events"
    )

    assert event_recorder is None


def test_main_data_dir_flag_moves_the_recording_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("THERMALRIGHT_DISPLAY_DATA_DIR", raising=False)
    custom = tmp_path / "custom"

    try:
        event_recorder = run_main_capturing_create_app(
            monkeypatch, "--no-panel", "--data-dir", str(custom)
        )
    finally:
        os.environ.pop("THERMALRIGHT_DISPLAY_DATA_DIR", None)

    assert event_recorder.directory == custom / "events"


def test_main_passes_the_data_dir_rules_file_to_create_app(monkeypatch, tmp_path):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    create_app = _main_create_app(["--no-panel"])

    assert create_app.call_args.kwargs["rules_path"] == tmp_path / "rules.json"


def test_main_passes_the_data_dir_settings_file_to_create_app(monkeypatch, tmp_path):
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(tmp_path))
    create_app = _main_create_app(["--no-panel"])

    assert create_app.call_args.kwargs["settings_path"] == tmp_path / "settings.json"


def _render_hook_for_driver(monkeypatch, driver, argv=()):
    if driver is None:
        monkeypatch.delenv("THERMALRIGHT_PANEL_DRIVER", raising=False)
    else:
        monkeypatch.setenv("THERMALRIGHT_PANEL_DRIVER", driver)
    calls = []
    monkeypatch.setattr(main, "render_url_to_png", lambda url, w, h: calls.append("png") or b"png")
    monkeypatch.setattr(main, "render_url_to_jpeg", lambda url, w, h: calls.append("jpeg") or b"\xff\xd8")
    with patch("studio.main.FrameSender") as frame_sender, patch("studio.main.uvicorn.run"), patch(
        "studio.main.atexit.register"
    ), patch("studio.main.create_app") as create_app:
        frame_sender.return_value.read_resolution.return_value = None
        with patch("sys.argv", ["studio", *argv]):
            main.main()
    create_app.call_args.kwargs["render_hook"]()
    return calls


def test_main_rejects_the_retired_trcc_driver(monkeypatch):
    import pytest
    with pytest.raises(ValueError, match="retired"):
        _render_hook_for_driver(monkeypatch, "trcc")


def test_render_hook_is_jpeg_on_the_default_native_driver(monkeypatch):
    assert _render_hook_for_driver(monkeypatch, None) == ["jpeg"]


def test_render_hook_keeps_png_with_no_panel(monkeypatch):
    # No panel to feed: the browser gates tell scene from video frames by PNG.
    assert _render_hook_for_driver(monkeypatch, None, ["--no-panel"]) == ["png"]
