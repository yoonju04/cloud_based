"""Ingest and read API. Stands in for API Gateway in front of FastAPI."""

from __future__ import annotations

import os

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from handoff.evidence import csv_to_ticks
from handoff.models import Capsule, Manifest, PairedResult
from handoff.resources import Services, Settings, build_services
from handoff.workflow import RejectedCapsule, get_capsule, list_audit, list_capsules, submit


class IngestBody(BaseModel):
    manifest: Manifest
    result: PairedResult
    local_csv: str
    sil_csv: str


def create_app(services: Services) -> FastAPI:
    app = FastAPI(title="Agentic Failure Handoff", version="0.1.0")
    app.state.services = services

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "llm": services.settings.llm_provider}

    @app.post("/v1/capsules")
    def ingest(body: IngestBody, x_tenant: str | None = Header(default=None)):
        tenant = x_tenant or body.manifest.tenant_id
        if body.manifest.tenant_id != tenant:
            raise HTTPException(status_code=403, detail="tenant does not match the capsule")
        try:
            capsule = Capsule(
                manifest=body.manifest,
                result=body.result,
                local_ticks=csv_to_ticks(body.local_csv),
                sil_ticks=csv_to_ticks(body.sil_csv),
            )
            accepted = submit(services, capsule)
        except RejectedCapsule as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        code = 202 if accepted["status"] == "queued" else 200
        return JSONResponse(accepted, status_code=code)

    @app.get("/v1/capsules")
    def index(x_tenant: str | None = Header(default=None)) -> dict:
        tenant = x_tenant or services.settings.tenant
        return {"capsules": list_capsules(services, tenant)}

    @app.get("/v1/capsules/{capsule_key}")
    def read(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        tenant = x_tenant or services.settings.tenant
        found = get_capsule(services, capsule_key, tenant)
        if found is None:
            raise HTTPException(status_code=404, detail="capsule not found")
        return found

    @app.get("/v1/capsules/{capsule_key}/audit")
    def audit(capsule_key: str, x_tenant: str | None = Header(default=None)) -> dict:
        tenant = x_tenant or services.settings.tenant
        return {"capsule_key": capsule_key, "entries": list_audit(services, capsule_key, tenant)}

    return app


def main() -> None:
    import uvicorn

    services = build_services(Settings.from_env())
    uvicorn.run(create_app(services), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))


if __name__ == "__main__":
    main()
