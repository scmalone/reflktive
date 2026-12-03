# Changelog

## Unreleased

## [0.1.0] release candidate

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
