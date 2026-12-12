"""One guarded HTTPS GET returning JSON. Failures carry a closed `code`;
library error text is never surfaced (it can contain URLs)."""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import ssl
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

MAX_BYTES = 1024 * 1024
CONNECT_TIMEOUT = 10.0
TOTAL_TIMEOUT = 20.0
USER_AGENT = "reflktive-provider/0.1 (desk display; local)"
JSON_TYPES = ("application/json", "text/json")


class FetchError(Exception):
    def __init__(self, code: str, retry_after: float | None = None):
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


def retry_after_seconds(value: str | None, *, now=None) -> float | None:
    """Seconds from a Retry-After header: delta-seconds or an HTTP date."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - (now or datetime.now(timezone.utc))).total_seconds())


def public_address(host: str, port: int = 443, *, resolver=socket.getaddrinfo) -> str:
    """The first resolved address, refusing any host that resolves to a
    non-public one (loopback, link-local, private, ULA, multicast)."""
    try:
        infos = resolver(host, port, type=socket.SOCK_STREAM)
    except OSError:
        raise FetchError("unreachable") from None
    addresses = []
    for info in infos:
        try:
            addresses.append(ipaddress.ip_address(info[4][0].split("%")[0]))
        except ValueError:
            raise FetchError("unreachable") from None
    if not addresses or not all(a.is_global for a in addresses):
        raise FetchError("unreachable")
    return str(addresses[0])


class _PinnedConnection(http.client.HTTPSConnection):
    """Connects to an address we already validated, with TLS verified
    against the original host name."""

    def __init__(self, host: str, address: str, timeout: float):
        super().__init__(host, 443, timeout=timeout, context=ssl.create_default_context())
        self._address = address

    def connect(self) -> None:
        sock = socket.create_connection((self._address, 443), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


def fetch_json(url: str, headers: dict, *, resolver=socket.getaddrinfo,
               connection_factory=_PinnedConnection, clock=time.monotonic) -> object:
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.port not in (None, 443):
        raise FetchError("unreachable")
    address = public_address(parts.hostname, 443, resolver=resolver)
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    sent = {"Accept": "application/json", "User-Agent": USER_AGENT, **headers}
    conn = connection_factory(parts.hostname, address, CONNECT_TIMEOUT)
    deadline = clock() + TOTAL_TIMEOUT
    expired = threading.Event()

    def expire() -> None:
        # A server that drips bytes inside the socket timeout must still end.
        expired.set()
        sock = getattr(conn, "sock", None)
        try:
            if sock is not None:
                sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    watchdog = threading.Timer(TOTAL_TIMEOUT, expire)
    watchdog.daemon = True
    watchdog.start()
    try:
        try:
            conn.request("GET", target, headers=sent)
            response = conn.getresponse()
            status = response.status
            retry = response.getheader("Retry-After")
            if status == 429 or retry:
                raise FetchError("rate_limited", retry_after_seconds(retry))
            if status != 200:
                raise FetchError(f"http_{status}")
            kind = (response.getheader("Content-Type") or "").split(";")[0].strip().lower()
            if kind not in JSON_TYPES and not kind.endswith("+json"):
                raise FetchError("bad_response")
            declared = response.getheader("Content-Length")
            if declared and declared.isdigit() and int(declared) > MAX_BYTES:
                raise FetchError("too_large")
            body = b""
            while len(body) <= MAX_BYTES:
                chunk = response.read(min(65536, MAX_BYTES + 1 - len(body)))
                if not chunk:
                    break
                body += chunk
                if clock() > deadline:
                    raise FetchError("timeout")
        except FetchError:
            raise
        except (TimeoutError, socket.timeout):
            raise FetchError("timeout") from None
        except (OSError, http.client.HTTPException, ssl.SSLError):
            raise FetchError("timeout" if expired.is_set() else "unreachable") from None
    finally:
        watchdog.cancel()
        conn.close()
    if len(body) > MAX_BYTES:
        raise FetchError("too_large")
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise FetchError("bad_response") from None
