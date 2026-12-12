"""Provider manifest loader: strict validation, one bad provider is skipped
with a reason and never blanks the rest."""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from studio.providers.mapper import PathError, parse_path
from studio.widget_specs import SettingField, validate_field
from studio.widget_templates import FIELD_TYPES, KEY_RE, _ManifestError, _text

REPO_DIR = Path(__file__).parent / "builtin"
ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
PLACEHOLDER_RE = re.compile(r"\{\{([^{}]*)\}\}")
MIN_INTERVAL = 60
MAX_INTERVAL = 86400
MAX_MANIFEST_BYTES = 32 * 1024
ALLOWED_HEADERS = {"accept": "Accept", "user-agent": "User-Agent"}
TOP_KEYS = {"version", "id", "title", "request", "settings", "interval_seconds", "stale_after", "map"}
SETTING_KEYS = {"key", "label", "type", "required", "default", "choices", "pattern", "minimum", "maximum", "max_length"}


@dataclass(frozen=True)
class Provider:
    id: str
    title: str
    origin: str
    folder: Path
    url: str
    host: str
    headers: dict
    settings: tuple[SettingField, ...]
    required: frozenset
    interval: int
    stale_after: int
    map_title: str | None
    fields: dict  # name -> (path text, parsed steps)

    @property
    def source_id(self) -> str:
        return f"push:{self.id}"


@dataclass(frozen=True)
class Skipped:
    id: str
    origin: str
    folder: Path
    reason: str


def _placeholders(text: str, keys: set[str], what: str) -> None:
    for match in PLACEHOLDER_RE.finditer(text):
        name = match.group(1)
        if not name.startswith("setting:") or name[8:] not in keys:
            raise _ManifestError(f"{what} uses unknown placeholder {{{{{name}}}}}")
    if PLACEHOLDER_RE.sub("", text).count("{{") or PLACEHOLDER_RE.sub("", text).count("}}"):
        raise _ManifestError(f"{what} has a malformed placeholder")


def _setting(raw: object, seen: set[str]) -> tuple[SettingField, bool]:
    if not isinstance(raw, dict):
        raise _ManifestError("each setting must be an object")
    unknown = set(raw) - SETTING_KEYS
    if unknown:
        raise _ManifestError(f"unknown setting attribute {sorted(unknown)[0]!r}")
    key = raw.get("key")
    if not isinstance(key, str) or not KEY_RE.match(key) or key in seen:
        raise _ManifestError(f"setting key {key!r} must be unique camelCase letters and digits")
    seen.add(key)
    ftype = raw.get("type")
    if ftype not in FIELD_TYPES:
        raise _ManifestError(f"setting {key!r} type must be one of {', '.join(FIELD_TYPES)}")
    required = raw.get("required", False)
    if not isinstance(required, bool):
        raise _ManifestError(f"setting {key!r} required must be true or false")
    pattern = raw.get("pattern")
    if pattern is not None:
        if ftype != "text" or not isinstance(pattern, str) or len(pattern) > 120:
            raise _ManifestError(f"setting {key!r} pattern is only for text, up to 120 characters")
        try:
            re.compile(pattern)
        except re.error:
            raise _ManifestError(f"setting {key!r} pattern is not a valid expression") from None
    choices = raw.get("choices", [])
    if ftype == "choice":
        if not isinstance(choices, list) or not choices:
            raise _ManifestError(f"setting {key!r} needs a list of text choices")
        for choice in choices:
            _text(choice, "choice", 80)
    elif "choices" in raw:
        raise _ManifestError(f"setting {key!r} of type {ftype} cannot have choices")
    defaults = {"text": "", "number": 0, "boolean": False}
    default = raw.get("default", choices[0] if ftype == "choice" else defaults[ftype])
    max_length = raw.get("max_length", 80)
    if isinstance(max_length, bool) or not isinstance(max_length, int) or not 1 <= max_length <= 200:
        raise _ManifestError(f"setting {key!r} max_length must be 1-200")
    bounds = []
    for bound in ("minimum", "maximum"):
        value = raw.get(bound)
        if value is not None:
            if ftype != "number" or isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise _ManifestError(f"setting {key!r} {bound} must be a finite number on a number setting")
        bounds.append(value)
    if None not in bounds and bounds[0] > bounds[1]:
        raise _ManifestError(f"setting {key!r} minimum is above maximum")
    field = SettingField(
        key, _text(raw.get("label"), f"setting {key!r} label", 40), ftype, default,
        choices=tuple(choices) if ftype == "choice" else (),
        minimum=raw.get("minimum"), maximum=raw.get("maximum"), max_length=max_length, pattern=pattern,
    )
    # A required text setting starts empty, so only validate the default of
    # optional ones; required values are validated when supplied.
    if not (required and "default" not in raw):
        try:
            validate_field(field, field.default)
        except ValueError as exc:
            raise _ManifestError(f"default of {key!r}: {exc}") from None
    return field, required


def _interval(data: dict, key: str, default: int) -> int:
    value = data.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not MIN_INTERVAL <= value <= MAX_INTERVAL:
        raise _ManifestError(f"{key} must be a whole number of seconds from {MIN_INTERVAL} to {MAX_INTERVAL}")
    return value


def parse_manifest(data: object, folder_id: str, origin: str, folder: Path) -> Provider:
    if not isinstance(data, dict):
        raise _ManifestError("must be a JSON object")
    unknown = set(data) - TOP_KEYS
    if unknown:
        raise _ManifestError(f"unknown key {sorted(unknown)[0]!r} (credentials are not supported)")
    if type(data.get("version")) is not int or data["version"] != 1:
        raise _ManifestError("version must be 1")
    pid = data.get("id")
    if pid != folder_id or not isinstance(pid, str) or not ID_RE.fullmatch(pid):
        raise _ManifestError("id must match the folder name (lowercase letters, digits, hyphens)")
    title = _text(data.get("title"), "title", 40)
    settings_raw = data.get("settings", [])
    if not isinstance(settings_raw, list):
        raise _ManifestError("settings must be a list")
    seen: set[str] = set()
    pairs = [_setting(raw, seen) for raw in settings_raw]
    request = data.get("request")
    if not isinstance(request, dict) or set(request) - {"url", "headers"}:
        raise _ManifestError("request must be an object with url and optional headers")
    url = _text(request.get("url"), "request.url", 500)
    _placeholders(url, seen, "request.url")
    try:
        host_part = urlsplit(PLACEHOLDER_RE.sub("x", url))
        port = host_part.port
    except ValueError:
        raise _ManifestError("request.url must be a valid HTTPS URL") from None
    if host_part.scheme != "https" or not host_part.hostname:
        raise _ManifestError("request.url must be an https URL")
    if "{{" in re.split(r"[/?#]", url.split("//", 1)[1], maxsplit=1)[0]:
        raise _ManifestError("request.url host must not contain a placeholder")
    if host_part.username is not None or host_part.password is not None or port not in (None, 443):
        raise _ManifestError("request.url must not carry credentials or a custom port")
    headers_raw = request.get("headers", {})
    if not isinstance(headers_raw, dict):
        raise _ManifestError("request.headers must be an object")
    headers = {}
    for name, value in headers_raw.items():
        canonical = ALLOWED_HEADERS.get(str(name).lower())
        if canonical is None:
            raise _ManifestError(f"header {name!r} is not allowed (only Accept and User-Agent)")
        headers[canonical] = _text(value, f"header {name}", 200)
        _placeholders(headers[canonical], seen, f"header {name}")
    interval = _interval(data, "interval_seconds", 900)
    stale = data.get("stale_after", interval * 3)
    if isinstance(stale, bool) or not isinstance(stale, int) or not interval <= stale <= MAX_INTERVAL * 7:
        raise _ManifestError("stale_after must be a whole number of seconds, at least the interval")
    mapping = data.get("map")
    if not isinstance(mapping, dict) or set(mapping) - {"title", "fields"}:
        raise _ManifestError("map must be an object with title and fields")
    map_title = mapping.get("title")
    if map_title is not None:
        map_title = _text(map_title, "map.title", 80)
        _placeholders(map_title, seen, "map.title")
    fields_raw = mapping.get("fields")
    if not isinstance(fields_raw, dict) or not 1 <= len(fields_raw) <= 20:
        raise _ManifestError("map.fields needs 1-20 entries")
    fields = {}
    for name, path in fields_raw.items():
        if not isinstance(name, str) or not KEY_RE.match(name):
            raise _ManifestError(f"field name {name!r} must be camelCase letters and digits")
        try:
            fields[name] = (path, parse_path(path))
        except PathError as exc:
            raise _ManifestError(f"field {name!r}: {exc}") from None
    return Provider(
        pid, title, origin, folder, url, host_part.hostname.lower(), headers,
        tuple(f for f, _ in pairs), frozenset(f.key for f, req in pairs if req),
        interval, stale, map_title, fields,
    )


def _load_one(folder: Path, origin: str, taken: set[str]) -> Provider | Skipped:
    name = folder.name

    def skip(reason: str) -> Skipped:
        return Skipped(name, origin, folder, reason)

    if not ID_RE.match(name):
        return skip("invalid id")
    if name in taken:
        return skip("id taken by an earlier provider")
    path = folder / "manifest.json"
    try:
        raw = path.read_bytes()
    except OSError:
        return skip("missing manifest.json")
    if len(raw) > MAX_MANIFEST_BYTES:
        return skip("manifest.json is over 32 KiB")
    try:
        return parse_manifest(json.loads(raw.decode("utf-8")), name, origin, folder)
    except _ManifestError as exc:
        return skip(f"invalid manifest: {exc}")
    except (UnicodeDecodeError, ValueError, RecursionError):
        return skip("manifest.json is not readable JSON")
    except Exception:  # one bad manifest must never stop the scan or Studio
        return skip("manifest.json could not be loaded")


def scan(dirs: list[tuple[str, Path]]) -> tuple[list[Provider], list[Skipped]]:
    loaded: list[Provider] = []
    skipped: list[Skipped] = []
    taken: set[str] = set()
    for origin, root in dirs:
        if not root.is_dir():
            continue
        try:
            entries = sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
        except OSError:
            skipped.append(Skipped("*", origin, root, "directory is not readable"))
            continue
        for folder in entries:
            result = _load_one(folder, origin, taken)
            if isinstance(result, Provider):
                taken.add(result.id)
                loaded.append(result)
            else:
                skipped.append(result)
    return loaded, skipped


def default_dirs() -> list[tuple[str, Path]]:
    from studio.runtime import data_dir

    return [("repo", REPO_DIR), ("local", data_dir() / "providers")]


def substitute(text: str, values: dict, *, url: bool) -> str:
    """Fill `{{setting:key}}`. CR/LF refused; a URL value is percent-encoded
    per path segment, so `owner/name` keeps its slash while each segment is
    encoded. Empty, `.` and `..` segments are refused."""
    from urllib.parse import quote

    def fill(match: re.Match) -> str:
        value = str(values[match.group(1)[8:]])
        if "\r" in value or "\n" in value:
            raise ValueError("setting contains a line break")
        if not url:
            return value
        segments = value.split("/")
        if any(segment in ("", ".", "..") for segment in segments):
            raise ValueError("setting contains an unsafe path segment")
        return "/".join(quote(segment, safe="") for segment in segments)

    return PLACEHOLDER_RE.sub(fill, text)
