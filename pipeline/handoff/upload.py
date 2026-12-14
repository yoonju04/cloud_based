"""The development team uploads its own code (.py or a Jupyter .ipynb) in stage 4.

1. Read it: a .py file as is, a notebook as its code cells (IPython magics and shell lines are
   commented out). Wrong types, notebooks without code and syntax errors get Korean errors.
2. Map it onto the package: every top-level function, class and constant is matched by name with
   stack.py, planning.py and control.py (the file name counts too). A file that covers most of a
   package file replaces it; otherwise only the matching definitions are replaced (a notebook
   cell with one edited function or constant), and new helpers are inserted before them.
3. Diff against the current version, run it in the sandbox (same scene and seed, local and SIL),
   run the current version the same way for comparison, and search the same candidate changes
   the stage-3 analysis uses, starting from the UPLOADED code.
4. Explain, in Korean and deterministically (mock path), where the uploaded code brakes late:
   the function and lines that gate braking, the times read from its own run, what to change
   and why, with the patch against the upload and that patch's pre-run result.
"""

from __future__ import annotations

import ast
import json
import re

from handoff import codeflow
from handoff.codeflow import CONTROL, PLANNING, STACK, SUT_FILES

MAX_BYTES = 400_000
WHOLE_FILE_SHARE = 0.6
GATE = {STACK: ("CONFIRM_HITS", "IN_PATH_M"), PLANNING: ("TTC_THRESHOLD_S", "STOP_DISTANCE_FACTOR", "AEB_DECEL_MPS2"), CONTROL: ()}
LIDAR_HZ = 10.0


class UploadError(ValueError):
    pass


# ---------------------------------------------------------------- reading

def read_upload(filename: str, content: str) -> tuple[str, str, list[dict]]:
    name = re.split(r"[\\/]", (filename or "").strip())[-1]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in ("py", "ipynb"):
        shown = "." + ext if ext else "확장자 없음"
        raise UploadError(f"지원하지 않는 파일 형식이에요({shown}). 파이썬 파일(.py)이나 주피터 노트북(.ipynb)만 올릴 수 있어요.")
    if not content or not content.strip():
        raise UploadError(f"{name} 파일이 비어 있어요.")
    if len(content.encode("utf-8", "ignore")) > MAX_BYTES:
        raise UploadError("파일이 너무 커요(400 KB까지). 고친 모듈이나 셀만 올려 주세요.")
    if ext == "py":
        return name, "py", [{"label": name, "cell": None, "source": content.replace("\r\n", "\n")}]
    try:
        notebook = json.loads(content)
    except json.JSONDecodeError:
        raise UploadError("노트북 파일을 읽을 수 없어요. .ipynb 안이 JSON 형식이 아니에요. 주피터에서 다시 저장해서 올려 주세요.") from None
    cells = notebook.get("cells") if isinstance(notebook, dict) else None
    if not isinstance(cells, list):
        raise UploadError("주피터 노트북 형식이 아니에요(cells 항목이 없어요). 노트북(.ipynb) 파일을 그대로 올려 주세요.")
    chunks, number = [], 0
    for cell in cells:
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        number += 1
        raw = cell.get("source", "")
        text = "".join(raw) if isinstance(raw, list) else str(raw)
        lines = ["# " + line if line.lstrip().startswith(("%", "!")) else line for line in text.replace("\r\n", "\n").split("\n")]
        text = "\n".join(lines)
        if text.strip():
            chunks.append({"label": f"코드 셀 {number}", "cell": number, "source": text})
    if not chunks:
        raise UploadError("노트북에 코드 셀이 없어요(마크다운만 있어요). 고친 코드가 든 코드 셀이 있는 노트북을 올려 주세요.")
    return name, "ipynb", chunks


def symbols(source: str) -> dict[str, tuple[int, int]]:
    """Top-level functions, classes and constants -> (first line, last line), decorators included."""
    out: dict[str, tuple[int, int]] = {}
    for node in ast.parse(source).body:
        start = min([node.lineno, *[d.lineno for d in getattr(node, "decorator_list", [])]])
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out[node.name] = (start, node.end_lineno or start)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = (start, node.end_lineno or start)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            out[node.target.id] = (start, node.end_lineno or start)
    return out


def _segment(source: str, span: tuple[int, int]) -> str:
    lines = source.split("\n")
    return "\n".join(lines[span[0] - 1:span[1]])


def _parse(chunk: dict) -> dict[str, tuple[int, int]]:
    try:
        return symbols(chunk["source"])
    except SyntaxError as exc:
        where = f"{chunk['label']}의 {exc.lineno}번째 줄" if chunk["cell"] else f"{chunk['label']} {exc.lineno}번째 줄"
        line = (exc.text or "").strip()
        raise UploadError(f"{where} 문법 오류: {exc.msg}" + (f" — {line}" if line else "") + ". 고쳐서 다시 올려 주세요.") from None


# ---------------------------------------------------------------- mapping onto the package

def map_upload(name: str, kind: str, chunks: list[dict], current: dict[str, str]) -> tuple[dict[str, str], list[dict]]:
    targets = {p: symbols(current[p]) for p in SUT_FILES}
    stem = name.rsplit(".", 1)[0].lower()
    merged = dict(current)
    mapping: list[dict] = []
    for chunk in chunks:
        mine = _parse(chunk)
        scored = []
        for path, theirs in targets.items():
            shared = sorted(set(mine) & set(theirs))
            bonus = 3 if kind == "py" and path.split("/")[-1].rsplit(".", 1)[0] == stem else 0
            if shared:
                scored.append((len(shared) + bonus, path, shared))
        if not scored:
            continue
        _, path, shared = max(scored)
        theirs = symbols(merged[path])
        whole = kind == "py" and len(shared) >= WHOLE_FILE_SHARE * len(theirs)
        added = sorted(set(mine) - set(theirs))
        if whole:
            merged[path] = chunk["source"].rstrip("\n") + "\n"
        else:
            merged[path] = _merge(merged[path], chunk["source"], mine, shared, added)
        how = ("파일 이름과 내용" if kind == "py" and path.split("/")[-1].rsplit(".", 1)[0] == stem else "내용(같은 이름의 정의)")
        mapping.append({"from": chunk["label"], "cell": chunk["cell"], "path": path, "mode": "whole" if whole else "merged", "how": how,
                        "symbols": shared, "added": [] if whole else added})
    if not mapping:
        names = ", ".join(p.split("/")[-1] for p in SUT_FILES)
        raise UploadError(f"올린 코드에서 패키지 파일({names})과 이름이 같은 함수·클래스·상수를 찾지 못했어요. "
                          "예: stack.py의 Stack·Tracker·CONFIRM_HITS·IN_PATH_M, planning.py의 plan·TTC_THRESHOLD_S. 고친 정의가 든 파일이나 셀을 올려 주세요.")
    for path in {m["path"] for m in mapping}:
        try:
            compile(merged[path], path, "exec")
        except SyntaxError as exc:
            raise UploadError(f"{path.split('/')[-1]}에 합친 코드의 {exc.lineno}번째 줄 문법 오류: {exc.msg}. 들여쓰기나 빠진 줄을 확인해 주세요.") from None
    return merged, mapping


def _merge(target: str, source: str, mine: dict, shared: list[str], added: list[str]) -> str:
    spans = symbols(target)
    replace = sorted({spans[n] for n in shared}, reverse=True)
    lines = target.split("\n")
    by_span = {}
    for n in shared:
        by_span.setdefault(spans[n], []).append(n)
    for span in replace:
        names = by_span[span]
        text = _segment(source, mine[names[0]])
        lines[span[0] - 1:span[1]] = text.split("\n")
    if added:
        first = min(spans[n][0] for n in shared)
        extra = "\n\n".join(_segment(source, mine[n]) for n in sorted(added, key=lambda n: mine[n][0]))
        lines[first - 1:first - 1] = (extra + "\n\n").split("\n")[:-1] + [""]
    return "\n".join(lines)


# ---------------------------------------------------------------- reading the uploaded code

def changed_symbols(before: str, after: str) -> list[str]:
    a, b = symbols(before), symbols(after)
    out = []
    for name in b:
        if name not in a:
            out.append(name + " (새로 추가)")
        elif _segment(before, a[name]).strip() != _segment(after, b[name]).strip():
            out.append(name)
    out += [n + " (삭제)" for n in a if n not in b]
    return out


def constants_changed(before: str, after: str) -> list[dict]:
    rows = []
    for name in symbols(after):
        x, y = codeflow.constant(before, name), codeflow.constant(after, name)
        if x and y and x[1] != y[1] and re.fullmatch(r"[-+0-9.eE]+", y[1]):
            rows.append({"name": name, "from": x[1], "to": y[1], "line": y[0]})
    return rows


def gate(source: str, path: str) -> dict | None:
    """The function and line that decide whether a track may make the planner brake."""
    names = GATE.get(path, ())
    tree = ast.parse(source)
    lines = source.split("\n")
    best = None
    for owner in ast.walk(tree):
        if not isinstance(owner, ast.ClassDef | ast.FunctionDef):
            continue
        for fn in ([owner] if isinstance(owner, ast.FunctionDef) else [n for n in owner.body if isinstance(n, ast.FunctionDef)]):
            for node in ast.walk(fn):
                if isinstance(node, ast.Name) and node.id in names:
                    used = sorted({n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and n.id in names})
                    label = f"{owner.name}.{fn.name}" if owner is not fn else fn.name
                    if best is None or len(used) > len(best["uses"]):
                        best = {"function": label, "line": node.lineno, "code": lines[node.lineno - 1].strip(), "uses": used,
                                "lines": [fn.lineno, fn.end_lineno or fn.lineno]}
                    break
    return best


def _num(source: str, name: str) -> float | None:
    found = codeflow.constant(source, name)
    try:
        return float(found[1]) if found else None
    except ValueError:
        return None


def timing(ticks: list[dict], kpi: dict, stack_src: str) -> list[str]:
    """Times read from the uploaded code's own SIL run."""
    out = []
    hits, in_path = _num(stack_src, "CONFIRM_HITS"), _num(stack_src, "IN_PATH_M")
    seen: dict[str, float] = {}
    entered: dict[str, float] = {}
    for tick in ticks:
        for name, car in tick["cars"].items():
            if name in tick.get("visible", []):
                seen.setdefault(name, tick["t"])
                if in_path is not None and abs(car["lateral"]) < in_path and car["gap"] > -1:
                    entered.setdefault(name, tick["t"])
    hit_car = None
    if ticks:
        last = ticks[-1]["cars"]
        hit_car = min(last, key=lambda n: abs(last[n]["gap"]) + 10 * (abs(last[n]["lateral"]) > 1.8)) if last else None
    if hit_car:
        label = {"Other": "끼어드는 차", "Stopped": "가려져 있던 정지 차", "Lead": "앞차"}.get(hit_car, hit_car)
        if hit_car in seen:
            line = f"{label}가 센서에 처음 잡힌 시각 {seen[hit_car]:.2f}초"
            if hits:
                line += f", CONFIRM_HITS={hits:g}번 확인에 라이다 {LIDAR_HZ:g} Hz면 최소 {seen[hit_car] + (hits - 1) / LIDAR_HZ:.2f}초"
            if hit_car in entered and in_path is not None:
                line += f", 차로 중심 {in_path:g} m(IN_PATH_M) 안으로 들어온 시각 {entered[hit_car]:.2f}초"
            out.append(line + ".")
    if kpi.get("brake_request_s") is not None:
        out.append(f"이 코드의 제동 요청은 {kpi['brake_request_s']:.2f}초" + (f", {kpi['contact_s']:.2f}초에 충돌(상대속도 {kpi['contact_speed_mps']} m/s)." if kpi.get("collision") else f", 최소 간격 {kpi['min_gap_m']} m로 멈춰요."))
    return out


# ---------------------------------------------------------------- the whole upload

def analyse_upload(flow: dict, capsule, filename: str, content: str, *, find_video=None) -> dict:
    name, kind, chunks = read_upload(filename, content)
    version = flow["current"]
    current = codeflow.sources_of(flow)
    merged, mapping = map_upload(name, kind, chunks, current)
    changed = {p: s for p, s in merged.items() if s != current[p]}
    if not changed:
        raise UploadError(f"올린 코드가 지금 버전({version})의 코드와 같아요. 바뀐 곳이 없어요.")
    base = codeflow.base_sources()
    m = capsule.manifest
    scenario, value, seed = m.scenario.key, m.scenario.parameter_value, m.seed
    jobs = [{"id": r, "scenario": scenario, "value": value, "seed": seed, "realism": r} for r in ("local", "sil")]
    up_over = {p: s for p, s in merged.items() if s != base[p]}
    out = codeflow.run_jobs(up_over, jobs)
    broken = [o for o in out if not o["ok"]]
    if broken:
        raise UploadError(f"올린 코드로 시뮬레이션을 돌리다 오류가 났어요: {broken[0]['error']}. 이름이 바뀐 함수나 빠진 import가 없는지 확인해 주세요.")
    mine = {o["id"]: o["result"] for o in out}
    theirs = {o["id"]: o["result"] for o in codeflow.run_jobs(codeflow.overrides_of(flow), jobs) if o["ok"]}
    k_up = {k: codeflow.kpi(v) for k, v in mine.items()}
    k_now = {k: codeflow.kpi(v) for k, v in theirs.items()}
    ok = codeflow.passed(k_up["local"]) and codeflow.passed(k_up["sil"])

    files = []
    for path, after in changed.items():
        files.append({"path": path, "lines": codeflow.changed_lines(current[path], after), "symbols": changed_symbols(current[path], after),
                      "constants": constants_changed(current[path], after), "diff": codeflow.unified(path, current[path], after)})

    focus = STACK if STACK in changed or PLANNING not in changed else PLANNING
    where = gate(merged[focus], focus) or gate(merged[STACK], STACK)
    results = codeflow.try_candidates(flow, scenario, value, seed, current=merged)
    best = None if ok else codeflow.pick(results)
    sil_up, sil_now = k_up["sil"], k_now.get("sil", {})

    lines: list[str] = []
    for item in mapping:
        lines.append(f"{item['from']} → {item['path'].split('/')[-1]} ({item['how']} 일치: {', '.join(item['symbols'][:6])}{' 외' if len(item['symbols']) > 6 else ''}"
                     + (", 파일 전체를 바꿈" if item["mode"] == "whole" else ", 같은 정의만 바꿈") + (f", 새 정의 {', '.join(item['added'])}" if item["added"] else "") + ")")
    for f in files:
        what = [f"{c['name']} {c['from']} → {c['to']}" for c in f["constants"]]
        rest = [s for s in f["symbols"] if s not in {c["name"] for c in f["constants"]}]
        lines.append(f"{version} 대비 바뀐 곳 — {f['path'].split('/')[-1]}: " + ", ".join(what + rest) + f" ({len(f['lines'])}줄)")
    effect = (f"{version} {_short(sil_now)} → 올린 코드 {_short(sil_up)}")
    same_brake = sil_now.get("brake_request_s") == sil_up.get("brake_request_s")

    explain: list[str] = []
    if where:
        uses = ", ".join(f"{u}={codeflow.constant(merged[focus], u)[1]}" for u in where["uses"] if codeflow.constant(merged[focus], u))
        explain.append(f"제동 여부를 정하는 곳은 {focus.split('/')[-1]}의 {where['function']}({where['line']}번째 줄)이에요: \"{where['code']}\". "
                       f"트랙이 이 조건({uses})을 통과해야 planner가 제동을 판단해요.")
    explain += timing(mine["sil"]["ticks"], sil_up, merged[STACK])
    if same_brake and not ok:
        explain.append(f"올린 코드의 변경은 SIL 제동 시점을 바꾸지 못했어요(제동 요청 {codeflow.fmt_s(sil_up.get('brake_request_s'))} 그대로). 늦은 제동은 위 조건에서 막혀 있어요.")
    elif not same_brake:
        explain.append(f"올린 코드는 SIL 제동 요청을 {codeflow.fmt_s(sil_now.get('brake_request_s'))} → {codeflow.fmt_s(sil_up.get('brake_request_s'))}로 바꿨어요.")

    suggestion = None
    if best is not None:
        src = merged[best["path"]]
        why = codeflow.WHY[best["topic"]].format(lane=3.5, old=best["from"], new=best["to"], req=codeflow.fmt_n(sil_up["brake_request_s"]), local_gap=k_up["local"]["min_gap_m"],
                                                  wait=(float(best["from"]) - 1) / LIDAR_HZ if best["topic"] == "confirm" else 0.0,
                                                  new_wait=(float(best["to"]) - 1) / LIDAR_HZ if best["topic"] == "confirm" else 0.0)
        res = best["result"]
        verified = (f"올린 코드에 이 변경만 더해서 같은 장면·seed로 미리 돌려봤어요({res['sil']['simulator']}): SIL {res['sil']['verdict']}, 최소 간격 {res['sil']['min_gap_m']} m / "
                    f"로컬 {res['local']['verdict']}, 최소 간격 {res['local']['min_gap_m']} m.")
        if best["passes"] and (res["sil"]["min_gap_m"] or 0) < 1.0:
            verified += " 통과하지만 여유가 1 m가 안 돼서 CARLA로도 꼭 확인하세요."
        if not best["passes"]:
            verified += " 이것만으로는 아직 통과하지 못해요."
        suggestion = {"path": best["path"], "name": best["name"], "from": best["from"], "to": best["to"], "line": best["line"], "why": why, "verified": verified,
                      "passes": best["passes"], "result": res, "patch": codeflow.unified(best["path"], src, best["source"]),
                      "files": {**changed, best["path"]: best["source"]}}

    if ok:
        headline = f"올린 코드는 SIL 조건에서도 통과해요 (최소 간격 {sil_up['min_gap_m']} m)"
        if (sil_up["min_gap_m"] or 0) < 1.0:
            headline += " — 여유가 1 m 미만이라 CARLA 확인 권장"
    elif suggestion:
        headline = (f"올린 코드는 SIL에서 {codeflow.fmt_s(sil_up['contact_s'])}에 충돌해요 — {suggestion['path'].split('/')[-1]} {suggestion['name']} {suggestion['from']} → {suggestion['to']}"
                    + ("로 바꾸면 통과해요" if suggestion["passes"] else " 방향으로 더 고쳐야 해요"))
    else:
        headline = f"올린 코드는 SIL에서 {codeflow.fmt_s(sil_up['contact_s'])}에 충돌해요 — {where['function'] if where else '제동 판단'} 근처를 고쳐야 해요"

    sha = codeflow.digest(json.dumps(up_over, sort_keys=True))
    find = find_video or (lambda level, kind, code: None)
    if suggestion:
        sug_over = codeflow.overrides_with(merged, {suggestion["path"]: suggestion["files"][suggestion["path"]]})
        holder = {"suggestion": suggestion, "headline": headline, "proofs": []}
        codeflow.note_carla(holder, find("sil", "carla", codeflow.digest(json.dumps(sug_over, sort_keys=True))))
        headline = holder["headline"].replace("바꾸면 Python 월드에서는", "더하면 Python 월드에서는") if holder["headline"] != headline else headline
    mine_carla = find("sil", "carla", sha)
    if mine_carla:
        explain.append(f"이 코드와 똑같은 코드를 실제 {mine_carla['simulator_label']}에서 돌린 녹화가 있어요: {mine_carla['verdict']}"
                       + (f", {mine_carla['contact_s']}초 충돌." if mine_carla["verdict"] == "FAIL" else f", 최소 간격 {mine_carla['min_gap_m']} m."))
        if ok and mine_carla["verdict"] == "FAIL":
            headline = f"올린 코드는 Python 월드에서는 통과하지만 실제 CARLA 녹화에서는 {mine_carla['contact_s']}초에 충돌해요 — 아직 부족해요"
    return {
        "id": "up-" + codeflow.digest(name + content)[:8], "filename": name, "kind": kind, "at": codeflow.now(), "version": version,
        "cells": [c["cell"] for c in chunks if c["cell"]], "mapping": mapping, "changed": files, "files": changed, "code_sha": sha,
        "kpi": {"upload": k_up, "current": k_now}, "passes": ok, "effect": effect,
        "analysis": {"author": "규칙 기반 분석 (mock LLM)", "headline": headline, "summary": lines, "explain": explain, "gate": where,
                     "suggestion": suggestion, "alternatives": [{"name": r["name"], "to": r["to"], "passes": r["passes"], "sil": r["result"]["sil"]} for r in results if r is not best][:4]},
        "videos": {"sil": mine_carla, "local": find("local", "esmini", sha)},
    }


def _short(k: dict) -> str:
    if not k:
        return "-"
    return f"FAIL {codeflow.fmt_s(k.get('contact_s'))} 충돌" if k.get("collision") else f"PASS 최소 간격 {k.get('min_gap_m')} m"
