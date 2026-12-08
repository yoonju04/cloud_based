"""Run the same stack in the ideal local setup and in the realistic SIL setup.

    python -m fidelity.cli demo                                   both scenarios, local and SIL, on esmini
    python -m fidelity.cli run cut_in sil --play                  one run in the esmini window
    python -m fidelity.cli run hidden_stopped_car sil --backend carla
    python -m fidelity.cli sweep cut_in                           where do local and SIL disagree?
    python -m fidelity.cli reproduce cut_in --play                reproduce the recorded CARLA collision on esmini
    python -m fidelity.cli reproduce path/to/record.json
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

from fidelity import agent
from fidelity.realism import LOCAL, SIL, SINGLE
from fidelity.reproduce import CONDITIONS, Lab, load
from fidelity.run import Result, run
from fidelity.scenarios import BUILDERS, DT_S, build

OUT = Path(__file__).resolve().parents[1] / "artifacts" / "fidelity"
RECORDS = Path(__file__).parent / "records"
LEVELS = {"local": LOCAL, "sil": SIL}


def describe(r: Result) -> str:
    end = f"충돌 t={r.contact_s}s, 상대속도 {r.contact_speed_mps} m/s" if r.verdict == "FAIL" else f"최소 간격 {r.min_gap_m} m"
    seen = ", ".join(f"{n} {t}s" for n, t in r.first_seen_s.items())
    return f"{r.verdict}  {end}  | 제동 요청 {r.brake_request_s}s{' (헛브레이크)' if r.phantom_brake else ''} | 처음 보인 시각: {seen}"


def strongest_braking(r: Result) -> float:
    speeds = [t["ego_speed"] for t in r.ticks]
    window = round(0.25 / DT_S)
    return max(((a - b) / 0.25 for a, b in zip(speeds, speeds[window:])), default=0.0)


def run_and_save(key: str, level: str, backend: str, *, seed: int = 1, play: bool = False) -> Result:
    OUT.mkdir(parents=True, exist_ok=True)
    stem = OUT / f"{key}_{level}_{backend}"
    print(f"[{key}] {level} on {backend}", flush=True)
    with open(f"{stem}.progress.jsonl", "w", encoding="utf-8") as progress:

        def on_tick(tick: dict) -> None:
            # Written as it happens, so a run that dies still shows how far it got.
            progress.write(json.dumps(tick) + "\n")
            progress.flush()
            if backend == "carla" and round(tick["t"] / DT_S) % 20 == 0:
                print("  ", json.dumps({k: tick[k] for k in ("t", "ego_speed", "request", "visible", "cars")}), flush=True)

        try:
            result = run(build(key), LEVELS[level], backend, seed=seed, viewer=play, on_tick=on_tick)
        except Exception:
            Path(f"{stem}.crash.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print(f"crashed. Send {stem}.crash.txt and {stem}.progress.jsonl", flush=True)
            raise
    Path(f"{stem}.json").write_text(json.dumps(result.to_dict()), encoding="utf-8")
    print(f"  {result.simulator}: {describe(result)}")
    if backend == "carla":
        print(f"  strongest braking over 0.25 s: {strongest_braking(result):.1f} m/s^2 (requested 7.5)")
    return result


def demo(backend: str) -> int:
    for key in BUILDERS:
        print(f"\n== {build(key).title} ({key})")
        for level in LEVELS:
            run_and_save(key, level, backend)
        for label, single in SINGLE.items():
            print(f"  {label}: {describe(run(build(key), single, backend))}")
    return 0


def sweep(key: str, backend: str, seeds: int) -> int:
    sc = build(key)
    print(f"{sc.title} — {sc.sweep}\n값 | 로컬 | SIL 충돌 | 헛브레이크 | 최대 감속 m/s²")
    folder = OUT / f"sweep_{key}_{backend}"
    folder.mkdir(parents=True, exist_ok=True)

    def one(value: float, level: str, seed: int) -> Result | None:
        try:
            result = run(build(key, value), LEVELS[level], backend, seed=seed)
        except Exception:  # one bad run must not lose the rest of the sweep
            (folder / f"{value}_{level}_{seed}.crash.txt").write_text(traceback.format_exc(), encoding="utf-8")
            print(f"{value:>5} | {level} seed {seed} crashed: {sys.exc_info()[1]}", flush=True)
            return None
        (folder / f"{value}_{level}_{seed}.json").write_text(json.dumps(result.to_dict()), encoding="utf-8")
        return result

    split: list[float] = []
    for value in sc.sweep_values:
        local = one(value, "local", 0)
        sil = [r for r in (one(value, "sil", s) for s in range(seeds)) if r is not None]
        if local is None or not sil:
            continue
        hits = sum(r.verdict == "FAIL" for r in sil)
        if local.verdict == "PASS" and not local.phantom_brake and hits > 0:
            split.append(value)
        shown = "충돌" if local.verdict == "FAIL" else f"PASS {local.min_gap_m:.1f} m"
        strongest = max(strongest_braking(r) for r in (local, *sil))
        print(f"{value:>5} | {shown} | {hits}/{len(sil)} | {sum(r.phantom_brake for r in sil)}/{len(sil)} | {strongest:.1f}", flush=True)
    print(f"로컬은 통과하고 SIL은 부딪힌 값: {split or '없음'}\nsaved in {folder}")
    return 0


def reproduce(source: str, backend: str, *, play: bool, llm: bool) -> int:
    path = RECORDS / f"{source}_carla_sil.json" if source in BUILDERS else Path(source)
    try:
        lab = Lab(load(path), backend)
    except (OSError, ValueError) as exc:
        print(exc)
        return 2
    print(f"[{lab.scene.title}] {path.name}", flush=True)
    if play:
        print("창 1: 이상적인 로컬", flush=True)
        lab.run((), viewer=True)
        print("창 2: SIL 기록에서 측정한 조건", flush=True)
        lab.run(CONDITIONS, viewer=True)

    def on_step(name: str, args: dict, result: dict) -> None:
        print(f"  에이전트 실행: {name} {args.get('condition', '')}".rstrip(), flush=True)

    found = agent.work(lab, key=None if llm else "", on_step=on_step)
    print("\n" + agent.report(found))
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"reproduced_{path.stem}.json"
    out.write_text(json.dumps(found, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nsaved {out}")
    return 0 if found["reproduction"]["reproduced"] else 1


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run")
    one.add_argument("scenario", choices=sorted(BUILDERS))
    one.add_argument("level", choices=sorted(LEVELS))
    one.add_argument("--seed", type=int, default=1)
    one.add_argument("--play", action="store_true", help="esmini window")
    many = sub.add_parser("sweep")
    many.add_argument("scenario", choices=sorted(BUILDERS))
    many.add_argument("--seeds", type=int, default=None, help="noise seeds per value (esmini 20, carla 3)")
    sub.add_parser("demo")
    again = sub.add_parser("reproduce")
    again.add_argument("record", help="a SIL run record (.json), or a scenario name for the CARLA record in fidelity/records")
    again.add_argument("--play", action="store_true", help="show the local run and the reproduction in the esmini window first")
    again.add_argument("--no-llm", action="store_true", help="numbers only, no language model")
    for command in sub.choices.values():
        command.add_argument("--backend", choices=("esmini", "carla", "python"), default="esmini")
    args = parser.parse_args(argv)
    if args.command == "run":
        run_and_save(args.scenario, args.level, args.backend, seed=args.seed, play=args.play)
        return 0
    if args.command == "reproduce":
        if args.backend == "carla" or (args.play and args.backend != "esmini"):
            parser.error("reproduce runs on esmini (or python, without --play)")
        return reproduce(args.record, args.backend, play=args.play, llm=not args.no_llm)
    return sweep(args.scenario, args.backend, args.seeds or (3 if args.backend == "carla" else 20)) if args.command == "sweep" else demo(args.backend)


if __name__ == "__main__":
    raise SystemExit(main())
