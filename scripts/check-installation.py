#!/usr/bin/env python3
"""Smoke-check an installed wheel outside the source tree, without a panel.

Install the wheel with the selected Python first, then run this script with
that interpreter. Chromium must be installed for the supported runtime.
"""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys
import tempfile


CHECK = r'''
import os
import re
from importlib.metadata import distribution
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import studio

package = Path(studio.__file__).resolve().parent
source = Path(sys.argv[1]).resolve()
assert package != source / "studio", f"imported source instead of installed package: {package}"
dist = distribution("reflktive")
assert package == Path(dist.locate_file("studio")).resolve(), "package differs from installed distribution"
recorded = {str(path) for path in dist.files or ()}
# Every editor script the installed page loads, read from the page itself.
editor_scripts = re.findall(r'<script src="/static/(editor/[a-z-]+\.js)"></script>', (package / "index.html").read_text())
assert editor_scripts and editor_scripts[-1] == "editor/start.js", "installed page lists no editor scripts"
for name in ["studio/index.html", "studio/static/reflktive-icon.png", "studio/native_panel_sender.py"] + [f"studio/static/{s}" for s in editor_scripts]:
    assert name in recorded, f"resource absent from installed distribution record: {name}"
for name in ["index.html", "static/open-canvas.css", "static/console.css",
             "widget_templates/big_number/manifest.json",
             "widget_templates/big_number/template.html", "native_panel_sender.py",
             "sample-photos/LICENSES.md", "sample-photos/nature-mountain-lake.jpg"] + [f"static/{s}" for s in editor_scripts]:
    assert (package / name).is_file(), f"missing packaged resource: {name}"
assert list((package / "static/weather-templates/austin").glob("*.png"))

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    port = listener.getsockname()[1]
env = dict(os.environ, THERMALRIGHT_DISABLE_BUILTIN_SOURCES="1")
data = Path.cwd() / "isolated data"
with open("studio.log", "w+") as log:
    process = subprocess.Popen(
        [sys.executable, "-I", "-m", "studio.main", "--no-panel",
         "--no-record-events", "--port", str(port), "--data-dir", str(data)],
        env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 30
        while True:
            try:
                with urllib.request.urlopen(base + "/", timeout=1) as response:
                    assert response.status == 200
                break
            except (urllib.error.URLError, TimeoutError):
                if process.poll() is not None or time.monotonic() >= deadline:
                    log.seek(0)
                    raise AssertionError("installed Studio failed startup: " + log.read())
                time.sleep(0.1)
        for path in [f"/static/{s}" for s in editor_scripts] + ["/static/open-canvas.css", "/sample-photos/nature-mountain-lake.jpg", "/render"]:
            with urllib.request.urlopen(base + path, timeout=5) as response:
                assert response.status == 200, path
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
print("Installed resources and isolated no-panel HTTP/start/stop checks passed.")
'''


def main() -> None:
    source = Path(__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory(prefix="thermalright installed check ") as directory:
        subprocess.run(
            [sys.executable, "-I", "-c", CHECK, str(source)],
            cwd=directory,
            check=True,
        )


if __name__ == "__main__":
    main()
