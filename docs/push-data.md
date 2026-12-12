# Push data

Any program on this machine can put live data on the glass without a Studio
code change: it POSTs a **dataset** to loopback `/events` under the source id
`push:<name>`, and a `push_data` widget region set to that dataset shows it as
titled key/value rows.

```zsh
curl -sS -X POST http://127.0.0.1:8910/events \
  -H 'Content-Type: application/json' \
  -d '{"source_id": "push:main", "kind": "update",
       "payload": {"title": "Build", "fields": {"status": "green", "tests": 768, "coverage": 0.91}}}'
```

- `<name>` is 1-64 characters of `[a-z0-9_.:-]`, starting with a letter or
  digit. It is the region's `dataset` setting (default `main`), so the example
  above shows in a `push_data` region left at its defaults. Longer names are
  accepted by `/events` but no region can select them.
- `fields` is an object whose keys become row labels. Values are strings,
  numbers, booleans or null; nested objects and arrays render as compact JSON
  text. Each push **replaces** the whole `fields` object: a key left out of a
  push disappears from the glass.
- `title` is optional and persists across pushes (top-level keys merge). Push
  `"title": null` to clear it. A region's own `title` setting overrides it;
  with neither, the dataset name is the title.
- Omit `at`. Studio stamps the arrival time. A caller-supplied `at` is trusted
  as-is: a future timestamp keeps the dataset fresh until restart, and a past
  one makes it stale on arrival. A dataset with no push for 300 s shows the
  "N min old" pill.
- `{"source_id": "push:main", "kind": "error", "payload": {"message": "sensor offline"}}`
  shows the Error pill and the message under the rows; the data is kept and
  the next `update` clears the error. `{"source_id": "push:main", "kind": "unavailable"}`
  shows the standard Unavailable card.
- Datasets live in memory: a Studio restart empties them until the next push,
  and there is no delete (a mistyped dataset lives until restart).
- Never push secrets. Pushed data is written to the event log
  (`<data dir>/events/`, kept 7 days) and any local program can read it at
  `GET /sources`.
- Requests from a web browser are refused with 403 by design: any request that
  carries an `Origin` header is rejected, so a web page cannot post to Studio.
  Post from a local program (curl, a script, a hook). Bodies over 4 MiB are
  refused with 413.
- Rules in `rules.json` can match a dataset's state like any source, for
  example switching scenes while `push:alert` is active.
- `--demo-sources` adds a fixture dataset, `push:demo`; set a region's dataset
  to `demo` to see it change every 5 s.
