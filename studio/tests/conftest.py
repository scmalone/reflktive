"""Keep the pytest process network-inert.

U15/U11 populate `studio.sources.builtin.BUILTIN_SOURCES`, and
`create_app(sources=None)` — the default for most server tests — resolves to
that list (`studio/server.py:102`). Any test that enters the app lifespan
would then poll api.open-meteo.com (or run quota-axi) from the test process.
No test opts into the builtin sources, so rebind the name `create_app` reads
to the empty list for every test; the real list stays intact in
`studio.sources.builtin` for the source-level tests, and main.py's kill-switch
behavior is covered in test_main.py.
"""
import pytest


@pytest.fixture(autouse=True)
def _no_builtin_sources_in_tests(monkeypatch):
    monkeypatch.setattr("studio.server.BUILTIN_SOURCES", [])


@pytest.fixture(autouse=True)
def _no_logo_prefetch_thread_in_tests(monkeypatch):
    """U34: the sports source starts its one-time logo download on a
    background thread from `poll()`. Tests that want it inject `spawn`; every
    other test gets a no-op so no thread makes requests behind an assertion."""
    monkeypatch.setattr("studio.sources.sports_scores._spawn_thread", lambda *a, **k: None)


@pytest.fixture(autouse=True)
def _isolated_data_dir(monkeypatch, tmp_path_factory):
    """Point `data_dir()` at a fresh temp folder for every test. Found
    2026-09-28: sources built without an explicit `logo_dir` read the real
    `~/Library/Application Support/Thermalright Display/team-logos`, so a
    populated cache on this Mac changed test results (and a drawn team's
    logo download could have written there). Tests that set the variable
    themselves still override this. The folder starts with the sports
    source's one-time logo download marked complete, so a source on the
    default folder never starts it (prefetch tests pass their own
    `logo_dir`)."""
    data = tmp_path_factory.mktemp("data")
    (data / "team-logos").mkdir()
    (data / "team-logos" / ".prefetch-complete").write_text("complete\n")
    monkeypatch.setenv("THERMALRIGHT_DISPLAY_DATA_DIR", str(data))


@pytest.fixture(autouse=True)
def _restore_widget_registry():
    """U18: registering template widgets writes into WIDGET_SPECS and
    TEMPLATES (main.py does it at startup, tests do it directly). Put both
    back after every test so no registration leaks into the next one."""
    from studio import widget_specs

    specs = dict(widget_specs.WIDGET_SPECS)
    try:
        from studio import widget_templates
    except ImportError:  # the base commit, before U18
        widget_templates = None
    templates = dict(widget_templates.TEMPLATES) if widget_templates else None
    yield
    widget_specs.WIDGET_SPECS.clear()
    widget_specs.WIDGET_SPECS.update(specs)
    if widget_templates is not None:
        widget_templates.TEMPLATES.clear()
        widget_templates.TEMPLATES.update(templates)


@pytest.fixture(autouse=True)
def _browser_helpers_act_unsandboxed(monkeypatch):
    """Tests stub Playwright's per-context API; run them as if outside Claude's sandbox."""
    from studio import sandbox_browser
    monkeypatch.setattr(sandbox_browser, "IN_SANDBOX", False)
