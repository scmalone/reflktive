# Changelog

## [0.2.0]

### Added

- Time-of-day rules can show a saved scene on selected days or overnight. Choose another scene manually and resume automation when ready.
- Sources can set up and test public HTTPS JSON providers, import and remove local manifests, and enable or disable providers. GitHub repo stats and Air quality ship as examples.
- Mark up a Studio preview and save the annotated image locally.
- Automatic Weather can follow this Mac with location permission, even with the editor closed. Weather also supports opt-in nearby photos, Chicago day and night artwork, and optional motion on the current weather icon.

### Changed

- Open Canvas gives the LCD preview more room and puts widget settings directly beneath it. Sources sits beside More, and the scene picker appears when a second scene is saved.
- Clock, System Health, AI Usage, AI Sessions, News and Timer use updated Observatory layouts. System Health shows recent trends, large clocks fit both panel widths, and Sessions pills are larger.
- My Data fits additional rows with an overflow count, and Sports shows the full next opponent when available.
- The Add widget picker lists usable widgets. Existing scenes with unsupported media types still show a clear unavailable message.
- The README opens with a short browser demo filmed with sample data.

## [0.1.1]

### Added
- Sources setup in the editor for Weather (city or ZIP lookup, with a coordinates fallback), Sports scores and AI usage. Saving refreshes the affected source without a restart.
- Six clock faces: Split-flap, Seven-segment LED, CRT scanline, Rotoscoped ink, Green phosphor and Steampunk brass.
- Quick widget presets: Weather (Austin Skyline), Clock (Split-flap), System Health and full-panel stretched Photos.
- Video readiness check before you pick a clip, with a Cancel for a pending check.
- Launcher status that names the next step for a missing runtime, an occupied port, an unrecognized process or a startup timeout, with options to open the log or start preview only.

### Changed
- The editor opens without waiting for the LCD. The panel connects and retries in the background, and a reconnect shows the last sender acknowledgment under Advanced, System.
- A lost browser connection is marked offline and reconnects in place.
- A bad or unreadable video clip is rejected before playback, and a failed clip leaves the saved scene on the display.

## [0.1.0]

### Added
- Initial Reflktive source preview for macOS, with the Twin Tiles icon and support for the tested Trofeo Vision 6.86-inch panel.
- Open canvas editing with automatic commit and Undo, scene rules and overrides, Observatory widgets, Austin weather styles and no-panel preview.
- Native HID helper with preserved GPL notices; local video playback and Stop recovery.
- Independent wheel/source installation checks, synthetic browser acceptance and a macOS CI definition.
- Local source configuration, explicit optional sports/usage opt-in and component/asset notices.

### Fixed
- The Studio preview refreshes clocks, saved timers, and live source widgets while you keep the same scene open.
- Scene selection, saved edits, and Undo update the LCD automatically. Layout changes save with placement, and cancelling a split keeps the original scene.
- Full-display placement works from the widget chooser, optional labels can be cleared, and Photos shows named sample thumbnails.
- Failed panel sends retry with capped backoff, and a replacement helper waits for the previous helper to release the device.
- Foreign browser access to WebSocket state and media staging.
- Untrusted Host access to local HTTP/WebSocket surfaces.
- Missing packaged sample photos and their provenance notice.

### Limitations
- Hardware compatibility is scoped to the recorded panel. Other devices and Linux panel operation are unverified.
- Optional services/tools have separate conditions and can become unavailable.
- No packaged desktop installer or support response-time promise.
