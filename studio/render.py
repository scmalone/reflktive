from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from playwright.sync_api import sync_playwright

from studio import sandbox_browser

_executor = ThreadPoolExecutor(max_workers=1)


def frame_mime(frame: bytes | None) -> str:
    """JPEG bytes start with FF D8; every other frame is PNG."""
    return "image/jpeg" if frame is not None and frame[:2] == b"\xff\xd8" else "image/png"


class RenderFailedError(Exception):
    """The render page did not load as a 200, so there is no frame to show.

    Deliberately not a RuntimeError: the WebSocket handler re-raises any
    RuntimeError that is not a disconnect."""

    def __init__(self, status: int | None):
        self.status = status
        super().__init__(f"render page returned {status if status is not None else 'no response'}")
_playwright = None
_browser = None


def _get_browser():
    global _playwright, _browser
    if _browser is not None and not _browser.is_connected():
        # Headless Chromium died; without a relaunch every later render fails
        # and the panel stays frozen on its last frame until Studio restarts.
        _browser = None
        if _playwright is not None:
            try:
                _playwright.stop()
            except Exception:
                pass
            _playwright = None
    if _browser is None:
        _playwright = sync_playwright().start()
        _browser = sandbox_browser.launch(_playwright)
    return _browser


def _render_html_to_png_sync(html: str, width: int, height: int) -> bytes:
    browser = _get_browser()
    page = sandbox_browser.new_page(browser, viewport={"width": width, "height": height})
    try:
        page.set_content(html, wait_until="load")
        return page.screenshot()
    finally:
        page.close()


def _render_url_to_png_sync(url: str, width: int, height: int) -> bytes:
    browser = _get_browser()
    page = sandbox_browser.new_page(browser, viewport={"width": width, "height": height})
    try:
        response = page.goto(url, wait_until="load")
        # Playwright does not raise on an HTTP error status; screenshotting
        # the error page would put it on the glass (U20).
        if response is None or response.status != 200:
            raise RenderFailedError(None if response is None else response.status)
        return page.screenshot()
    finally:
        page.close()


# Largest JPEG the panel firmware displays (TRCC Linux, core/protocol.py);
# quality steps follow its encode_jpeg shrink loop.
MAX_PANEL_JPEG_BYTES = 450000
_JPEG_QUALITIES = (95, 85, 75, 60, 45, 30)


class LiveFrameTooLarge(Exception):
    """Even the lowest JPEG quality exceeds the panel's payload limit."""


class LivePage:
    """Persistent page, used only on the single render worker thread."""

    def __init__(self, width: int, height: int, max_bytes: int = MAX_PANEL_JPEG_BYTES):
        self.width = width
        self.height = height
        self.max_bytes = max_bytes
        self.browser = None
        self.page = None
        self.html: str | None = None

    def _ensure_page(self):
        browser = _get_browser()
        if self.page is None or browser is not self.browser or getattr(self.page, "is_closed", lambda: False)():
            if self.page is not None:
                try:
                    self.page.close()
                except Exception:
                    pass  # the old browser may already be disconnected
            self.browser = browser
            self.page = sandbox_browser.new_page(browser, viewport={"width": self.width, "height": self.height})
            if self.html is not None:
                try:
                    self.page.set_content(self.html, wait_until="load")
                except Exception:
                    self.page = None
                    raise
        return self.page

    def set(self, html: str) -> None:
        page = self._ensure_page()
        if html != self.html:
            page.set_content(html, wait_until="load")
            self.html = html

    def frame_jpeg(self) -> bytes:
        if self.html is None:
            raise ValueError("live page has no content")
        for attempt in range(2):
            page = self._ensure_page()
            try:
                for quality in _JPEG_QUALITIES:
                    frame = page.screenshot(type="jpeg", quality=quality)
                    if len(frame) <= self.max_bytes:
                        return frame
            except Exception:
                if attempt:
                    raise
                # A page can close or crash while Chromium remains connected.
                # Recreate it once with the last committed HTML.
                try:
                    page.close()
                except Exception:
                    pass
                self.page = None
                self.browser = None
                continue
            break
        raise LiveFrameTooLarge(f"live JPEG exceeds {self.max_bytes} bytes at minimum quality")

    def close(self) -> None:
        if self.page is not None:
            try:
                self.page.close()
            except Exception:
                pass
        self.page = None
        self.browser = None
        self.html = None


_live_page: LivePage | None = None


def _render_live_frame_sync(html: str, width: int, height: int) -> bytes:
    global _live_page
    if _live_page is None or (_live_page.width, _live_page.height) != (width, height):
        if _live_page is not None:
            _live_page.close()
        _live_page = LivePage(width, height)
    _live_page.set(html)
    return _live_page.frame_jpeg()


def render_live_frame(html: str, width: int, height: int) -> bytes:
    return _executor.submit(_render_live_frame_sync, html, width, height).result()


def _render_url_to_jpeg_sync(url: str, width: int, height: int, max_bytes: int) -> bytes:
    browser = _get_browser()
    page = sandbox_browser.new_page(browser, viewport={"width": width, "height": height})
    try:
        response = page.goto(url, wait_until="load")
        if response is None or response.status != 200:
            raise RenderFailedError(None if response is None else response.status)
        for quality in _JPEG_QUALITIES:
            frame = page.screenshot(type="jpeg", quality=quality)
            if len(frame) <= max_bytes:
                break
        return frame
    finally:
        page.close()


def render_html_to_png(html: str, width: int, height: int) -> bytes:
    return _executor.submit(_render_html_to_png_sync, html, width, height).result()


def render_url_to_png(url: str, width: int, height: int) -> bytes:
    return _executor.submit(_render_url_to_png_sync, url, width, height).result()


def render_url_to_jpeg(url: str, width: int, height: int, max_bytes: int = MAX_PANEL_JPEG_BYTES) -> bytes:
    return _executor.submit(_render_url_to_jpeg_sync, url, width, height, max_bytes).result()


def _shutdown_sync() -> None:
    global _playwright, _browser, _live_page
    if _live_page is not None:
        _live_page.close()
        _live_page = None
    if _browser is not None:
        _browser.close()
        _browser = None
    if _playwright is not None:
        _playwright.stop()
        _playwright = None


def shutdown() -> None:
    # During interpreter teardown the executor may already have been stopped
    # before main.py's atexit callback runs. Treat that as an already-clean
    # renderer rather than turning a normal server exit into a traceback.
    try:
        _executor.submit(_shutdown_sync).result()
    except RuntimeError:
        return
    _executor.shutdown(wait=True)
