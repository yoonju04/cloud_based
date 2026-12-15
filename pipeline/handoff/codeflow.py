"""The dev <-> test code loop of a case.

1 코드 인계      the code package the development team sent (version, files, scenario, seed, simulators)
2 클라우드 SIL   the test team's SIL run against the local run, with the KPI verdict
3 AI 분석        where the runs part, which realistic condition the code does not survive,
                 the suspect lines and a change that was tried in simulation before it is suggested
4 개발팀 수정    the developer edits the suspect file in the browser and sends a new version
5 재실행         the test team reruns the same scenario and seed with that version (sandbox.py)
6 결론           PASS ends the case, FAIL goes back to 3 with the history

The analysis is rules over measured numbers (deterministic, the mock path). A real model only
rewrites the explanation from the same facts (provider switch); the numbers never come from it.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import asdict
from datetime import datetime, timezone

from handoff.models import Capsule
from handoff.sandbox import EDITABLE, read_source, run_jobs

STACK = "sil-failure-platform/fidelity/stack.py"
PLANNING = "sil-failure-platform/autonomy/planning.py"
CONTROL = "sil-failure-platform/autonomy/control.py"
SUT_FILES = (STACK, PLANNING, CONTROL)
IN_PATH_LATERAL_M = 1.8

CONDITION_LABEL = {
    "line_of_sight": ("가려짐(라이다 시야)", lambda v: "켜짐" if v else "없음"),
    "lidar_hz": ("라이다 주기", lambda v: f"{v:g} Hz"),
    "position_noise_m": ("위치 노이즈", lambda v: f"{v:g} m"),
    "brake_dead_time_s": ("브레이크 반응 지연", lambda v: f"{v:g}초"),
    "brake_jerk_mps3": ("브레이크 압력 상승", lambda v: "즉시" if v is None else f"{v:g} m/s³"),
    "friction_g": ("노면 마찰", lambda v: "제한 없음" if v is None else f"{v:g} g"),
}
REMOVED_LABEL = {"brake": "브레이크 지연·압력 상승", "sensor": "라이다 10 Hz·위치 노이즈", "sight": "가려짐"}

# Changes the analysis may try, in the order it prefers them when several pass.
CANDIDATES = (
    {"path": STACK, "name": "IN_PATH_M", "to": "2.6", "topic": "in_path"},
    {"path": STACK, "name": "CONFIRM_HITS", "to": "2", "topic": "confirm"},
    {"path": STACK, "name": "IN_PATH_M", "to": "2.2", "topic": "in_path"},
    {"path": PLANNING, "name": "TTC_THRESHOLD_S", "to": "2.0", "topic": "ttc"},
    {"path": PLANNING, "name": "STOP_DISTANCE_FACTOR", "to": "1.0", "topic": "stop_distance"},
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8]


# ---------------------------------------------------------------- versions and patches

def base_sources() -> dict[str, str]:
    return {path: read_source(path) for path in SUT_FILES}


def sources_of(flow: dict, version: str | None = None) -> dict[str, str]:
    """Full source of every SUT file at a version (the base plus that version's edits)."""
    files = base_sources()
    for item in flow["versions"]:
        files.update(item.get("files") or {})
        if item["version"] == (version or flow["current"]):
            break
    return files


def overrides_of(flow: dict, version: str | None = None) -> dict[str, str]:
    base = base_sources()
    return {p: s for p, s in sources_of(flow, version).items() if s != base.get(p)}  # files outside the repository (a zip's own code) always count


def unified(path: str, before: str, after: str) -> str:
    return "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), f"a/{path}", f"b/{path}"))


def changed_lines(before: str, after: str) -> list[int]:
    lines = []
    for tag, _i1, _i2, j1, j2 in difflib.SequenceMatcher(None, before.splitlines(), after.splitlines()).get_opcodes():
        if tag != "equal":
            lines.extend(range(j1 + 1, max(j1 + 1, j2) + 1))
    return lines


def constant(source: str, name: str) -> tuple[int, str] | None:
    for number, line in enumerate(source.splitlines(), start=1):
        found = re.match(rf"^{name}\s*=\s*([^#\s]+)", line)
        if found:
            return number, found.group(1)
    return None


def usages(source: str, name: str) -> list[int]:
    return [n for n, line in enumerate(source.splitlines(), start=1) if name in line and not re.match(rf"^{name}\s*=", line) and not line.lstrip().startswith("#")]


def with_constant(source: str, name: str, value: str) -> str:
    return re.sub(rf"^({name}\s*=\s*)[^#\s]+", rf"\g<1>{value}", source, count=1, flags=re.M)


# ---------------------------------------------------------------- package and KPI (stages 1, 2)

def package(capsule: Capsule) -> dict:
    m = capsule.manifest
    files = [{"path": p, "sha": digest(s), "lines": s.count("\n") + 1} for p, s in base_sources().items()]
    return {
        "version": "v1", "commit": m.code_versions.fidelity_revision, "label": "개발팀이 보낸 기준 버전",
        "stack": m.code_versions.stack, "files": files, "diff_summary": "첫 인계라 이전 버전과의 변경분은 없어요. 아래 파일 전체가 v1이에요.",
        "scenario": m.scenario.key, "title": m.scenario.title, "parameter": m.scenario.parameter, "parameter_value": m.scenario.parameter_value,
        "seed": m.seed, "simulators": {"local": capsule.result.local.simulator, "sil": capsule.result.sil.simulator},
        "realism": {k: v.model_dump() for k, v in m.realism.items()},
    }


def kpi(side: dict) -> dict:
    return {"verdict": side.get("verdict"), "collision": side.get("verdict") == "FAIL", "contact_s": side.get("contact_s"),
            "contact_speed_mps": side.get("contact_speed_mps"), "min_gap_m": side.get("min_gap_m"),
            "brake_request_s": side.get("brake_request_s"), "phantom_brake": bool(side.get("phantom_brake")), "simulator": side.get("simulator", "")}


def passed(side: dict) -> bool:
    return side.get("verdict") == "PASS" and not side.get("phantom_brake")


# ---------------------------------------------------------------- evidence readers

def in_path_gap(tick: dict) -> float | None:
    gaps = [c["gap"] for c in tick["cars"].values() if abs(c["lateral"]) < IN_PATH_LATERAL_M]
    return min(gaps) if gaps else None


def onset(ticks: list[dict], after: float | None) -> float | None:
    """First tick after the brake request where the ego slows down."""
    if after is None:
        return None
    for prev, tick in zip(ticks, ticks[1:]):
        if tick["t"] > after and tick["ego_speed"] < prev["ego_speed"] - 0.02:
            return tick["t"]
    return None


def divergence(local: list[dict], sil: list[dict]) -> dict | None:
    for a, b in zip(local, sil):
        if abs(a["request"] - b["request"]) > 0.5:
            return {"t": a["t"], "signal": "request", "local": a["request"], "sil": b["request"]}
        ga, gb = in_path_gap(a), in_path_gap(b)
        if ga is not None and gb is not None and abs(ga - gb) > 0.5:
            return {"t": a["t"], "signal": "gap", "local": ga, "sil": gb}
    return None


def condition_diff(realism: dict) -> list[dict]:
    rows = []
    for key, (label, fmt) in CONDITION_LABEL.items():
        a, b = realism["local"].get(key), realism["sil"].get(key)
        if a != b:
            rows.append({"key": key, "label": label, "local": fmt(a), "sil": fmt(b)})
    return rows


def decisive(experiments: dict) -> list[dict]:
    """Conditions whose removal made the collision go away, read from the raw numbers."""
    out = []
    for name, row in experiments.items():
        ev = row.get("evidence") or {}
        if not name.startswith("remove_") or "collided" not in ev:
            continue
        lucky = (ev.get("with_recorded_noise") or {}).get("braked_for_no_reason")
        out.append({"removed": ev["removed"], "label": REMOVED_LABEL.get(ev["removed"], ev["removed"]), "runs": ev["runs"], "collided": ev["collided"],
                    "clears": ev["collided"] == 0 and not lucky, "status": row.get("status")})
    return out


# ---------------------------------------------------------------- candidate search (the suggestion is tried before it is shown)

def try_candidates(flow: dict, scenario: str, value: float, seed: int, *, current: dict[str, str] | None = None) -> list[dict]:
    """Each candidate on top of the current version's code, or on top of 'current' (an uploaded file)."""
    current = current or sources_of(flow)
    base = base_sources()
    base_over = {p: s for p, s in current.items() if s != base[p]}
    jobs, tried = [], []
    for i, cand in enumerate(CANDIDATES):
        found = constant(current[cand["path"]], cand["name"])
        if found is None or found[1] == cand["to"]:
            continue
        edited = with_constant(current[cand["path"]], cand["name"], cand["to"])
        over = {**base_over, cand["path"]: edited}
        tried.append({**cand, "from": found[1], "line": found[0], "overrides": over, "source": edited})
    if not tried:
        return []
    results = []
    for cand in tried:  # one child process per candidate: each needs its own import of the stack
        out = run_jobs(cand["overrides"], [{"id": r, "scenario": scenario, "value": value, "seed": seed, "realism": r} for r in ("local", "sil")])
        if not all(o["ok"] for o in out):
            continue
        res = {o["id"]: kpi(o["result"]) for o in out}
        results.append({k: v for k, v in cand.items() if k not in ("overrides",)} | {"result": res, "passes": passed(res["local"]) and passed(res["sil"])})
    return results


def pick(results: list[dict]) -> dict | None:
    good = [r for r in results if r["passes"]]
    if good:
        return max(good, key=lambda r: (round(r["result"]["sil"]["min_gap_m"] or 0, 1), -CANDIDATES.index(next(c for c in CANDIDATES if c["name"] == r["name"] and c["to"] == r["to"]))))
    return max(results, key=lambda r: r["result"]["sil"]["min_gap_m"] or -99) if results else None


WHY = {
    "in_path": "끼어드는 차는 옆 차로 중심({lane:g} m)에서 들어와요. 이 코드는 차가 차로 중심 {old} m 안으로 들어온 뒤({req}초)에야 '내 경로 안의 차'로 보고 제동을 판단해요. "
               "그때부터 제동해도 이상적인 조건에서는 {local_gap} m가 남지만, 브레이크가 늦게 물리는 SIL에서는 여유가 모자라요. 기준을 {new} m로 넓히면 끼어드는 도중에 더 일찍 반응해요.",
    "confirm": "가려졌던 차가 처음 보인 뒤 {old}번 연속으로 잡혀야 반응해요. 로컬(40 Hz)에서는 금방이지만 SIL 라이다 10 Hz에서는 {old}번이 {wait:.1f}초예요. {new}번으로 줄이면 {new_wait:.1f}초 만에 반응해요.",
    "ttc": "충돌까지 남은 시간(TTC)이 {old}초보다 짧아지면 제동해요. 문턱을 {new}초로 올리면 더 일찍 제동해요.",
    "stop_distance": "정지거리 x {old} 안으로 들어오면 제동해요. 계수를 {new}로 올리면 더 일찍 제동해요.",
}


# ---------------------------------------------------------------- the analysis (stage 3)

def analyse(flow: dict, capsule: Capsule, *, experiments: dict | None = None, rerun: dict | None = None) -> dict:
    """First analysis from the SIL record and the experiments; later ones from the failed rerun of a new version."""
    m, version = capsule.manifest, flow["current"]
    scenario, value, seed = m.scenario.key, m.scenario.parameter_value, m.seed
    realism = {k: v.model_dump() for k, v in m.realism.items()}
    if rerun is None:
        local_ticks = [t.model_dump() for t in capsule.local_ticks]
        sil_ticks = [t.model_dump() for t in capsule.sil_ticks]
        local, sil = kpi(capsule.result.local.model_dump()), kpi(capsule.result.sil.model_dump())
        evidence_from = f"SIL 기록({sil['simulator']})과 로컬 실행({local['simulator']})"
    else:
        local_ticks, sil_ticks = rerun["ticks"]["local"], rerun["ticks"]["sil"]
        local, sil = rerun["kpi"]["local"], rerun["kpi"]["sil"]
        evidence_from = f"{version} 재실행({sil['simulator']}, SIL 조건)"
    div = divergence(local_ticks, sil_ticks)
    conditions = condition_diff(realism)
    clears = [d for d in decisive(experiments or {}) if d["clears"]]
    replay = ((experiments or {}).get("replay_software") or {}).get("evidence") or {}
    ideal = ((experiments or {}).get("sil_simulator_local") or {})
    ideal_ev = ideal.get("evidence") or {}
    on_l, on_s = onset(local_ticks, local["brake_request_s"]), onset(sil_ticks, sil["brake_request_s"])

    results = try_candidates(flow, scenario, value, seed)
    best = pick(results)
    current = sources_of(flow)

    lines: list[str] = []
    if div:
        what = "가속 요청" if div["signal"] == "request" else "앞차와의 간격"
        lines.append(f"{div['t']:.2f}초에 로컬과 SIL이 처음 갈라져요({what}: 로컬 {div['local']:g}, SIL {div['sil']:g}).")
    lines.append(f"제동 요청은 로컬 {fmt_s(local['brake_request_s'])}, SIL {fmt_s(sil['brake_request_s'])}이고, 실제로 감속이 시작된 건 로컬 {fmt_s(on_l)}, SIL {fmt_s(on_s)}예요.")
    if sil["collision"]:
        lines.append(f"SIL은 {fmt_s(sil['contact_s'])}에 상대속도 {sil['contact_speed_mps']} m/s로 부딪혀요. 로컬은 최소 간격 {local['min_gap_m']} m로 통과해요.")

    if local["verdict"] == "PASS" and sil["verdict"] == "FAIL":
        kind = "code_robustness"
        cause = ("이상적인 조건에서는 통과하고 현실적인 조건에서만 부딪혀요. 시뮬레이터가 틀린 게 아니라, 코드가 현실 조건(" +
                 ", ".join(f"{c['label']} {c['sil']}" for c in conditions) + ")을 버틸 여유 없이 짜여 있다는 뜻이에요. 코드를 고쳐야 해요.")
        if clears:
            cause += " 실험으로 보면 결정적인 조건은 " + ", ".join(d["label"] for d in clears) + "이에요."
    elif local["verdict"] == "FAIL":
        kind, cause = "code_logic", "이상적인 조건에서도 부딪혀요. 조건과 상관없이 판단 로직 자체를 고쳐야 해요."
    else:
        kind, cause = "unsafe_pass", "통과는 했지만 이유 없는 조기 제동이라 안전한 통과가 아니에요."

    # Each experiment as a sentence (proofs) and as a row the page can lay out (experiments).
    proofs, rows = [], []
    if ideal_ev.get("verdict") and ideal.get("status") != "waiting_for_approval":
        proofs.append(f"이상 조건 재실행({ideal_ev.get('simulator', '')}): {ideal_ev['verdict']}, 최소 간격 {ideal_ev.get('min_gap_m')} m")
        rows.append({"test": "SIL 조건 없이 테스트팀 시뮬레이터로 재실행", "result": f"{ideal_ev['verdict']} · 최소 간격 {ideal_ev.get('min_gap_m')} m",
                     "means": "시뮬레이터 차이" if ideal_ev["verdict"] == "FAIL" else "조건 탓", "key": ideal_ev["verdict"] == "FAIL"})
    for d in clears:
        proofs.append(f"{d['label']}만 빼고 다시 돌리면 {d['runs']}번 중 {d['collided']}번 충돌 → 이 조건이 결정적이에요")
        rows.append({"test": f"{d['label']}만 빼고 재실행", "result": f"{d['runs']}번 중 {d['collided']}번 충돌", "means": "결정적 조건", "key": True})
    if replay.get("brake_request_s") is not None:
        same = replay["brake_request_s"] == replay["recorded_brake_request_s"]
        proofs.append(f"같은 입력을 이 코드에 다시 넣으면 제동 요청 {replay['brake_request_s']}초" + (" — SIL과 똑같이 판단해요(코드가 다르게 돈 게 아님)" if same else f" — SIL 기록 {replay['recorded_brake_request_s']}초와 달라요"))
        rows.append({"test": "SIL 입력을 개발자 코드에 그대로 재생", "result": f"제동 요청 {replay['brake_request_s']}초",
                     "means": "SIL과 같은 판단" if same else f"SIL 기록 {replay['recorded_brake_request_s']}초와 다름", "key": not same})
    if rerun is not None and rerun.get("previous"):
        prev = rerun["previous"]
        if prev.get("brake_request_s") == sil["brake_request_s"]:
            proofs.append(f"{version}에서 바꾼 부분은 제동 시점을 바꾸지 못했어요(SIL 제동 요청 {fmt_s(sil['brake_request_s'])} 그대로). 제동은 다른 곳에서 막혀 있어요.")
            rows.append({"test": f"{version} 변경 후 재실행", "result": f"SIL 제동 요청 {fmt_s(sil['brake_request_s'])} 그대로", "means": "다른 곳이 원인", "key": True})

    suspect, suggestion = None, None
    if best is not None:
        src = current[best["path"]]
        use = usages(src, best["name"])
        suspect = {"path": best["path"], "symbol": best["name"], "lines": sorted({best["line"], *use}), "definition_line": best["line"]}
        why = WHY[best["topic"]].format(lane=3.5, old=best["from"], new=best["to"], req=fmt_n(sil["brake_request_s"]), local_gap=local["min_gap_m"],
                                         wait=(float(best["from"]) - 1) * 0.1 if best["topic"] == "confirm" else 0.0,
                                         new_wait=(float(best["to"]) - 1) * 0.1 if best["topic"] == "confirm" else 0.0)
        res = best["result"]
        verified = f"이 변경을 같은 장면·seed에 미리 돌려봤어요({res['sil']['simulator']}, SIL 조건): SIL {res['sil']['verdict']}, 최소 간격 {res['sil']['min_gap_m']} m / 로컬 {res['local']['verdict']}, 최소 간격 {res['local']['min_gap_m']} m."
        if best["passes"] and (res["sil"]["min_gap_m"] or 0) < 1.0:
            verified += " 통과하지만 여유가 1 m가 안 돼서 CARLA로도 꼭 확인하세요."
        if not best["passes"]:
            verified += " 아직 통과하지 못해요. 이 방향으로 더 크게 바꾸거나 다른 곳을 같이 고쳐야 해요."
        suggestion = {"path": best["path"], "name": best["name"], "from": best["from"], "to": best["to"], "why": why, "verified": verified,
                      "passes": best["passes"], "result": res, "patch": unified(best["path"], src, best["source"])}
    others = [{"path": r["path"], "name": r["name"], "to": r["to"], "passes": r["passes"], "sil": r["result"]["sil"]} for r in results if r is not best]

    headline = (f"{suggestion['path'].split('/')[-1]}의 {suggestion['name']}({suspect['definition_line']}번째 줄)를 {suggestion['from']} → {suggestion['to']}로 바꾸면 SIL에서 통과해요"
                if suggestion and suggestion["passes"] else
                f"{suggestion['path'].split('/')[-1]}의 {suggestion['name']} 근처를 고쳐야 해요" if suggestion else "판단·제동 로직을 고쳐야 해요")
    return {
        "version": version, "at": now(), "author": "규칙 기반 분석 (mock LLM)", "evidence_from": evidence_from,
        "headline": headline, "timeline": lines, "divergence": div, "conditions": conditions, "cause": {"kind": kind, "text": cause},
        "proofs": proofs, "suspect": suspect, "suggestion": suggestion, "alternatives": others,
        "kpi": {"local": local, "sil": sil},
        "experiments": rows, "decisive": [d["label"] for d in clears], "onset": {"local": on_l, "sil": on_s},
    }


def fmt_s(value) -> str:
    return "-" if value is None else f"{value:.2f}초"


def fmt_n(value) -> str:
    return "-" if value is None else f"{value:.2f}"


def narrate(provider, analysis: dict) -> str | None:
    """A real model (Bedrock/OpenAI) rewrites the explanation from the same facts. The mock keeps the rules text."""
    if provider is None or type(provider).__name__ == "MockProvider":
        return None
    facts = {k: analysis[k] for k in ("headline", "timeline", "conditions", "cause", "proofs", "suspect")}
    facts["suggestion"] = {k: (analysis.get("suggestion") or {}).get(k) for k in ("path", "name", "from", "to", "why", "verified")}
    messages = [
        {"role": "system", "content": "You explain an autonomous-driving SIL failure to a developer in Korean, at most 6 sentences. Use only the facts and numbers given. Name the file, the line and the change."},
        {"role": "user", "content": json.dumps(facts, ensure_ascii=False)},
    ]
    try:
        return (provider.complete(messages, [], timeout_s=30).content or "").strip() or None
    except Exception:
        return None


# ---------------------------------------------------------------- reruns (stage 5)

def rerun_version(flow: dict, capsule: Capsule, version: str) -> dict:
    m = capsule.manifest
    jobs = [{"id": r, "scenario": m.scenario.key, "value": m.scenario.parameter_value, "seed": m.seed, "realism": r} for r in ("local", "sil")]
    out = run_jobs(overrides_of(flow, version), jobs)
    broken = [o for o in out if not o["ok"]]
    if broken:
        raise ValueError(f"{version} 코드를 실행하지 못했어요: {broken[0]['error']}")
    results = {o["id"]: o["result"] for o in out}
    return {"version": version, "kpi": {k: kpi(v) for k, v in results.items()}, "ticks": {k: v["ticks"] for k, v in results.items()},
            "simulator": results["sil"]["simulator"], "realism": {k: v["realism"] for k, v in results.items()}}


def check_carla_upload(flow: dict, capsule: Capsule, run: dict) -> dict:
    """The test PC's CARLA rerun of the current version (handoff.rerun_local). Korean errors say what to fix."""
    from fidelity.realism import SIL

    version = flow["current"]
    expected = f"{capsule.manifest.scenario.key}_sil_carla_{version}.json"
    if not isinstance(run, dict) or "ticks" not in run or "verdict" not in run:
        raise ValueError(f"실행 기록 파일이 아니에요. 테스트 PC에서 아래 명령으로 만든 {expected}를 올려 주세요.")
    tag = run.get("handoff_rerun") or {}
    problems = []
    if run.get("scenario") != capsule.manifest.scenario.key:
        problems.append(f"다른 시나리오예요({run.get('scenario')}). {capsule.manifest.scenario.key}로 돌린 파일이 필요해요")
    if not str(run.get("simulator", "")).lower().startswith("carla"):
        problems.append(f"CARLA로 돌린 파일이 아니에요({run.get('simulator')}). 명령에 --backend carla가 있는지 확인하세요")
    from handoff.xsim.scenarios import is_xsim

    if run.get("realism") != asdict(SIL) and not is_xsim(run.get("scenario")):  # a scenario that brought its own package has its own conditions
        problems.append("SIL 조건으로 돌린 파일이 아니에요. 명령의 --level sil을 바꾸지 마세요")
    if tag.get("capsule_key") != capsule.manifest.capsule_key:
        problems.append("이 케이스용으로 만든 파일이 아니에요. 이 화면에서 받은 코드 묶음으로 다시 돌려 주세요")
    if tag.get("version") != version:
        problems.append(f"{tag.get('version') or '버전 정보 없음'}으로 돌린 파일이에요. 지금 확인할 버전은 {version}이에요")
    elif tag.get("code_sha") != code_sha(flow, version):
        problems.append(f"{version} 코드 묶음과 내용이 달라요. 이 화면에서 묶음을 다시 받아 돌려 주세요")
    if int(run.get("seed", -1)) != capsule.manifest.seed:
        problems.append(f"seed가 {run.get('seed')}예요. seed {capsule.manifest.seed}로 돌려야 해요")
    if problems:
        raise ValueError(" / ".join(problems))
    return {"version": version, "kpi": {"sil": kpi(run)}, "ticks": {"sil": run["ticks"]}, "simulator": run["simulator"], "realism": {"sil": run["realism"]}}


def overrides_with(current: dict[str, str], changes: dict[str, str]) -> dict[str, str]:
    base = base_sources()
    return {p: src for p, src in {**current, **changes}.items() if src != base[p]}


def note_carla(analysis: dict, found: dict | None) -> None:
    """A real CARLA run of the suggested code outranks the Python world's pre-run."""
    s = analysis.get("suggestion")
    if not s or not found:
        return
    s["carla"] = {k: found.get(k) for k in ("verdict", "contact_s", "contact_speed_mps", "min_gap_m", "simulator_label", "id", "seeded")}
    file = s["path"].split("/")[-1]
    if found.get("verdict") == "FAIL":
        s["verified"] += (f" 그런데 같은 코드를 실제 {found['simulator_label']}에서 돌린 녹화는 {found['contact_s']}초에 충돌(FAIL)이에요. "
                          "Python 월드의 PASS는 여유가 작아서 실제 차량 동역학에서는 버티지 못했어요. 이 변경만으로 고쳐졌다고 보면 안 돼요.")
        analysis["headline"] = f"{file}의 {s['name']}를 {s['from']} → {s['to']}로 바꾸면 Python 월드에서는 통과하지만, 실제 CARLA에서는 아직 충돌해요 — 이것만으로는 부족해요"
        analysis.setdefault("proofs", []).append(f"CARLA 러너 녹화: {s['name']}={s['to']} 코드도 {found['contact_s']}초에 충돌 (상대속도 {found.get('contact_speed_mps')} m/s)")
    else:
        s["verified"] += f" 같은 코드의 실제 {found['simulator_label']} 녹화도 PASS(최소 간격 {found.get('min_gap_m')} m)예요."


def code_sha(flow: dict, version: str) -> str:
    return digest(json.dumps(overrides_of(flow, version), sort_keys=True))


def bundle(flow: dict, capsule: Capsule, version: str) -> dict:
    m = capsule.manifest
    return {"capsule_key": m.capsule_key, "version": version, "code_sha": code_sha(flow, version), "scenario": m.scenario.key,
            "parameter_value": m.scenario.parameter_value, "seed": m.seed, "overrides": overrides_of(flow, version)}


def carla_command(capsule: Capsule, version: str) -> str:
    key = capsule.manifest.scenario.key
    return (f"python -m handoff.rerun_local {key}_{version}_code.json --backend carla --level sil -o {key}_sil_carla_{version}.json")


# ---------------------------------------------------------------- stage and turn

STAGES = ("코드 인계", "클라우드 SIL 실행", "AI 분석", "개발팀 수정", "재실행", "결론")


def stage_of(status: str, flow: dict | None) -> dict:
    if status in ("queued", "running") or flow is None:
        return {"index": 2, "state": "analysing" if status != "failed" else "failed", "turn": None, "label": "AI 분석 중", "tone": "accent"}
    if status == "failed":
        return {"index": 2, "state": "failed", "turn": None, "label": "분석 실패", "tone": "danger"}
    state = flow["state"]
    if state == "dev_fix":
        return {"index": 3, "state": state, "turn": "dev", "label": f"개발팀 수정 중 ({flow['current']})", "tone": "accent"}
    if state == "rerun":
        return {"index": 4, "state": state, "turn": "test", "label": f"테스트팀 재실행 대기 ({flow['current']})", "tone": "warning"}
    if state == "passed":
        return {"index": 5, "state": state, "turn": None, "label": f"통과 ({flow['current']})", "tone": "success"}
    return {"index": 5, "state": state, "turn": None, "label": "결론 남", "tone": "neutral"}
