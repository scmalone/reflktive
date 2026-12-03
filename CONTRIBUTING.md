# Contributing and release snapshots

Public issues and pull requests are welcome. Include the version, macOS/Python versions, panel USB ID/firmware if relevant, reproduction steps and expected/actual behavior. Use synthetic data. Inspect logs/screenshots before posting; remove credentials, session names and personal file paths.

Development remains in a private canonical repository. Public releases receive curated snapshots with fresh public history. Accepted contributions are carried into canonical development, checked and exported in a later snapshot. A public PR may therefore be closed with a reference to the release containing its change rather than merged directly.

Use the README installation steps and run `python -m pytest -q` with the project environment. Browser gates use their own ports/data directories and synthetic senders or no-panel mode. Never run a physical-panel test as an ordinary automated check. Keep component-specific GPL notices and asset provenance intact.

Release preparation updates the changelog, validates the exact exported files, checks installation/tests and rehearses snapshot updates including file deletions and workflow changes. Publication is an explicit owner action. CI must pass before a release tag is published. No release cadence or response-time commitment is promised.
