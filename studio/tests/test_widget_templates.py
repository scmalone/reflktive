"""U18 template widgets: folder loading, registration, the sandboxed iframe
renderer, the Console payload and the repo-versus-local listing.

New names are imported inside each test so each one fails on base for its
own reason. The conftest fixture restores WIDGET_SPECS and TEMPLATES after
every test, so registering here never leaks into other tests.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from studio.scene import Region
from studio.sources.context import RenderContext
from studio.sources.model import SourceSnapshot

REPO_TEMPLATES = Path(__file__).resolve().parent.parent / "widget_templates"

MANIFEST = {
    "version": 1,
    "label": "Probe",
    "settings": [
        {"key": "label", "label": "Label", "type": "text", "default": "", "max_length": 40},
        {"key": "size", "label": "Size", "type": "number", "default": 3, "minimum": 1, "maximum": 9},
    ],
}


def make_template(root: Path, name: str, manifest=MANIFEST, body="<div id='x'>hi</div>") -> Path:
    folder = root / name
    folder.mkdir(parents=True)
    if manifest is not None:
        text = manifest if isinstance(manifest, str) else json.dumps(manifest)
        (folder / "manifest.json").write_text(text)
    if body is not None:
        if isinstance(body, bytes):
            (folder / "template.html").write_bytes(body)
        else:
            (folder / "template.html").write_text(body)
    return folder


def dirs(repo: Path, local: Path) -> list:
    return [("repo", repo), ("local", local)]


# --- loading -----------------------------------------------------------------


def test_a_valid_folder_loads_with_an_implicit_dataset_setting(tmp_path):
    from studio.widget_templates import load_templates

    make_template(tmp_path / "local", "probe")

    templates = load_templates(dirs(tmp_path / "repo", tmp_path / "local"))

    tpl = templates["probe"]
    assert tpl.origin == "local"
    assert tpl.label == "Probe"
    assert tpl.html == "<div id='x'>hi</div>"
    assert [f.key for f in tpl.spec.settings] == ["dataset", "label", "size"]
    dataset = tpl.spec.settings[0]
    assert (dataset.default, dataset.pattern) == ("main", r"^[a-z0-9][a-z0-9_.:-]{0,63}$")
    assert (tpl.spec.source_id, tpl.spec.source_setting) == ("push:", "dataset")


def test_missing_directories_load_nothing(tmp_path):
    from studio.widget_templates import load_templates

    assert load_templates(dirs(tmp_path / "nope", tmp_path / "none")) == {}


def skip_reason(tmp_path, caplog, name, **kwargs) -> str:
    from studio.widget_templates import load_templates, scan

    make_template(tmp_path / "local", name, **kwargs)
    with caplog.at_level("WARNING"):
        templates = load_templates(dirs(tmp_path / "repo", tmp_path / "local"))
    assert name not in templates
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1, warnings
    _, skipped = scan(dirs(tmp_path / "repo", tmp_path / "local"))
    return skipped[0].reason


def test_an_invalid_name_is_skipped(tmp_path, caplog):
    assert skip_reason(tmp_path, caplog, "Bad-Name") == "invalid name"


def test_a_built_in_kind_name_is_skipped(tmp_path, caplog):
    assert skip_reason(tmp_path, caplog, "clock") == "name taken by a built-in widget"


def test_a_missing_manifest_is_skipped(tmp_path, caplog):
    assert skip_reason(tmp_path, caplog, "probe", manifest=None) == "missing manifest.json"


def test_an_unparseable_manifest_is_skipped(tmp_path, caplog):
    reason = skip_reason(tmp_path, caplog, "probe", manifest="{nope")
    assert reason.startswith("invalid manifest")


def test_a_manifest_with_a_bad_setting_is_skipped(tmp_path, caplog):
    bad = dict(MANIFEST, settings=[{"key": "dataset", "label": "D", "type": "text", "default": ""}])
    reason = skip_reason(tmp_path, caplog, "probe", manifest=bad)
    assert reason == "invalid manifest: setting key 'dataset' is reserved"


def test_a_manifest_default_outside_its_bounds_is_skipped(tmp_path, caplog):
    bad = dict(MANIFEST, settings=[
        {"key": "size", "label": "Size", "type": "number", "default": 99, "minimum": 1, "maximum": 9},
    ])
    reason = skip_reason(tmp_path, caplog, "probe", manifest=bad)
    assert reason.startswith("invalid manifest: default")


def test_a_wrong_manifest_version_is_skipped(tmp_path, caplog):
    reason = skip_reason(tmp_path, caplog, "probe", manifest=dict(MANIFEST, version=2))
    assert reason == "invalid manifest: version must be 1"


def test_a_missing_template_is_skipped(tmp_path, caplog):
    assert skip_reason(tmp_path, caplog, "probe", body=None) == "missing template.html"


def test_an_oversized_template_is_skipped(tmp_path, caplog):
    reason = skip_reason(tmp_path, caplog, "probe", body="x" * (64 * 1024 + 1))
    assert reason == "template.html is over 64 KiB"


def test_a_non_utf8_template_is_skipped(tmp_path, caplog):
    assert skip_reason(tmp_path, caplog, "probe", body=b"\xff\xfe") == "template.html is not UTF-8"


def test_a_local_template_cannot_shadow_a_repo_one(tmp_path, caplog):
    from studio.widget_templates import load_templates

    make_template(tmp_path / "repo", "probe")
    make_template(tmp_path / "local", "probe", manifest=dict(MANIFEST, label="Mine"))

    with caplog.at_level("WARNING"):
        templates = load_templates(dirs(tmp_path / "repo", tmp_path / "local"))

    assert templates["probe"].origin == "repo"
    assert templates["probe"].label == "Probe"
    assert any("shadowed by the repo template" in r.getMessage() for r in caplog.records)


def test_an_unreadable_template_is_skipped_not_raised(tmp_path, caplog):
    import os

    folder = make_template(tmp_path / "local", "probe")
    os.chmod(folder / "template.html", 0)
    try:
        reason = None
        from studio.widget_templates import scan

        _, skipped = scan(dirs(tmp_path / "repo", tmp_path / "local"))
        reason = skipped[0].reason
    finally:
        os.chmod(folder / "template.html", 0o644)
    assert reason == "template.html is not readable"


def test_an_unreadable_templates_directory_is_skipped_not_raised(tmp_path):
    import os

    from studio.widget_templates import load_templates, scan

    local = tmp_path / "local"
    make_template(local, "probe")
    os.chmod(local, 0)
    try:
        loaded, skipped = scan(dirs(tmp_path / "repo", local))
        templates = load_templates(dirs(tmp_path / "repo", local))
    finally:
        os.chmod(local, 0o755)
    assert loaded == [] and templates == {}
    assert [s.reason for s in skipped] == ["directory is not readable"]


def test_a_non_finite_bound_is_skipped(tmp_path, caplog):
    bad = '{"version": 1, "label": "P", "settings": [{"key": "n", "label": "N", "type": "number", "default": 1, "minimum": NaN}]}'
    reason = skip_reason(tmp_path, caplog, "probe", manifest=bad)
    assert reason == "invalid manifest: setting 'n' minimum must be a finite number"


def test_a_bad_choice_value_is_skipped(tmp_path, caplog):
    bad = dict(MANIFEST, settings=[
        {"key": "mode", "label": "Mode", "type": "choice", "default": "a", "choices": ["a", ""]},
    ])
    reason = skip_reason(tmp_path, caplog, "probe", manifest=bad)
    assert reason == "invalid manifest: choice must be text of 1-80 characters"


def test_attributes_that_do_not_fit_the_type_are_skipped(tmp_path, caplog):
    bad = dict(MANIFEST, settings=[
        {"key": "t", "label": "T", "type": "text", "default": "", "minimum": 1},
    ])
    reason = skip_reason(tmp_path, caplog, "probe", manifest=bad)
    assert reason == "invalid manifest: setting 't' of type text cannot have minimum"


def test_hidden_entries_and_files_are_ignored_silently(tmp_path, caplog):
    from studio.widget_templates import scan

    local = tmp_path / "local"
    (local / ".git").mkdir(parents=True)
    (local / "notes.txt").write_text("x")

    with caplog.at_level("WARNING"):
        loaded, skipped = scan(dirs(tmp_path / "repo", local))

    assert loaded == [] and skipped == []
    assert caplog.records == []


def test_the_repo_big_number_template_loads_clean(caplog):
    from studio.widget_templates import load_templates

    with caplog.at_level("WARNING"):
        templates = load_templates([("repo", REPO_TEMPLATES)])

    assert templates["big_number"].label == "Big number"
    assert [f.key for f in templates["big_number"].spec.settings] == ["dataset", "field", "label", "unit"]
    assert caplog.records == []


# --- registration ------------------------------------------------------------


def register_probe(tmp_path):
    from studio.widget_templates import load_templates, register_templates

    make_template(tmp_path / "local", "probe")
    register_templates(load_templates(dirs(tmp_path / "repo", tmp_path / "local")))


def test_a_saved_template_region_reloads_as_its_kind(tmp_path):
    from studio.scene import region_from_dict

    register_probe(tmp_path)

    region = region_from_dict({"widget": "probe", "settings": {"label": "L", "size": 4}})

    assert region.widget == "probe"
    assert region.settings == {"dataset": "main", "label": "L", "size": 4}


def test_an_unregistered_kind_still_loads_as_a_clock(tmp_path):
    from studio.scene import region_from_dict

    register_probe(tmp_path)

    assert region_from_dict({"widget": "nosuch"}).widget == "clock"


def test_setWidget_accepts_a_registered_template(tmp_path):
    from studio.ops import apply_op
    from studio.scene import Scene

    register_probe(tmp_path)

    scene = apply_op(Scene.default(), {"type": "setWidget", "region": 0, "widget": "probe"})

    assert scene.regions[0].widget == "probe"


def test_registration_leaves_the_built_in_kind_set_alone(tmp_path):
    from studio.widget_specs import WIDGET_KINDS

    register_probe(tmp_path)

    assert "probe" not in WIDGET_KINDS


# --- rendering ---------------------------------------------------------------


def frame_doc(markup: str) -> str:
    match = re.search(r'srcdoc="([^"]*)"', markup)
    assert match, markup
    return html.unescape(match.group(1))


def data_json(doc: str) -> dict:
    match = re.search(r'<script type="application/json" id="studio-data">(.*?)</script>', doc, re.S)
    assert match, doc
    return json.loads(match.group(1))


def render_probe(tmp_path, settings=None, data=None, pushed=True) -> str:
    from studio.widgets import widget_html

    register_probe(tmp_path)
    sources = {}
    if pushed:
        sources["push:main"] = SourceSnapshot(
            source_id="push:main", state="active", data=data or {}, updated_at=1.0,
        )
    ctx = RenderContext(now=2.0, sources=sources)
    return widget_html(Region(widget="probe", settings=settings or {}), ctx)


def test_template_regions_render_a_sandboxed_frame(tmp_path):
    markup = render_probe(tmp_path)

    assert markup.startswith('<div class="w-inner mode-contain tpl-fill" data-template="probe">')
    assert '<iframe class="tpl-frame" sandbox="allow-scripts" title="Probe" srcdoc="' in markup
    assert markup.count("sandbox=") == 1


def test_the_frame_document_carries_the_csp_and_the_template(tmp_path):
    doc = frame_doc(render_probe(tmp_path))

    assert ('<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
            "script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:\">") in doc
    assert doc.endswith("<body><div id='x'>hi</div></body></html>")


def test_the_frame_data_holds_kind_dataset_settings_and_pushed_data(tmp_path):
    doc = frame_doc(render_probe(tmp_path, {"label": "L"}, {"fields": {"value": 7}}))

    assert data_json(doc) == {
        "kind": "probe",
        "dataset": "main",
        "settings": {"dataset": "main", "label": "L", "size": 3},
        "data": {"fields": {"value": 7}},
    }


def test_nothing_pushed_sends_null_data(tmp_path):
    doc = frame_doc(render_probe(tmp_path, pushed=False))

    assert data_json(doc)["data"] is None


def test_pushed_markup_cannot_close_the_data_script(tmp_path):
    evil = "</script><script>alert(1)</script>&amp;"
    markup = render_probe(tmp_path, data={"fields": {"value": evil}})
    doc = frame_doc(markup)

    assert doc.count("</script>") == 1
    assert "\\u003c/script\\u003e" in doc
    assert "\\u0026amp;" in doc
    assert data_json(doc)["data"]["fields"]["value"] == evil
    assert "<script>alert" not in markup


def test_non_finite_pushed_numbers_send_null_data_not_broken_json(tmp_path):
    doc = frame_doc(render_probe(tmp_path, data={"fields": {"value": float("nan")}}))

    assert data_json(doc)["data"] is None


def test_the_region_label_setting_is_escaped_in_the_frame_title(tmp_path):
    from studio.widget_templates import load_templates, register_templates
    from studio.widgets import widget_html

    make_template(tmp_path / "local", "odd", manifest=dict(MANIFEST, label='A "q" <b>'))
    register_templates(load_templates(dirs(tmp_path / "repo", tmp_path / "local")))

    markup = widget_html(Region(widget="odd"), RenderContext())

    assert 'title="A &quot;q&quot; &lt;b&gt;"' in markup


# --- Console payload ---------------------------------------------------------


def test_widget_specs_flags_templates_and_their_origin(tmp_path):
    from studio.spec_payload import widget_specs_payload

    register_probe(tmp_path)
    by_kind = {w["kind"]: w for w in widget_specs_payload()["widgets"]}

    assert by_kind["probe"]["template"] is True
    assert by_kind["probe"]["origin"] == "local"
    assert by_kind["clock"]["template"] is False
    assert "origin" not in by_kind["clock"]


# --- listing (decision 2's condition) ----------------------------------------


def test_listing_names_each_folder_with_origin_and_status(tmp_path):
    from studio.widget_templates import listing

    make_template(tmp_path / "repo", "big")
    make_template(tmp_path / "local", "probe")
    make_template(tmp_path / "local", "clock")

    text = listing(dirs(tmp_path / "repo", tmp_path / "local"))
    lines = text.splitlines()

    assert re.match(r"^big\s+repo\s+loaded\s+Probe$", lines[0])
    assert re.match(r"^clock\s+local\s+skipped: name taken by a built-in widget$", lines[1])
    assert re.match(r"^probe\s+local\s+loaded\s+Probe$", lines[2])
    assert f"repo:  {tmp_path / 'repo'}" in text
    assert f"local: {tmp_path / 'local'}" in text


def test_listing_shows_an_invalid_name_quoted_so_it_cannot_fake_a_row(tmp_path):
    from studio.widget_templates import listing

    make_template(tmp_path / "local", "x\nbig  repo  loaded")

    text = listing(dirs(tmp_path / "repo", tmp_path / "local"))

    assert not re.search(r"^big\s+repo\s+loaded", text, re.M)
    assert "'x\\nbig  repo  loaded'  local  skipped: invalid name" in text


def test_listing_module_runs_against_the_data_dir(tmp_path):
    import subprocess
    import sys

    make_template(tmp_path / "data" / "widgets", "probe")
    result = subprocess.run(
        [sys.executable, "-m", "studio.widget_templates"],
        cwd=str(Path(__file__).resolve().parents[2]),
        env={"THERMALRIGHT_DISPLAY_DATA_DIR": str(tmp_path / "data"), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert re.search(r"^big_number\s+repo\s+loaded\s+Big number$", result.stdout, re.M)
    assert re.search(r"^probe\s+local\s+loaded\s+Probe$", result.stdout, re.M)
