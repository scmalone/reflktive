"""Validate request authorities before routing into the local Studio app."""
from __future__ import annotations

import re

from fastapi.responses import PlainTextResponse


_HOST = re.compile(rb"(?:localhost|127\.0\.0\.1|\[::1\])(?::([0-9]{1,5}))?", re.IGNORECASE)


class LocalHostMiddleware:
    """Prevent attacker hostnames from becoming same-origin Studio clients.

    This is an authority check, independent of existing endpoint peer-address
    checks. It also covers originless HTTP requests and WebSocket handshakes.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in {"http", "websocket"}:
            hosts = [value for key, value in scope.get("headers", []) if key.lower() == b"host"]
            match = _HOST.fullmatch(hosts[0]) if len(hosts) == 1 else None
            valid = match is not None and (
                match.group(1) is None or 0 < int(match.group(1)) <= 65535
            )
            if not valid:
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 1008})
                else:
                    response = PlainTextResponse("Invalid Studio host", status_code=400)
                    await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
