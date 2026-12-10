"""Ingest and read API. Stands in for API Gateway in front of FastAPI."""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from handoff.convert import capsule_from_sil_run
from handoff.evidence import csv_to_ticks
from handoff.models import Capsule, Manifest, PairedResult
from handoff.resources import Services, Settings, build_services
from handoff.report import markdown
from handoff.workflow import MissingCapsule, NotWaiting, RejectedCapsule, add_result, decide, get_capsule, list_audit, list_capsules, list_events, submit


class IngestBody(BaseModel):
    manifest: Manifest
    result: PairedResult
    local_csv: str
    sil_csv: str


# Where the SIMPHERA stand-in finds SIL runs. Each JSON file is one run, named by its file stem.
SIMPHERA_RUNS = Path(os.environ.get("HANDOFF_SIMPHERA_DIR") or Path(__file__).resolve().parents[2] / "sil-failure-platform" / "fidelity" / "records")


def simphera_runs() -> dict[str, Path]:
    if not SIMPHERA_RUNS.is_dir():
        return {}
    return {path.stem: path for path in sorted(SIMPHERA_RUNS.glob("*.json"))}


class DecisionBody(BaseModel):
    approved: bool
    by: str = Field(min_length=1, max_length=64)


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

    @app.get("/v1/events")
    def events(after: int = 0, x_tenant: str | None = Header(default=None)) -> dict:
        """What the notification bell reads. NotifyCollaborators (Slack, Jira) would send the same rows."""
        return {"events": list_events(services, x_tenant or services.settings.tenant, after=after)}

    @app.get("/v1/integrations/simphera/runs")
    def simphera_index() -> dict:
        """SIL runs the SIMPHERA stand-in can hand over. A folder of run JSON, not SIMPHERA itself."""
        runs = []
        for run_id, path in simphera_runs().items():
            record = json.loads(path.read_text(encoding="utf-8"))
            runs.append({"run_id": run_id, "scenario": record.get("scenario"), "simulator": record.get("simulator"),
                         "verdict": record.get("verdict"), "seed": record.get("seed")})
        return {"source": str(SIMPHERA_RUNS), "runs": runs}

    @app.post("/v1/integrations/simphera/runs/{run_id}")
    def simphera_pull(run_id: str, x_tenant: str | None = Header(default=None)):
        """A SIL run that ended arrives alone. The developer's simulator makes its local run, then it is ingested."""
        path = simphera_runs().get(run_id)
        if path is None:
            raise HTTPException(status_code=404, detail="no such SIL run")
        try:
            capsule = capsule_from_sil_run(path, tenant_id=x_tenant or services.settings.tenant)
            accepted = submit(services, capsule)
        except (RejectedCapsule, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return JSONResponse(accepted, status_code=202 if accepted["status"] == "queued" else 200)

    @app.get("/v1/capsules/{capsule_key}/handoff", response_class=PlainTextResponse)
    def handoff(capsule_key: str, x_tenant: str | None = Header(default=None)) -> str:
        return markdown(read(capsule_key, x_tenant))

    @app.post("/v1/capsules/{capsule_key}/sil-simulator/decision")
    def decision(capsule_key: str, body: DecisionBody, x_tenant: str | None = Header(default=None)) -> dict:
        return _step(lambda tenant: decide(services, capsule_key, tenant, approved=body.approved, by=body.by), x_tenant)

    @app.post("/v1/capsules/{capsule_key}/sil-simulator/result")
    def result(capsule_key: str, body: dict, x_tenant: str | None = Header(default=None)) -> dict:
        return _step(lambda tenant: add_result(services, capsule_key, tenant, body), x_tenant)

    def _step(action, x_tenant: str | None) -> dict:
        try:
            return action(x_tenant or services.settings.tenant)
        except MissingCapsule as exc:
            raise HTTPException(status_code=404, detail="capsule not found") from exc
        except NotWaiting as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return app


def main() -> None:
    import uvicorn

    services = build_services(Settings.from_env())
    uvicorn.run(create_app(services), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))


if __name__ == "__main__":
    main()
