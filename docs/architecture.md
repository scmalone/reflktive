# Architecture

Studio is a local Python service with a browser editor (plain scripts in `studio/static/editor/`, mapped in its README) and a native HID output helper. One scene composition produces the runtime frame; the Live preview receives that frame. Open canvas commits edits with revision checks and keeps a browser preview. Debug can preview an unsaved draft on its separate channel.

```mermaid
flowchart LR
    Browser[Browser editor] <-->|WebSocket| Service[Local Studio service]
    Sources[Local and optional sources] --> Service
    Service --> Store[Scenes and local settings]
    Service --> Renderer[Chromium renderer]
    Renderer --> Frame[Runtime frame]
    Frame --> Browser
    Frame --> Helper[Native HID helper]
    Helper --> Panel[0416:5302 panel]
```

- **Scenes and settings:** normalized scene data, saved slots and local preferences. Open canvas supports Undo and an edit hold. Saved data lives outside the installed package.
- **Sources:** registry snapshots drive weather, usage, sessions, news, status and system/sports widgets. Polls are isolated so one unavailable source does not become invented data for another. Optional sources can remain unconfigured.
- **Rendering:** HTML/CSS widgets share a canvas. Static ticks use the ordinary frame path; animated content can use a persistent Chromium page and bounded live-frame loop. Video temporarily takes over the frame stream, with Stop restoring scene rendering.
- **Transport:** the GPL native helper uses the supported panel's Type 2 HID protocol. Exclusive device locking and bounded sender recovery protect ownership. The full TRCC application is not a runtime dependency.
- **Browser access:** the service binds to loopback. Host authority validation runs before routing. Browser Origin checks constrain WebSocket access, media staging and editor previews. Local non-browser clients remain trusted and can omit Origin. This service is intended for a single user's local machine.

See [local data/configuration](configuration.md) for persistence, requests and recording behavior, and [component notices](../THIRD_PARTY_NOTICES.md) for the MIT/GPL/CC0 split.
