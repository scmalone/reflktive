# Reflktive

<img src="studio/static/reflktive-icon.png" width="80" alt="Twin Tiles icon">

Arrange clocks, photos, and live widgets in your browser, then show the scene on a supported USB desk LCD from your Mac.

**v0.2.0 prototype · macOS · Thermalright Trofeo Vision 6.86-inch LCD (HID Type 2)**

[Try without a panel](#try-without-a-panel) · [Connect the tested LCD](#connect-the-tested-lcd)

![Reflktive’s browser editor showing Chicago weather beside a clock, then adding System Health and resizing the clock](docs/images/open-canvas-demo.gif)

*Browser preview with demo data and no LCD attached.*

## Try without a panel

On macOS, install [Python 3.12](https://www.python.org/downloads/macos/). On this repository’s GitHub page, choose **Code → Download ZIP**, unzip it, and open Terminal in the extracted folder. A Git checkout works too. Run each line separately:

```sh
python3.12 -m venv .venv/studio
.venv/studio/bin/python -m pip install --constraint constraints-release.txt '.[test]'
.venv/studio/bin/python -m playwright install chromium
.venv/studio/bin/python -m studio.main --no-panel --no-record-events --port 8911
```

Open [the local editor](http://127.0.0.1:8911/), select **Add widget → Clock → Full display**, and watch the clock update in the preview. For a split scene, drag a widget from the shelf into either region or use **Add widget** to pick its placement. Press **Ctrl-C** in Terminal to stop Reflktive. The preview needs no panel, account, or API key.

This is a source-only prototype. The Python environment and Chromium are installed locally and Reflktive opens in your browser. The distribution consists of source code with no signed app bundle or notarized installer.

## Connect the tested LCD

The verified hardware is the Thermalright Trofeo Vision 6.86-inch HID Type 2 (USB `0416:5302`, 1280×480 landscape). Historical device evidence identifies firmware 4.07. The source install was exercised on Apple silicon with macOS and Python 3.12. Other panel models, firmware revisions, and Intel Macs are unverified. The managed launcher targets macOS.

Once browser preview works, connect the supported panel and run:

```sh
zsh scripts/studioctl restart
zsh scripts/studioctl status
```

Open [Reflktive in panel mode](http://127.0.0.1:8910/). Select a scene and it appears on the LCD automatically. Edits and Undo update the display as they save. If you configure an automation rule, it can temporarily show a different scene. The browser edits the scene and a local hidapi sender handles USB. **Advanced → System → Sender acknowledgment** reports the last completed transfer. Check the LCD itself to confirm what it displays.

Run `zsh scripts/studioctl stop` when finished. Use one panel runtime at a time. For environment overrides, runtime data, and logging, see [configuration](docs/configuration.md).

## Widgets and optional sources

Build full-screen or split scenes with Clock, Photos, System Health, Timer, Big Number, News, and Weather. Edits save automatically, and **Undo** reverses a committed edit. Use **Sources** to configure Weather, Sports scores, and optional AI Usage. AI Usage needs a separately installed and configured `quota-axi`. A [settings example](source-settings.example.json) is available for manual configuration. See [configuration](docs/configuration.md) for source opt-in, local data paths, and which requests leave your Mac.

Use **Sources → Providers** to connect public HTTPS JSON without an API key. Configure a time-of-day rule to show a saved scene on a schedule. See [configuration](docs/configuration.md) for both workflows.

Any program on your Mac can show its own data in a Push data or Big Number widget by posting to `/events`. See [push data](docs/push-data.md).

For local video preview, install FFmpeg on PATH or set `STUDIO_FFMPEG`. Use **Stop** to clear the staged clip and restore the scene. Video playback is optional and panel throughput varies by clip and hardware.

## Troubleshooting

- **Weather, sports, or usage unavailable:** open **Sources**. Set a city or ZIP for Weather, enable your ESPN teams for Sports, or check the quota helper and provider setup for AI usage. Saving refreshes the affected source.
- **Video fails:** use **Check FFmpeg** in the video controls before choosing a clip. If FFmpeg is unavailable, install it or set `STUDIO_FFMPEG` to its local path, then recheck. **Cancel** ends a pending clip check. **Stop** restores the scene during playback.
- **Reflktive will not start:** open **Check Status** in the Finder launcher or run `zsh scripts/studioctl status`. Follow the reported next step. If a different process owns the port, identify it before retrying. The launcher can open the local log or offer **Start Preview Only** after a startup timeout.
- **Panel absent or disconnected:** Keep editing while Reflktive reconnects in the background. Retry delays increase up to 30 seconds. **Advanced → System** shows the last sender acknowledgment. Use preview-only mode when you want panel output disabled.
- **Stale browser connection:** Reflktive marks the editor offline and reconnects in place. Review the current scene before retrying any edit interrupted by the disconnect.

## Built with and verified by

Python and FastAPI serve the local editor, Playwright and Chromium render scenes, and hidapi talks to the USB panel. FFmpeg handles optional video.

Build and test from the source checkout:

```sh
.venv/studio/bin/python -m pytest -q
.venv/studio/bin/python -m build
```

The public suite covers Studio using synthetic inputs and fake senders. Internal release-tool and owner sitting-guide checks are kept separately from the public application tests. [Public CI](.github/workflows/public-checks.yml) also checks the installed wheel, Open canvas workflows, connection recovery and video/error paths without a panel. Release installs use [constraints-release.txt](constraints-release.txt) to pin resolved runtime/test dependencies. The build backend is pinned separately.

See [architecture](docs/architecture.md), [how it was built](docs/how-it-was-built.md), [contribution/release flow](CONTRIBUTING.md), [security reporting](SECURITY.md) and [changelog](CHANGELOG.md). Public releases are curated snapshots from a private canonical development repository.

## Licenses and attribution

Original project source is MIT. The adapted native driver/helper and identified tests are GPL-3.0-or-later; sample photographs are CC0. Preserve the component-specific notices in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) and [LICENSES](LICENSES/index.md). Generated weather artwork is identified there. The entire distribution is not offered under MIT alone.

[Open-Meteo](https://open-meteo.com/) supplies weather data under its [attribution conditions](https://open-meteo.com/en/licence) and [service terms](https://open-meteo.com/en/terms). The free endpoint is for non-commercial use. Other live feeds and optional tools have their own conditions.

This project is provided as is, with no commitment to ongoing maintenance. It is unaffiliated with Thermalright and the external data providers. Hardware compatibility is limited to the recorded device; reliability across other hardware and sustained configurations requires separate evidence.
