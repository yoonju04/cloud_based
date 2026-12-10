"""Commands: convert fidelity outputs, ingest one capsule, print an eval report."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import httpx

from handoff.convert import convert_tree, load_capsule_dir
from handoff.evaluate import evaluate, format_report
from handoff.resources import Settings, build_provider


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
    report.add_argument("folder", type=Path, nargs="?", default=Path("fixtures/capsules"))
    report.add_argument("--provider", choices=("mock", "bedrock", "openai"), default=None)

    args = parser.parse_args(argv)
    if args.command == "convert":
        written = convert_tree(args.source, args.out, revision=args.revision)
        for path in written:
            print(path)
        print(f"{len(written)} capsules")
        return 0
    if args.command == "ingest":
        return _ingest(args.folder, args.api, args.timeout)
    settings = Settings.from_env()
    if args.provider:
        settings.llm_provider = args.provider
    try:
        provider = build_provider(settings)
    except RuntimeError as exc:
        print(exc)
        return 2
    text = format_report(evaluate(args.folder, provider))
    print(text)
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
                "summary": payload["diagnoses"].get("agent", {}).get("summary"),
            }, indent=2))
            return 0
        time.sleep(0.5)
    print("timed out waiting for a diagnosis")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
