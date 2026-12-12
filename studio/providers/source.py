"""The duck-typed source for one enabled provider."""
from __future__ import annotations

import logging

from studio.providers import fetch as fetch_mod
from studio.providers.fetch import FetchError
from studio.providers.manifest import Provider, substitute
from studio.providers.mapper import resolve, scalar

logger = logging.getLogger(__name__)
MAX_BACKOFF = 3600


def poll_once(provider: Provider, values: dict, fetcher=None) -> dict:
    """One poll -> a push event dict. Raises FetchError with a closed code.
    Never registered, never writes: this is also the Test path."""
    fetcher = fetcher or fetch_mod.fetch_json
    try:
        url = substitute(provider.url, values, url=True)
        headers = {k: substitute(v, values, url=False) for k, v in provider.headers.items()}
        title = substitute(provider.map_title, values, url=False) if provider.map_title else provider.title
    except (KeyError, ValueError):
        raise FetchError("mapping_failed") from None
    data = fetcher(url, headers)
    fields = {name: scalar(resolve(data, steps)) for name, (_, steps) in provider.fields.items()}
    if all(value is None for value in fields.values()):
        raise FetchError("mapping_failed")
    return {"kind": "update", "payload": {"title": title, "fields": fields}}


class ProviderSource:
    def __init__(self, provider: Provider, values: dict, fetcher=None):
        self.provider = provider
        self.values = dict(values)
        self.source_id = provider.source_id
        self.stale_after = float(provider.stale_after)
        self.generation = 0
        self.poll_timeout_seconds = fetch_mod.TOTAL_TIMEOUT + 5
        self._fetcher = fetcher
        self._backoff = 0.0

    @property
    def interval_seconds(self) -> float:
        return max(float(self.provider.interval), self._backoff)

    def poll(self) -> dict:
        try:
            result = poll_once(self.provider, self.values, self._fetcher)
        except FetchError as exc:
            if exc.code == "rate_limited":
                base = max(self._backoff, float(self.provider.interval))
                self._backoff = min(MAX_BACKOFF, max(base * 2, exc.retry_after or 0))
            logger.info("provider %s: %s", self.provider.id, exc.code)
            return {"kind": "error", "payload": {"message": exc.code, "code": exc.code}}
        self._backoff = 0.0
        return result
