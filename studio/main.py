from __future__ import annotations
import argparse
import atexit
import dataclasses
import os
from pathlib import Path
import uvicorn
from studio.store import SceneStore
from studio.server import create_app
from studio.render import render_html_to_png, render_url_to_jpeg, render_url_to_png, shutdown as render_shutdown
from studio.frame_sender import FrameSender
from studio.recorder import EventRecorder
from studio.runtime import data_dir, panel_driver, scene_path
from studio.sources.fixtures import demo_sources
from studio.widget_templates import load_templates, register_templates

STUDIO_DIR = Path(__file__).parent


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", default="0416:5302")
    parser.add_argument("--port", type=int, default=8910)
    parser.add_argument("--data-dir", type=Path, help="stable local runtime-data directory")
    parser.add_argument(
        "--no-panel",
        action="store_true",
        help="run the Studio preview without starting the direct-HID panel sender",
    )
    parser.add_argument(
        "--demo-sources",
        action="store_true",
        help="start changing fixture data sources for both bound widgets",
    )
    parser.add_argument(
        "--no-record-events",
        action="store_true",
        help="do not record ingested events to the data directory",
    )
    args = parser.parse_args()

    if args.data_dir is not None:
        os.environ["THERMALRIGHT_DISPLAY_DATA_DIR"] = str(args.data_dir)

    event_recorder = (
        None if args.no_record_events else EventRecorder(data_dir() / "events")
    )

    # Template widgets (U18) register before the store loads, so saved
    # template regions keep their kind; `studioctl templates` lists them.
    register_templates(load_templates())

    store = SceneStore(path=scene_path())
    sender = None if args.no_panel else FrameSender(device=args.device)

    resolution = sender.read_resolution() if sender is not None else None
    if resolution is not None:
        width, height = resolution
        store.scene = dataclasses.replace(
            store.scene, canvas=dataclasses.replace(store.scene.canvas, width=width, height=height)
        )

    # The native helper sends JPEG as-is. With no panel, keep the lossless
    # PNG preview (the browser gates tell scene frames from video by it).
    native_panel = sender is not None and panel_driver() == "native"
    render_url = render_url_to_jpeg if native_panel else render_url_to_png

    def render_hook() -> bytes:
        return render_url(
            f"http://127.0.0.1:{args.port}/render",
            store.scene.canvas.width,
            store.scene.canvas.height,
        )

    def editor_frame_hook(markup: str, width: int, height: int) -> bytes:
        # The selected draft for browsers (S01-preview): always a lossless
        # PNG, never sent to the panel. The base URL resolves /static assets
        # in the set_content document.
        markup = markup.replace("<head>", f'<head><base href="http://127.0.0.1:{args.port}/">', 1)
        return render_html_to_png(markup, width, height)

    sources = demo_sources() if args.demo_sources else None
    # Gate isolation (U11/U15): with BUILTIN_SOURCES populated, a plain start
    # would poll real sources (quota-axi, live weather) at startup. This
    # switch makes gates and tests start with no sources at all.
    if sources is None and os.environ.get("THERMALRIGHT_DISABLE_BUILTIN_SOURCES") == "1":
        sources = []

    app = create_app(
        store,
        render_hook=render_hook,
        editor_frame_hook=editor_frame_hook,
        frame_sender=sender,
        panel_connected_at_start=resolution is not None,
        sources=sources,
        event_recorder=event_recorder,
        rules_path=data_dir() / "rules.json",
        settings_path=data_dir() / "settings.json",
        timers_path=data_dir() / "timers.json",
    )

    def cleanup() -> None:
        app.state.media_staging.clear()
        if sender is not None:
            sender.close()
        render_shutdown()

    atexit.register(cleanup)

    uvicorn.run(app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
