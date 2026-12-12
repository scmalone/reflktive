"""Bounded Wikimedia photo lookup for a confirmed Open-Meteo municipality."""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import tempfile
import time
from html import unescape
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from studio.runtime import data_dir

MAX_PHOTO = 2 * 1024 * 1024
MAX_METADATA = 512 * 1024
MAX_CACHE = 3 * 1024 * 1024
WEEK = 7 * 86400
LICENSES = {
    f"https://creativecommons.org/licenses/{kind}/{version}": f"CC {kind.upper()} {version}"
    for kind in ("by", "by-sa") for version in ("3.0", "4.0")
}
USER_AGENT = "Reflktive/1.0 (https://github.com/scmalone/thermalright-display)"
BUNDLED_CITIES = {4671654: "austin", 4887398: "chicago"}
NEARBY_ART = {4050880: "austin", 4679867: "austin"}  # Buda and Cedar Park


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read(url, host, limit, *, jpeg=False):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != host:
        raise ValueError("unexpected Wikimedia host")
    request = Request(url, headers={"User-Agent": USER_AGENT})
    with build_opener(NoRedirect).open(request, timeout=4) as response:
        if jpeg and response.headers.get_content_type() != "image/jpeg":
            raise ValueError("unexpected photo content type")
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Wikimedia response exceeded its limit")
    return raw


def _query(host, **params):
    url = f"https://{host}/w/api.php?" + urlencode({"format": "json", **params})
    return json.loads(_read(url, host, MAX_METADATA))


def _claims(entity, key):
    return [
        claim["mainsnak"].get("datavalue", {}).get("value")
        for claim in entity.get("claims", {}).get(key, [])
        if claim.get("rank") != "deprecated"
    ]


def _text(value):
    return " ".join(unescape(re.sub(r"<[^>]*>", "", value)).split())


def _lookup(title, geonames):
    titles = "|".join(dict.fromkeys((title, title.split(",")[0])))
    result = _query("www.wikidata.org", action="wbgetentities", sites="enwiki", titles=titles, props="claims")
    entities = [item for item in result["entities"].values() if str(geonames) in _claims(item, "P1566")]
    if len(entities) != 1:
        return None
    images = list(dict.fromkeys(value for value in _claims(entities[0], "P18") if isinstance(value, str)))
    if len(images) != 1:
        return None
    result = _query("commons.wikimedia.org", action="query", titles=f"File:{images[0]}", prop="imageinfo",
                    iiprop="url|extmetadata|size|mime", iiurlwidth=1600, formatversion=2)
    page, = result["query"]["pages"]
    if page.get("missing"):
        return None
    versions = page.get("imageinfo", [])
    if not versions:
        return None
    info = versions[0]
    metadata = {key: field.get("value", "") for key, field in info["extmetadata"].items()}
    license_url = metadata.get("LicenseUrl", "").rstrip("/")
    source = info["descriptionurl"]
    artist = _text(metadata.get("Attribution") or metadata.get("Artist", ""))
    width, height = info.get("thumbwidth", 0), info.get("thumbheight", 0)
    if (license_url not in LICENSES or not artist or len(artist) > 180 or metadata.get("Restrictions")
            or info.get("mime") != "image/jpeg" or not 960 <= width <= 2048 or not 320 <= height <= 1600
            or width < height or urlsplit(source).netloc != "commons.wikimedia.org"
            or urlsplit(source).scheme != "https"):
        return None
    thumbnail = urlsplit(info["thumburl"])
    if thumbnail.netloc not in {"thumb.wikimedia.org", "upload.wikimedia.org"}:
        return None
    image = _read(thumbnail._replace(query="", fragment="").geturl(), thumbnail.netloc, MAX_PHOTO, jpeg=True)
    if not image.startswith(b"\xff\xd8\xff") or not image.endswith(b"\xff\xd9"):
        return None
    key = hashlib.sha256(image).hexdigest()
    return {
        "photo": {"key": key, "artist": artist, "license": LICENSES[license_url],
                  "license_url": license_url, "source": source},
        "image": base64.b64encode(image).decode("ascii"),
    }


def _read_cache(path):
    try:
        with path.open("rb") as stream:
            entry = json.loads(stream.read(MAX_CACHE))
            if isinstance(entry, dict) and type(entry.get("checked")) in {int, float}:
                photo = entry.get("photo")
                if photo is None or isinstance(photo, dict):
                    return entry
    except (OSError, ValueError):
        pass
    return {}


def _save_cache(path, entry):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=".weather-photo-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(entry, stream)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class LocalePhoto:
    """One durable image, with retries kept off the render and request paths."""

    def __init__(self, filename="weather-photo.json"):
        self.filename = filename
        self._retry_at = 0
        self._attempted = None

    def resolve(self, municipality):
        path = data_dir() / self.filename
        entry = _read_cache(path)
        title, geonames = municipality
        now = time.time()
        cached = entry.get("id") == geonames
        if cached and now - entry.get("checked", 0) < WEEK:
            return entry.get("photo")
        if self._attempted == geonames and now < self._retry_at:
            return entry.get("photo") if cached else None
        self._attempted = geonames
        self._retry_at = now + 3600
        try:
            result = _lookup(title, geonames)
            _save_cache(path, {"id": geonames, "checked": now, **(result or {})})
            return result["photo"] if result else None
        except HTTPError as error:
            if error.code in {404, 410} and cached:
                try:
                    _save_cache(path, {"id": geonames, "checked": now})
                except OSError:
                    pass
                return None
            retry_after = error.headers.get("Retry-After", "") if error.headers else ""
            if retry_after.isascii() and retry_after.isdigit() and len(retry_after) < 10:
                self._retry_at = max(self._retry_at, now + int(retry_after))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        return entry.get("photo") if cached else None


def cached_image(geonames, key, filename="weather-photo.json"):
    entry = _read_cache(data_dir() / filename)
    if entry.get("id") != geonames or entry.get("photo", {}).get("key") != key:
        return None
    try:
        return base64.b64decode(entry["image"], validate=True)
    except (KeyError, ValueError, binascii.Error):
        return None
