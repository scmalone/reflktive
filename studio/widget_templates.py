"""Template widgets (U18): a folder becomes a widget kind, with no Python.

A template is `<name>/manifest.json` plus `<name>/template.html`. Two places
hold them (owner decision 2A):

- repo: `studio/widget_templates/<name>/`, built-ins that ship with Studio;
- local: `<data dir>/widgets/<name>/`, the owner's own, never committed.

Both are read once at startup (`main.py`, before the scene store loads), so
a restart reloads them. Each loaded template registers a `WidgetSpec` bound
to one pushed dataset (`push:<dataset>`, like `push_data`), and
`studio.widgets.template` draws it in a sandboxed iframe.

`python -m studio.widget_templates` (`studioctl templates`) lists every
folder found with its origin and whether it loaded, so "what is local only"
is one command, not a scan of each folder.
"""
from __future__ import annotations

import json
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path

from studio.widget_specs import (
    WIDGET_KINDS,
    WIDGET_SPECS,
    SettingField,
    WidgetSpec,
    validate_field,
)

logger = logging.getLogger(__name__)

REPO_DIR = Path(__file__).parent / "widget_templates"
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
KEY_RE = re.compile(r"^[a-z][A-Za-z0-9]{0,31}$")
MAX_TEMPLATE_BYTES = 64 * 1024
FIELD_TYPES = ("text", "number", "choice", "boolean")
FIELD_KEYS = {"key", "label", "type", "default", "choices", "minimum", "maximum", "max_length"}

# Same binding field as `push_data`: each region names its dataset.
DATASET_FIELD = SettingField(
    "dataset", "Dataset", "text", "main",
    max_length=64, pattern=r"^[a-z0-9][a-z0-9_.:-]{0,63}$",
)


@dataclass(frozen=True)
class Template:
    name: str
    label: str
    origin: str  # "repo" or "local"
    folder: Path
    html: str
    spec: WidgetSpec


@dataclass(frozen=True)
class Skipped:
    name: str
    origin: str
    folder: Path
    reason: str


# name -> Template for every registered template kind.
TEMPLATES: dict[str, Template] = {}


class _ManifestError(ValueError):
    pass


def default_dirs() -> list[tuple[str, Path]]:
    from studio.runtime import data_dir

    return [("repo", REPO_DIR), ("local", data_dir() / "widgets")]


def _text(value: object, what: str, limit: int) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= limit:
        raise _ManifestError(f"{what} must be text of 1-{limit} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise _ManifestError(f"{what} must not contain control characters")
    return value


def _number(value: object, what: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise _ManifestError(f"{what} must be a finite number")
    return value


def _setting(raw: object, seen: set[str]) -> SettingField:
    if not isinstance(raw, dict):
        raise _ManifestError("each setting must be an object")
    unknown = set(raw) - FIELD_KEYS
    if unknown:
        raise _ManifestError(f"unknown setting attribute {sorted(unknown)[0]!r}")
    key = raw.get("key")
    if key == "dataset":
        raise _ManifestError("setting key 'dataset' is reserved")
    if not isinstance(key, str) or not KEY_RE.match(key):
        raise _ManifestError(f"setting key {key!r} must be camelCase letters and digits")
    if key in seen:
        raise _ManifestError(f"setting key {key!r} is repeated")
    seen.add(key)
    ftype = raw.get("type")
    if ftype not in FIELD_TYPES:
        raise _ManifestError(f"setting {key!r} type must be one of {', '.join(FIELD_TYPES)}")
    # Attributes that do not fit the type are rejected, not dropped.
    allowed = {"choice": {"choices"}, "number": {"minimum", "maximum"}, "text": {"max_length"}}.get(ftype, set())
    for attribute in ("choices", "minimum", "maximum", "max_length"):
        if attribute in raw and attribute not in allowed:
            raise _ManifestError(f"setting {key!r} of type {ftype} cannot have {attribute}")
    choices = raw.get("choices", [])
    if ftype == "choice":
        if not isinstance(choices, list) or not choices:
            raise _ManifestError(f"setting {key!r} needs a list of text choices")
        for choice in choices:
            _text(choice, "choice", 80)
    max_length = raw.get("max_length", 80)
    if isinstance(max_length, bool) or not isinstance(max_length, int) or not 1 <= max_length <= 200:
        raise _ManifestError(f"setting {key!r} max_length must be 1-200")
    if "default" not in raw:
        raise _ManifestError(f"setting {key!r} needs a default")
    field = SettingField(
        key,
        _text(raw.get("label"), f"setting {key!r} label", 40),
        ftype,
        raw["default"],
        choices=tuple(choices) if ftype == "choice" else (),
        minimum=_number(raw.get("minimum"), f"setting {key!r} minimum"),
        maximum=_number(raw.get("maximum"), f"setting {key!r} maximum"),
        max_length=max_length,
    )
    try:
        validate_field(field, field.default)
    except ValueError as exc:
        raise _ManifestError(f"default of {key!r}: {exc}") from None
    return field


def _manifest(path: Path) -> tuple[str, tuple[SettingField, ...]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise _ManifestError(f"not readable JSON ({exc.__class__.__name__})") from None
    if not isinstance(data, dict):
        raise _ManifestError("must be a JSON object")
    if data.get("version") != 1:
        raise _ManifestError("version must be 1")
    label = _text(data.get("label"), "label", 40)
    settings = data.get("settings", [])
    if not isinstance(settings, list):
        raise _ManifestError("settings must be a list")
    seen: set[str] = set()
    return label, tuple(_setting(raw, seen) for raw in settings)


def _load_one(name: str, origin: str, folder: Path, taken: dict[str, str]) -> Template | Skipped:
    def skip(reason: str) -> Skipped:
        return Skipped(name, origin, folder, reason)

    if not NAME_RE.match(name):
        return skip("invalid name")
    if name in WIDGET_KINDS:
        return skip("name taken by a built-in widget")
    if name in taken:
        if taken[name] == "repo" and origin != "repo":
            return skip("shadowed by the repo template")
        return skip("name taken by an earlier template")
    manifest_path = folder / "manifest.json"
    if not manifest_path.is_file():
        return skip("missing manifest.json")
    try:
        label, settings = _manifest(manifest_path)
    except _ManifestError as exc:
        return skip(f"invalid manifest: {exc}")
    template_path = folder / "template.html"
    if not template_path.is_file():
        return skip("missing template.html")
    try:
        raw = template_path.read_bytes()
    except OSError:
        return skip("template.html is not readable")
    if len(raw) > MAX_TEMPLATE_BYTES:
        return skip("template.html is over 64 KiB")
    try:
        body = raw.decode("utf-8")
    except UnicodeDecodeError:
        return skip("template.html is not UTF-8")
    spec = WidgetSpec(
        kind=name,
        label=label,
        settings=(DATASET_FIELD, *settings),
        source_id="push:",
        source_setting="dataset",
    )
    return Template(name, label, origin, folder, body, spec)


def scan(dirs: list[tuple[str, Path]]) -> tuple[list[Template], list[Skipped]]:
    """Every template folder in `dirs`, in order, each loaded or skipped.
    Hidden entries and plain files are ignored. Never raises."""
    loaded: list[Template] = []
    skipped: list[Skipped] = []
    taken: dict[str, str] = {}
    for origin, root in dirs:
        if not root.is_dir():
            continue
        try:
            entries = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            skipped.append(Skipped("*", origin, root, "directory is not readable"))
            continue
        for folder in entries:
            result = _load_one(folder.name, origin, folder, taken)
            if isinstance(result, Template):
                taken[result.name] = result.origin
                loaded.append(result)
            else:
                skipped.append(result)
    return loaded, skipped


def load_templates(dirs: list[tuple[str, Path]] | None = None) -> dict[str, Template]:
    loaded, skipped = scan(default_dirs() if dirs is None else dirs)
    for item in skipped:
        logger.warning("skipping %s template %r (%s): %s", item.origin, item.name, item.folder, item.reason)
    for template in loaded:
        logger.info("loaded %s template %r from %s", template.origin, template.name, template.folder)
    return {template.name: template for template in loaded}


def register_templates(templates: dict[str, Template]) -> None:
    """Make each template a widget kind: scene loading, ops, settings and
    `/widget-specs` all read `WIDGET_SPECS`. `WIDGET_KINDS` stays the
    built-in Python kinds."""
    for name, template in templates.items():
        WIDGET_SPECS[name] = template.spec
        TEMPLATES[name] = template


def listing(dirs: list[tuple[str, Path]] | None = None) -> str:
    dirs = default_dirs() if dirs is None else dirs
    loaded, skipped = scan(dirs)
    order = {origin: index for index, (origin, _) in enumerate(dirs)}
    rows = [(t.origin, t.name, "loaded", t.label) for t in loaded]
    # A folder name that is not a valid kind is shown quoted, so a name with
    # a newline or spaces can never read as a row of its own.
    rows += [(s.origin, s.name if NAME_RE.match(s.name) or s.name == "*" else repr(s.name),
              f"skipped: {s.reason}", "") for s in skipped]
    rows.sort(key=lambda row: (order.get(row[0], len(order)), row[1]))
    width = max([len(row[1]) for row in rows] + [4])
    lines = [f"{name:<{width}}  {origin:<5}  {status}  {label}".rstrip() for origin, name, status, label in rows]
    if not rows:
        lines.append("no template folders found")
    lines.append("")
    lines += [f"{origin}:{' ' * (6 - len(origin))}{root}" for origin, root in dirs]
    return "\n".join(lines)


def main() -> None:
    print(listing())


if __name__ == "__main__":
    main()
