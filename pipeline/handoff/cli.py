"""Commands: convert fidelity outputs, ingest one capsule, print an eval report.

`investigate`, `decide`, `result`, and `handoff` do the whole case on one laptop
without Docker. They keep it in `var/` (or HANDOFF_VAR_DIR). `serve` runs the API
and the worker in one process on the same `var/`, for the screen.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

import httpx

from handoff.convert import capsule_from_sil_run, convert_tree, load_capsule_dir
from handoff.evaluate import evaluate, format_report
from handoff.report import markdown
from handoff.resources import FileObjectStore, Services, Settings, build_provider, build_services
from handoff.workflow import MissingCapsule, NotWaiting, RejectedCapsule, add_result, decide, get_capsule, investigate, submit

VAR = Path(__file__).resolve().parents[1] / "var"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local failure-handoff pipeline")
    sub = parser.add_subparsers(dest="command", required=True)

    convert = sub.add_parser("convert", help="fidelity run/sweep JSON -> capsule folders")
    convert.add_argument("source", type=Path)
    convert.add_argument("-o", "--out", type=Path, required=True)
    convert.add_argument("--revision", default=None)

    ingest = sub.add_parser("ingest", help="POST a capsule folder and wait for the diagnosis")
    ingest.add_argument("folder", type=Path)
    ingest.add_argument("--api", default="http://localhost:8088")
    ingest.add_argument("--timeout", type=float, default=90)

    report = sub.add_parser("eval", help="score the agent and the rules against expected.json labels")
    report.add_argument("folder", type=Path, nargs="?", default=Path("fixtures/capsules_esmini"))
    report.add_argument("--provider", choices=("mock", "bedrock", "openai"), default=None)

    report.add_argument("--model", action="append", help="repeat the option to compare models (openai, bedrock)")
    report.add_argument("--repeat", type=int, default=1, help="runs per capsule, to see whether the answer stays the same")

    local = sub.add_parser("investigate", help="investigate a capsule folder, or a SIL run JSON that came alone, on this laptop")
    local.add_argument("source", type=Path)
    local.add_argument("--provider", choices=("mock", "bedrock", "openai"), default=None)
    local.add_argument("--model")
    choice = sub.add_parser("decide", help="approve or decline the run on the test team's simulator")
    choice.add_argument("capsule_key")
    choice.add_argument("answer", choices=("approve", "decline"))
    choice.add_argument("--by", required=True)
    back = sub.add_parser("result", help="put in the approved run")
    back.add_argument("capsule_key")
    back.add_argument("file", type=Path)
    page = sub.add_parser("handoff", help="print the handoff page")
    page.add_argument("capsule_key")
    serve = sub.add_parser("serve", help="the API and the worker in one process, on this laptop's var/")
    serve.add_argument("--port", type=int, default=8088)
    serve.add_argument("--provider", choices=("mock", "bedrock", "openai"), default=None)

    args = parser.parse_args(argv)
    if args.command == "convert":
        written = convert_tree(args.source, args.out, revision=args.revision)
        for path in written:
            print(path)
        print(f"{len(written)} capsules")
        return 0
    if args.command == "ingest":
        return _ingest(args.folder, args.api, args.timeout)
    if args.command == "serve":
        return _serve(args.port, args.provider)
    if args.command != "eval":
        return _on_this_laptop(args)
    try:
        providers = [build_provider(_settings(args.provider, model)) for model in args.model or [None]]
    except RuntimeError as exc:
        print(exc)
        return 2
    print("\n\n".join(format_report(evaluate(args.folder, provider, repeat=args.repeat)) for provider in providers))
    return 0


def _settings(provider: str | None, model: str | None) -> Settings:
    settings = Settings.from_env()
    settings.llm_provider = provider or settings.llm_provider
    if model:
        settings.openai_model = settings.bedrock_model_id = model
    return settings


def _laptop(provider: str | None = None, model: str | None = None) -> Services:
    var = Path(os.environ.get("HANDOFF_VAR_DIR") or VAR)
    var.mkdir(parents=True, exist_ok=True)
    settings = _settings(provider, model)
    settings.database_url, settings.database_admin_url = f"sqlite:///{(var / 'handoff.db').as_posix()}", None
    settings.redis_url = None
    return build_services(settings, objects=FileObjectStore(var / "objects"))


def _on_this_laptop(args) -> int:
    try:
        if args.command == "investigate":
            services = _laptop(args.provider, args.model)
            tenant = services.settings.tenant
            capsule = load_capsule_dir(args.source) if args.source.is_dir() else capsule_from_sil_run(args.source, tenant_id=tenant)
            key, tenant = submit(services, capsule)["capsule_key"], capsule.manifest.tenant_id
            investigate(services, {"detail": {"capsule_key": key, "tenant_id": tenant}})
            view = get_capsule(services, key, tenant)
        else:
            # These make no model call, so they must not ask for a key.
            services = _laptop("mock")
            key, tenant = args.capsule_key, services.settings.tenant
            if args.command == "decide":
                view = decide(services, key, tenant, approved=args.answer == "approve", by=args.by)
            elif args.command == "result":
                view = add_result(services, key, tenant, json.loads(args.file.read_text(encoding="utf-8")))
            else:
                view = get_capsule(services, key, tenant)
                if view is None:
                    raise MissingCapsule(key)
    except MissingCapsule as exc:
        print(f"capsule not found: {exc}")
        return 1
    except (NotWaiting, RejectedCapsule, RuntimeError, ValueError, OSError) as exc:
        print(exc)
        return 1
    print(markdown(view))
    return 0


def _serve(port: int, provider: str | None) -> int:
    """API Gateway, EventBridge, SQS, and the worker in one process. The queue is in memory, the case in var/."""
    import threading

    import uvicorn

    from handoff.api import create_app
    from handoff.workflow import process_one

    from handoff.reproduction import default_backend

    print(f"experiments run on {default_backend()}")  # stops here when esmini is missing
    services = _laptop(provider)
    stop = threading.Event()

    def work() -> None:
        while not stop.is_set():
            try:
                if not process_one(services):
                    stop.wait(0.3)
            except Exception as exc:  # keep serving; the capsule row says failed after three attempts
                print(f"worker: {type(exc).__name__}: {exc}")

    threading.Thread(target=work, name="worker", daemon=True).start()
    try:
        uvicorn.run(create_app(services), host="127.0.0.1", port=port)
    finally:
        stop.set()
    return 0


def _ingest(folder: Path, api: str, timeout: float) -> int:
    capsule = load_capsule_dir(folder)
    body = {
        "manifest": capsule.manifest.model_dump(),
        "result": capsule.result.model_dump(),
        "local_csv": (folder / "telemetry" / "local.csv").read_text(encoding="utf-8"),
        "sil_csv": (folder / "telemetry" / "sil.csv").read_text(encoding="utf-8"),
    }
    deadline = time.monotonic() + timeout
    client = httpx.Client(timeout=10)
    while True:
        try:
            health = client.get(f"{api}/health")
            if health.status_code == 200:
                break
        except httpx.HTTPError:
            pass
        if time.monotonic() > deadline:
            print(f"API at {api} did not become healthy")
            return 1
        time.sleep(1)
    first = client.post(f"{api}/v1/capsules", json=body)
    print(f"ingest {first.status_code} {first.text}")
    if first.status_code not in {200, 202}:
        return 1
    second = client.post(f"{api}/v1/capsules", json=body)
    print(f"duplicate {second.status_code} {second.text}")
    key = first.json()["capsule_key"]
    while time.monotonic() < deadline:
        found = client.get(f"{api}/v1/capsules/{key}")
        if found.status_code == 200 and found.json().get("status") == "diagnosed":
            payload = found.json()
            print(json.dumps({
                "capsule_key": key,
                "idempotency_key": payload["idempotency_key"],
                "rules": payload["diagnoses"].get("rules", {}).get("primary_layer"),
                "agent": payload["diagnoses"].get("agent", {}).get("primary_layer"),
                "experiments": payload["diagnoses"].get("experiments", {}).get("primary_layer"),
                "summary": payload["diagnoses"].get("agent", {}).get("summary"),
            }, indent=2))
            return 0
        time.sleep(0.5)
    print("timed out waiting for a diagnosis")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
