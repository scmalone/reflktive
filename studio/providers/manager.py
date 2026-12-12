"""Provider lifecycle: installed / enabled / invalid.

Each enabled provider runs under its own `run_sources` task, apart from the
built-ins; a reload restarts only providers whose definition or settings
changed. State (enabled,
settings, approval) lives in one file, never in `source-settings.json`.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path

from studio.providers.fetch import FetchError
from studio.providers.manifest import ID_RE, MAX_MANIFEST_BYTES, Provider, Skipped, default_dirs, parse_manifest, scan
from studio.providers.source import ProviderSource, poll_once
from studio.sources.runner import run_sources
from studio.widget_specs import validate_field

logger = logging.getLogger(__name__)
MAX_TESTS_TOTAL = 2


class SettingsError(ValueError):
    pass


class ProviderChanged(ValueError):
    pass


def fingerprint(provider: Provider) -> str:
    """What the owner approved: the URL template and host."""
    return hashlib.sha256(f"{provider.host}\n{provider.url}".encode()).hexdigest()[:16]


def check_settings(provider: Provider, raw: object) -> dict:
    """Validated values for every declared setting; raises SettingsError."""
    if not isinstance(raw, dict):
        raise SettingsError("settings must be an object")
    unknown = set(raw) - {f.key for f in provider.settings}
    if unknown:
        raise SettingsError(f"unknown setting {sorted(unknown)[0]!r}")
    values = {}
    for field in provider.settings:
        if field.key in raw:
            try:
                values[field.key] = validate_field(field, raw[field.key])
            except ValueError as exc:
                raise SettingsError(str(exc)) from None
        elif field.key in provider.required:
            raise SettingsError(f"{field.key!r} is required")
        else:
            values[field.key] = field.default
    for key in provider.required:
        if values[key] in ("", None):
            raise SettingsError(f"{key!r} is required")
    return values


class ProviderManager:
    def __init__(self, registry, *, state_path: Path, dirs=None, local_dir: Path | None = None,
                 fetcher=None, sleep=asyncio.sleep):
        self.registry = registry
        self.state_path = state_path
        self.dirs = dirs if dirs is not None else default_dirs()
        self.local_dir = local_dir if local_dir is not None else self.dirs[-1][1]
        self.fetcher = fetcher
        self.sleep = sleep
        self.providers: dict[str, Provider] = {}
        self.skipped: list[Skipped] = []
        self._state: dict = {}
        self._sources: dict[str, ProviderSource] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._lock = asyncio.Lock()
        self._testing: set[str] = set()

    # --- persistence -------------------------------------------------
    def _read_state(self) -> dict:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_state(self, state: dict) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.state_path.parent, prefix=".providers-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state, handle, indent=2, sort_keys=True)
            os.replace(tmp, self.state_path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    # --- states ------------------------------------------------------
    def _enabled_values(self, provider: Provider) -> dict | None:
        entry = self._state.get(provider.id)
        if not isinstance(entry, dict) or entry.get("enabled") is not True:
            return None
        if entry.get("approved") != fingerprint(provider):
            return None  # URL or host changed after approval: ask again
        try:
            return check_settings(provider, entry.get("settings", {}))
        except SettingsError:
            return None

    def status(self, provider_id: str) -> str:
        if provider_id in self.providers:
            return "enabled" if self._enabled_values(self.providers[provider_id]) is not None else "installed"
        if any(s.id == provider_id for s in self.skipped):
            return "invalid"
        raise KeyError(provider_id)

    def listing(self) -> list[dict]:
        rows = []
        for p in self.providers.values():
            rows.append({"id": p.id, "title": p.title, "state": self.status(p.id), "origin": p.origin,
                         "host": p.host, "interval_seconds": p.interval, "source_id": p.source_id,
                         "removable": self._removable(p), "approval": fingerprint(p),
                         "settings": [{"key": f.key, "label": f.label, "type": f.type,
                                       "required": f.key in p.required, "choices": list(f.choices),
                                       "default": f.default, "pattern": f.pattern,
                                       "minimum": f.minimum, "maximum": f.maximum,
                                       "max_length": f.max_length}
                                      for f in p.settings]})
        rows += [{"id": s.id, "state": "invalid", "origin": s.origin, "reason": s.reason,
                  "removable": s.id not in self.providers and self._removable(s)} for s in self.skipped]
        return rows

    def _removable(self, provider: Provider | Skipped) -> bool:
        return (provider.origin == "local" and ID_RE.fullmatch(provider.id) is not None
                and provider.folder == self.local_dir / provider.id and not provider.folder.is_symlink())

    # --- reload ------------------------------------------------------
    async def reload(self) -> None:
        """Rescan; start, restart or stop only the providers that changed."""
        async with self._lock:
            await self._reload_locked()

    async def _reload_locked(self) -> None:
        self._state = self._read_state()
        loaded, self.skipped = scan(self.dirs)
        self.providers = {p.id: p for p in loaded}
        desired = {}
        for p in loaded:
            values = self._enabled_values(p)
            if values is not None:
                desired[p.source_id] = (p, values)
        stopping = []
        for source_id, source in list(self._sources.items()):
            wanted = desired.get(source_id)
            if wanted is not None and source.provider == wanted[0] and source.values == wanted[1]:
                continue  # unchanged: keep its task, backoff and in-flight poll
            source.generation += 1  # a poll in flight now lands as a discarded result
            task = self._tasks.pop(source_id)
            task.cancel()
            stopping.append(task)
            del self._sources[source_id]
            if wanted is None:
                self.registry.remove(source_id)
        for source_id, (p, values) in desired.items():
            if source_id in self._sources:
                continue
            source = ProviderSource(p, values, self.fetcher)
            self._sources[source_id] = source
            self._tasks[source_id] = asyncio.create_task(
                run_sources(self.registry, [source], sleep=self.sleep))
        if stopping:
            await asyncio.gather(*stopping, return_exceptions=True)

    @staticmethod
    async def _cancel(task) -> None:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def stop(self) -> None:
        async with self._lock:
            tasks, self._tasks = list(self._tasks.values()), {}
            self._sources = {}
            for task in tasks:
                await self._cancel(task)

    # --- actions -----------------------------------------------------
    async def enable(self, provider_id: str, settings: dict, *, approval: str | None = None) -> None:
        async with self._lock:
            provider = self.providers[provider_id]
            if approval is not None and approval != fingerprint(provider):
                raise ProviderChanged("This provider changed. Reopen setup to review its host.")
            values = check_settings(provider, settings)
            state = self._read_state()
            state[provider_id] = {"enabled": True, "settings": values, "approved": fingerprint(provider)}
            self._write_state(state)
            await self._reload_locked()

    async def disable(self, provider_id: str) -> None:
        async with self._lock:
            if provider_id not in self.providers:
                raise KeyError(provider_id)
            state = self._read_state()
            entry = state.get(provider_id)
            if isinstance(entry, dict):
                entry["enabled"] = False
                self._write_state(state)
            await self._reload_locked()

    async def remove(self, provider_id: str) -> None:
        async with self._lock:
            provider = self.providers.get(provider_id)
            if provider is None:
                provider = next((s for s in self.skipped if s.id == provider_id and self._removable(s)), None)
            if provider is None or not self._removable(provider):
                raise KeyError(provider_id)
            target = provider.folder
            state = self._read_state()
            # Hide the folder from the scanner and restore it if saving
            # the updated approval state fails.
            with tempfile.TemporaryDirectory(dir=self.local_dir, prefix=".removed-") as tmp:
                removed = Path(tmp) / provider_id
                target.rename(removed)
                try:
                    if provider_id in state:
                        del state[provider_id]
                        self._write_state(state)
                except OSError:
                    removed.rename(target)
                    raise
                # Also cover an installed provider that has never polled.
                source_id = f"push:{provider_id}"
                if source_id not in self._sources:
                    self.registry.remove(source_id)
                await self._reload_locked()

    async def add(self, folder: Path) -> str:
        raw = (folder / "manifest.json").read_bytes()
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError("Manifest is over 32 KiB.")
        data = json.loads(raw)
        parse_manifest(data, folder.name, "local", folder)
        return await self.install(data)

    async def install(self, data: dict) -> str:
        name = data.get("id")
        if not isinstance(name, str) or not ID_RE.fullmatch(name):
            raise ValueError("Provider id must use lowercase letters, digits and hyphens.")
        target = self.local_dir / name
        parse_manifest(data, name, "local", target)
        raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError("Manifest is over 32 KiB.")
        async with self._lock:
            loaded, skipped = scan(self.dirs)
            if any(p.id == name for p in (*loaded, *skipped)) or os.path.lexists(target):
                raise FileExistsError(name)
            state = self._read_state()
            if name in state:
                # A manifest deleted outside Studio may have left approval.
                del state[name]
                self._write_state(state)
            self.local_dir.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.local_dir, prefix=".import-") as tmp:
                staged = Path(tmp) / name
                staged.mkdir()
                (staged / "manifest.json").write_bytes(raw)
                staged.rename(target)
            await self._reload_locked()
        return name

    async def test(self, provider_id: str, draft: dict, *, approval: str | None = None) -> dict:
        """One throwaway poll with draft settings: nothing registered or stored."""
        provider = self.providers.get(provider_id)
        if provider is None:
            raise KeyError(provider_id)
        if approval is not None and approval != fingerprint(provider):
            raise ProviderChanged("This provider changed. Reopen setup to review its host.")
        values = check_settings(provider, draft)
        if provider_id in self._testing or len(self._testing) >= MAX_TESTS_TOTAL:
            return {"ok": False, "code": "busy"}
        self._testing.add(provider_id)
        # The slot is held until the thread itself ends, so cancelling the
        # request cannot let tests pile up behind a blocked fetch.
        work = asyncio.ensure_future(asyncio.to_thread(poll_once, provider, values, self.fetcher))

        def release(done: asyncio.Future) -> None:
            self._testing.discard(provider_id)
            if not done.cancelled():
                done.exception()  # an orphaned test must not log "never retrieved"

        work.add_done_callback(release)
        try:
            result = await asyncio.shield(work)
        except FetchError as exc:
            return {"ok": False, "code": exc.code}
        return {"ok": True, "title": result["payload"]["title"], "fields": result["payload"]["fields"]}
