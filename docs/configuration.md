# Configuration and local data

Studio reads `source-settings.json` from its application data directory. The default is `~/Library/Application Support/Thermalright Display/`; use `--data-dir` for terminal startup or THERMALRIGHT_DISPLAY_DATA_DIR for managed startup to choose another directory. This file is local to the installation and must not be committed or included in bug reports.

Copy [the example](../source-settings.example.json) into that directory, edit its values and restart Studio. Weather/sports configuration is read on the first poll of a process. Saved scene edits and browser reloads do not replace these source preferences. No Python edits or credentials are needed for the preview.

## Weather

Set `weather.location` to decimal `latitude,longitude`, within -90..90 and -180..180, and `weather.place` to a short display label. The example's `0,0` is a synthetic placeholder; replace it before enabling useful weather. Missing, malformed or out-of-range settings show `weather not configured` without contacting the provider. An enabled source requests Open-Meteo at most hourly, using the configured coordinates and Fahrenheit units. It does not detect your location.

## Sports

ESPN polling is off until `sports.enabled` is true and `sports.teams` is a nonempty valid list. The site API is an optional unofficial integration with no compatibility promise. Each team needs `key`, `label`, `sport`, `league`, `team_id`, `abbr`, `goal_toasts` and `final_toasts`. For example:

```json
{"key":"example","label":"Example team","sport":"basketball","league":"nba","team_id":"21","abbr":"EX","goal_toasts":false,"final_toasts":false}
```

Use actual ESPN identifiers for the team you want. Path identifiers must start with a letter or digit and contain only letters, digits, dots, underscores or hyphens, up to 64 characters; keys must be unique. At most 32 teams are accepted. Invalid or disabled settings show `sports not configured`, with no scoreboard or logo requests. Scores and team-logo caching use ESPN only after opt-in.

## Usage integration

Usage polling is off unless `usage.enabled` is true. It requires a separately installed, compatible `quota-axi` tool and its existing provider setup. Studio does not install it, sign in, refresh credentials or run an authentication flow. If unavailable, the widget shows its unavailable state.

`usage.executable` defaults to `quota-axi` on PATH. For launchd, prefer a full executable path because the service PATH may be minimal. Paths with spaces are passed as one argument. `usage.providers` selects one or both of `codex` and `claude`; it must be nonempty and contain no duplicates. Studio uses `--no-credential-refresh`. The child inherits the process environment and an explicit executable directory is prepended to PATH for script interpreters; secrets are never added to the repository.

## Requests and storage

- News polls the configured built-in Ars Technica/Electrek RSS feeds. Service status polls Claude/OpenAI status endpoints. These sources need no credentials and are enabled in the ordinary source list. `--demo-sources` uses synthetic sources instead; THERMALRIGHT_DISABLE_BUILTIN_SOURCES=1 disables all built-in polling for isolated checks.
- Outgoing weather requests include your configured coordinates. Sports requests include selected league/team identifiers; RSS/status requests use their fixed feed URLs. External servers receive normal HTTP request metadata. Usage tool traffic depends on that separately installed tool and its existing provider setup.
- Scenes, scene slots, display settings, timers, rules, lock files and cached team logos live under the application data directory. They persist until you remove them. Do not publish this directory.
- Event recording is enabled by default. Files under `events/` retain seven local calendar days, pruning on the first write each day; each daily file is capped at 10,000,000 bytes. System metric events are excluded. Terminal startup accepts `--no-record-events` to opt out. Existing recordings remain on disk when recording is disabled.
- Agent hooks can derive displayed session names from a transcript title, the first suitable prompt line or a working-folder name. Names are clipped to 60 characters and can reach both the panel and recorded events. Review this before connecting hooks to sensitive work; prompts and transcript files are not needed to try the preview.
- A selected video is copied to a private temporary staging directory, up to 2 GiB, replacing the prior clip. Its display name is exposed to Studio; the staged absolute path is kept server-side. Stop, playback error and last-client disconnect clear the current clip. Normal shutdown also clears it. Empty temporary directories can remain, and a crash can leave staged files behind; this is not a durable media library.

Scene/settings errors must not be diagnosed by sharing raw personal logs. Use synthetic examples and inspect any screenshot or report before publishing it.
