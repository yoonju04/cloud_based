from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from backend.service import InvestigationService
from backend.settings import Settings
from p0_capsule.store import ObjectStore
from p3_enterprise.ports import CustomerPermissionBroker, SimpheraIngress
from sil_core.db import make_engine, make_session_factory
from sil_core.errors import PlatformError


class IngestBody(BaseModel):
    tenant_id: str = "demo"
    project_id: str = "aeb"
    actor: str = "sil.engineer"
    workload: str = "cloud_contention"


class ActorBody(BaseModel):
    actor: str = "dev.planner"


class A2ABody(BaseModel):
    topic: str
    t_start: float
    t_end: float
    reason: str = ""
    requester: str = "developer"
    actor: str = "dev.planner"
    actor_roles: list[str] = Field(default_factory=lambda: ["evidence:read"])
    tenant_id: str = "demo"


class ResolveBody(BaseModel):
    approved: bool
    actor: str = "sil.owner"


class ViewerBody(BaseModel):
    planning: str = "buggy"
    actor: str = "dev.planner"


class ConfirmBody(BaseModel):
    hypothesis_id: str
    acknowledge: bool = False
    actor: str = "dev.planner"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _prepare_sqlite_path(settings.database_url)
        engine = make_engine(settings.database_url)
        store = ObjectStore(
            bucket=settings.s3_bucket,
            region=settings.s3_region,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
            endpoint_url=settings.s3_endpoint_url,
            public_endpoint_url=settings.s3_public_endpoint_url,
        )
        store.ensure_bucket()
        app.state.service = InvestigationService(make_session_factory(engine), store, esmini_home=settings.esmini_home,
                                                      llm={"api_key": settings.openai_api_key, "model": settings.openai_model})
        app.state.settings = settings
        app.state.store = store
        yield

    app = FastAPI(title="SIL 실패 재현·인계", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(PlatformError)
    async def _platform_error(_request: Request, exc: PlatformError):
        return JSONResponse(status_code=exc.status, content={"error": exc.code, "message": exc.message})

    @app.get("/health")
    def health():
        s3 = "ok"
        try:
            app.state.store.ensure_bucket()
        except Exception as exc:  # noqa: BLE001
            s3 = exc.__class__.__name__
        return {
            "status": "ok",
            "s3": s3,
            "demo_mode": settings.demo_mode,
            "phases": {
                "P0": "implemented",
                "P1": "deterministic",
                "P2": "local-stub",
                "P3": "stub",
            },
        }

    @app.post("/api/v1/demo/carla-run", tags=["P0"])
    def demo_carla(body: IngestBody | None = None):
        payload = body or IngestBody()
        return app.state.service.ingest_carla(
            tenant_id=payload.tenant_id, project_id=payload.project_id, actor=payload.actor
        )

    @app.get("/api/v1/demo/carla-media/{file_path:path}", tags=["P0"])
    def carla_media(file_path: str):
        from carla_capture.extract import default_run_dir

        root = default_run_dir().resolve()
        target = (root / file_path).resolve()
        if root not in target.parents or not target.is_file():
            raise HTTPException(status_code=404, detail="media not found")
        return FileResponse(target)

    @app.get("/api/v1/latency", tags=["P1"])
    def latency_reports():
        import json as _json

        from our_product.latency_report import METRICS, summarise

        folder = Path(__file__).resolve().parents[1] / "var" / "latency"
        reports = []
        for path in sorted(folder.glob("*.json")) if folder.exists() else []:
            try:
                reports.append({"file": path.name, **summarise(_json.loads(path.read_text(encoding="utf-8")))})
            except (ValueError, KeyError):
                continue
        return {"metrics": [{"key": k, "label": label} for k, label, _ in METRICS], "reports": reports}

    @app.post("/api/v1/demo/cloud-sil", tags=["P0"])
    def demo_cloud_sil(body: IngestBody | None = None):
        payload = body or IngestBody()
        return app.state.service.ingest_cloud_sil(
            tenant_id=payload.tenant_id, project_id=payload.project_id, actor=payload.actor, workload=payload.workload
        )

    @app.post("/api/v1/demo/aeb-137", tags=["P0"])
    def demo_fixture(body: IngestBody | None = None):
        payload = body or IngestBody()
        return app.state.service.ingest_fixture(
            tenant_id=payload.tenant_id, project_id=payload.project_id, actor=payload.actor
        )

    @app.post("/api/v1/failures", tags=["P0"])
    def ingest(body: IngestBody):
        return app.state.service.ingest_fixture(
            tenant_id=body.tenant_id, project_id=body.project_id, actor=body.actor
        )

    @app.get("/api/v1/capsules", tags=["P0"])
    def list_capsules(tenant_id: str | None = None):
        return {"capsules": app.state.service.list_capsules(tenant_id)}

    @app.get("/api/v1/capsules/{capsule_id}", tags=["P0"])
    def get_capsule(capsule_id: str):
        return app.state.service.get_capsule(capsule_id)

    @app.get("/api/v1/capsules/{capsule_id}/revisions/{number}", tags=["P0"])
    def get_revision(capsule_id: str, number: int):
        return app.state.service.get_revision(capsule_id, number)

    @app.get("/api/v1/capsules/{capsule_id}/package", tags=["P0"])
    def package(capsule_id: str):
        return app.state.service.package(capsule_id)

    @app.post("/api/v1/capsules/{capsule_id}/reproduce", tags=["P1"])
    def reproduce(capsule_id: str, body: ActorBody | None = None):
        actor = body.actor if body else "dev.planner"
        return app.state.service.reproduce(capsule_id, actor)

    @app.post("/api/v1/capsules/{capsule_id}/esmini/view", tags=["P1"])
    def esmini_view(capsule_id: str, body: ViewerBody | None = None):
        payload = body or ViewerBody()
        return app.state.service.open_viewer(capsule_id, planning=payload.planning, actor=payload.actor)

    @app.post("/api/v1/capsules/{capsule_id}/diagnose", tags=["P1"])
    def diagnose(capsule_id: str, body: ActorBody | None = None):
        actor = body.actor if body else "diagnosis-orchestrator"
        return app.state.service.diagnose(capsule_id, actor)

    @app.post("/api/v1/capsules/{capsule_id}/a2a", tags=["P1"])
    def create_a2a(capsule_id: str, body: A2ABody):
        return app.state.service.request_a2a(capsule_id, body.model_dump())

    @app.post("/api/v1/a2a/{request_id}/resolve", tags=["P1"])
    def resolve_a2a(request_id: str, body: ResolveBody):
        return app.state.service.resolve_a2a(request_id, approved=body.approved, actor=body.actor)

    @app.post("/api/v1/experiments/{experiment_id}/approval", tags=["P2"])
    def approve_experiment(experiment_id: str, body: ResolveBody):
        return app.state.service.resolve_experiment(experiment_id, approved=body.approved, actor=body.actor)

    @app.post("/api/v1/experiments/{experiment_id}/run", tags=["P2"])
    def run_experiment(experiment_id: str, body: ActorBody | None = None):
        actor = body.actor if body else "dev.planner"
        return app.state.service.run_experiment(experiment_id, actor)

    @app.post("/api/v1/capsules/{capsule_id}/handoff", tags=["P2"])
    def handoff(capsule_id: str, body: ActorBody | None = None):
        actor = body.actor if body else "evidence-handoff"
        return app.state.service.build_handoff(capsule_id, actor)

    @app.post("/api/v1/handoffs/{handoff_id}/accept", tags=["P2"])
    def accept_handoff(handoff_id: str, body: ActorBody | None = None):
        actor = body.actor if body else "planning.engineer"
        return app.state.service.accept_handoff(handoff_id, actor)

    @app.post("/api/v1/capsules/{capsule_id}/root-cause/confirm", tags=["P2"])
    def confirm(capsule_id: str, body: ConfirmBody):
        return app.state.service.confirm_root_cause(
            capsule_id,
            hypothesis_id=body.hypothesis_id,
            acknowledge=body.acknowledge,
            actor=body.actor,
        )

    @app.post("/api/v1/integrations/simphera/events", tags=["P3"])
    def simphera_event():
        try:
            SimpheraIngress().pull_run("unused")
        except NotImplementedError as exc:
            return JSONResponse(status_code=501, content={"phase": "P3", "todo": str(exc)})

    @app.post("/api/v1/integrations/permissions/check", tags=["P3"])
    def permissions():
        try:
            CustomerPermissionBroker().allow("customer", "evidence:read")
        except NotImplementedError as exc:
            return JSONResponse(status_code=501, content={"phase": "P3", "todo": str(exc)})

    return app


def _prepare_sqlite_path(url: str) -> None:
    prefix = "sqlite:///"
    if not url.startswith(prefix) or url.endswith(":memory:") or url == "sqlite://":
        return
    path = Path(url.removeprefix(prefix))
    if path.parent != Path("."):
        path.parent.mkdir(parents=True, exist_ok=True)


app = create_app()
