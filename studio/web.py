"""Request guards and client broadcast shared by every Studio route.

Every loopback check, browser-Origin check, capped body read and websocket
broadcast goes through here, so a route module never re-implements one.
Modules call `web.broadcast_safe(...)` through the module, not a copied
name, so a test can replace it in one place.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

from fastapi import HTTPException, Request

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def is_loopback(request: Request) -> bool:
    client_host = request.client.host if request.client else None
    return client_host in LOOPBACK_HOSTS


def require_loopback(request: Request, detail: str = "loopback clients only") -> None:
    if not is_loopback(request):
        raise HTTPException(status_code=403, detail=detail)


def browser_origin_allowed(headers: Mapping[str, str]) -> bool:
    """Browser requests must originate from this exact loopback HTTP origin.

    Local non-browser clients may omit Origin. This supplements, rather than
    replaces, the endpoint's existing peer-address checks.
    """
    origin = headers.get("origin")
    if origin is None:
        return True
    try:
        parsed = urlsplit(origin)
        host = headers.get("host", "")
        target = urlsplit("//" + host)
        # Access ports explicitly so malformed/out-of-range values are rejected.
        parsed.port
        target.port
        return (
            origin == f"http://{host}"
            and parsed.scheme == "http"
            and parsed.netloc == host
            and target.hostname in {"127.0.0.1", "localhost", "::1"}
            and parsed.username is None
            and parsed.password is None
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        return False


def require_browser_origin(request: Request, detail: str = "foreign browser origin refused") -> None:
    if not browser_origin_allowed(request.headers):
        raise HTTPException(status_code=403, detail=detail)


def safe_path(base: Path, path: str) -> Optional[Path]:
    """Resolve `path` against `base` and return it only if it stays inside `base`."""
    candidate = (base / path).resolve()
    base_resolved = base.resolve()
    if not candidate.is_relative_to(base_resolved):
        return None
    return candidate


async def read_capped_body(request: Request, limit: int, too_large: HTTPException) -> bytes:
    """Stream the body, refusing it with `too_large` once it passes `limit`
    bytes. Callers check a declared Content-Length first, in their own way."""
    chunks = []
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > limit:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


async def broadcast_safe(payload: dict, targets: list, all_clients: list, *, timeout: float | None = None) -> None:
    """Send `payload` to every client in `targets`. A client whose send fails
    is dropped from `all_clients` (if present) instead of letting the
    exception propagate and kill an unrelated connection's loop."""
    dead = []
    for client in targets:
        try:
            if timeout is None:
                await client.send_json(payload)
            else:
                await asyncio.wait_for(client.send_json(payload), timeout)
        except Exception:
            dead.append(client)
    for client in dead:
        if client in all_clients:
            all_clients.remove(client)
