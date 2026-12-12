# Editor files

The browser editor (normal and Advanced modes). `studio/index.html` loads
these plain scripts in the order below; they share one global scope, so a
value declared in one file is visible to the others (owner decision,
2026-12-04: files only, no module boundaries yet).

Rules:
- Add code to the file for its area; keep each file under 800 lines
  (`studio/tests/test_editor_files.py` enforces it).
- Top-level code may declare values and register listeners. Anything that
  talks to Studio or renders at load goes in `start.js`, which loads last.
- A new file must be added to `studio/index.html` and the table below.
- No test checks load order (only `start.js` acts at load), so keep new
  load-time work in `start.js`. A name declared at top level in two files
  stops the page; `test_editor_files.py` catches that.
- Tests that search the source use `editor_source()` in
  `studio/tests/editor_source.py`.

| File | Area |
| --- | --- |
| `shared.js` | Widget lists and labels, the scene state every area reads, small helpers. |
| `connection.js` | The websocket to Studio: connect, liveness, reconnect, sendOp and applying server messages. |
| `region-settings.js` | A selected region's controls: settings form, fit, fallback, source row and setting commits. |
| `widget-browser.js` | Advanced editor's Add widget browser and placement choices. |
| `scene-rail.js` | Advanced editor's scene rail, Edit/Live modes, truth bar and override strip. |
| `timers.js` | Timer Start/Pause/Reset controls. |
| `video.js` | Video picker, FFmpeg readiness, staging and Play/Stop controls. |
| `preview-states.js` | Preview state: simulated widget examples drawn by the server, never sent to the panel. |
| `automation.js` | Automation (Behavior) space, rules, and the Why is this showing? drawer. |
| `sources.js` | Sources space and the /sources and /source-settings loaders. |
| `providers.js` | Add provider stepper in the Sources space (GET /providers, test, enable, disable). |
| `system.js` | System space. |
| `alerts.js` | Agent interrupt strip. |
| `advanced-editor.js` | Advanced (Console) shell, render(), inspector drawer, canvas drag/drop, wiring and keyboard. |
| `normal-shell.js` | Normal (Open canvas) editor: state, Debug switch, shell, canvas, shelf and patching. |
| `normal-panels.js` | Normal editor's generic panel, setting fields, Add widget chooser, keep-half prompt and banner markup. |
| `normal-widget-panels.js` | Normal editor's per-widget panels (Clock, Weather, System health, Timer, Photo) and their button, switch and picture-card controls. |
| `normal-commits.js` | Normal editor's op queue, commits, Undo, replies, retry and setting edits. |
| `normal-actions.js` | Normal editor's actions and event handlers (choose, place, layout, drag) and wiring. |
| `feedback.js` | Mark up the preview and save it to the feedback inbox. |
| `start.js` | Runs last: opens the websocket and loads widget specs once every file is defined. |
