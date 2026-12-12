"""Launch the short-lived macOS Core Location app without involving the editor."""
from __future__ import annotations

import hashlib
import json
import plistlib
import subprocess
import sys
import tempfile
from pathlib import Path

from studio.runtime import data_dir

_SOURCE = Path(__file__).with_suffix(".swift")
_INFO = {
    "CFBundleIdentifier": "com.scmalone.reflktive.location",
    "CFBundleName": "Reflktive Location",
    "CFBundleDisplayName": "Reflktive Location",
    "CFBundleExecutable": "Location",
    "CFBundlePackageType": "APPL",
    "CFBundleVersion": "1",
    "LSUIElement": True,
    "NSLocationUsageDescription": "Reflktive uses your current city for the weather and background on your display.",
    "NSLocationWhenInUseUsageDescription": "Reflktive uses your current city for the weather and background on your display.",
}


def _bundle(root: Path) -> Path:
    target = root / "Reflktive Location.app"
    plist = plistlib.dumps(_INFO)
    stamp = hashlib.sha256(_SOURCE.read_bytes() + plist).hexdigest()
    marker = root / "location-build"
    if marker.exists() and marker.read_text() == stamp and (target / "Contents/MacOS/Location").is_file():
        return target

    # Build and sign outside the live bundle so a failed compile leaves the
    # previously installed helper available.
    with tempfile.TemporaryDirectory(dir=root, prefix="location-build-") as temporary:
        build_root = Path(temporary)
        app = build_root / target.name
        contents = app / "Contents"
        executable = contents / "MacOS/Location"
        executable.parent.mkdir(parents=True)
        (contents / "Info.plist").write_bytes(plist)
        subprocess.run(
            ["/usr/bin/swiftc", "-module-cache-path", str(root / "swift-module-cache"),
             str(_SOURCE), "-o", str(executable)],
            check=True, capture_output=True, timeout=90,
        )
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)],
                       check=True, capture_output=True, timeout=10)
        # Rebuilds must remain at the same path and retain the bundle ID.
        if target.exists():
            target.rename(build_root / "previous.app")
        app.rename(target)
        marker.write_text(stamp)
    return target


def probe_location(*, prompt: bool = False) -> dict:
    if sys.platform != "darwin":
        return {"status": "unavailable"}
    root = data_dir() / "location"
    try:
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        bundle = _bundle(root)
    except (OSError, subprocess.SubprocessError):
        return {"status": "helper_unavailable"}
    try:
        with tempfile.TemporaryDirectory(prefix="request-", dir=root) as request:
            reply = Path(request) / "location.json"
            subprocess.run(["/usr/bin/open", "-W", "-n", "-g", "-a", str(bundle),
                            "--args", str(reply), "prompt" if prompt else "silent"],
                           check=True, capture_output=True, timeout=95 if prompt else 30)
            with reply.open("rb") as stream:
                value = json.loads(stream.read(2048))
            return value if isinstance(value, dict) else {"status": "unavailable"}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {"status": "unavailable"}
