"""Provider hookup routes. Loopback and Studio's
own browser origin only; JSON bodies only; the test route takes a provider id
and draft settings, never a manifest."""
from __future__ import annotations

import json

from fastapi import FastAPI, HTTPException, Request

from studio import web
from studio.providers.manager import ProviderChanged, ProviderManager, SettingsError
from studio.providers.manifest import MAX_MANIFEST_BYTES

MAX_BODY_BYTES = 8192


def add_routes(app: FastAPI, manager: ProviderManager) -> None:
    async def body(request: Request, limit: int = MAX_BODY_BYTES) -> dict:
        web.require_loopback(request)
        web.require_browser_origin(request)
        media_type = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if media_type != "application/json":
            raise HTTPException(status_code=415, detail="JSON body required")
        raw = await web.read_capped_body(request, limit, HTTPException(status_code=413, detail="body too large"))
        try:
            value = json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            raise HTTPException(status_code=400, detail="invalid JSON")
        if not isinstance(value, dict):
            raise HTTPException(status_code=422, detail="body must be an object")
        return value

    def settings_of(value: dict) -> dict:
        settings = value.get("settings", {})
        if not isinstance(settings, dict):
            raise HTTPException(status_code=422, detail="settings must be an object")
        return settings

    @app.get("/providers")
    def list_providers(request: Request) -> dict:
        web.require_loopback(request)
        return {"providers": manager.listing()}

    @app.post("/providers")
    async def install_provider(request: Request) -> dict:
        manifest = await body(request, MAX_MANIFEST_BYTES)
        try:
            provider_id = await manager.install(manifest)
        except FileExistsError:
            raise HTTPException(status_code=409, detail="That provider ID is already in use.")
        except (UnicodeError, OverflowError, RecursionError):
            raise HTTPException(status_code=422, detail="Invalid manifest values.")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except OSError:
            raise HTTPException(status_code=500, detail="Studio could not save the manifest.")
        return {"id": provider_id, "state": "installed"}

    @app.post("/providers/{provider_id}/remove")
    async def remove_provider(provider_id: str, request: Request) -> dict:
        await body(request)
        try:
            await manager.remove(provider_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Local provider not found.")
        except OSError:
            raise HTTPException(status_code=500, detail="Studio could not remove the provider.")
        return {"id": provider_id}

    @app.post("/providers/{provider_id}/test")
    async def test_provider(provider_id: str, request: Request) -> dict:
        settings = settings_of(await body(request))
        try:
            return await manager.test(provider_id, settings, approval=request.headers.get("x-provider-approval"))
        except KeyError:
            raise HTTPException(status_code=404, detail="provider not found")
        except SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except ProviderChanged as exc:
            raise HTTPException(status_code=412, detail=str(exc))

    @app.post("/providers/{provider_id}/enable")
    async def enable_provider(provider_id: str, request: Request) -> dict:
        settings = settings_of(await body(request))
        try:
            await manager.enable(provider_id, settings, approval=request.headers.get("x-provider-approval"))
        except KeyError:
            raise HTTPException(status_code=404, detail="provider not found")
        except SettingsError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        except ProviderChanged as exc:
            raise HTTPException(status_code=412, detail=str(exc))
        return {"state": manager.status(provider_id)}

    @app.post("/providers/{provider_id}/disable")
    async def disable_provider(provider_id: str, request: Request) -> dict:
        await body(request)
        try:
            await manager.disable(provider_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="provider not found")
        return {"state": manager.status(provider_id)}
