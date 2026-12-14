"""로컬 실행 패키지: one case at one code version as a zip that runs on the developer's PC in esmini.

The zip holds exactly what the server runs: the scenario as OpenSCENARIO (+ the OpenDRIVE road),
the fidelity runner with the autonomy/stack code of that version (edits written into the files,
not an import hook), the shared evaluation (handoff.kpi_eval as sil_eval.py), run scripts for
Windows and Linux/mac that fetch esmini v3.12.1 from its official GitHub release when it is
missing, and a Korean README. sil-failure-platform is only read here; nothing in it is changed.

Variants of a version: the code as it is ("as_is"), with the AI suggestion applied ("suggestion"),
or with an uploaded .py/.ipynb merged in ("upload:<id>").
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

from handoff import codeflow, sandbox

TEMPLATE = Path(__file__).resolve().parent / "localpkg_template"
KPI_EVAL = Path(__file__).resolve().parent / "kpi_eval.py"
ESMINI_VERSION = "v3.12.1"
# The runner and the stack it imports. Records, CARLA capture and the agent stay out (not needed to run).
PACKAGES = {
    "fidelity": ("__init__.py", "realism.py", "scenarios.py", "stack.py", "world.py", "run.py", "openscenario.py"),
    "autonomy": None,  # every .py
    "adapters": None,
}
LEVEL_KO = {"local": "로컬 조건(이상적)", "sil": "SIL 조건(현실적)"}


class PackageError(ValueError):
    pass


def resolve(flow: dict, version: str | None, variant: str | None) -> dict:
    """What code goes in: {"version", "variant", "label", "tag", "overrides", "sources", "note", "code_sha"}."""
    version = version or flow["current"]
    if version not in {v["version"] for v in flow["versions"]}:
        raise PackageError(f"{version} 버전이 없어요")
    current = codeflow.sources_of(flow, version)
    variant = variant or "as_is"
    note = ""
    if variant == "as_is":
        files, label, tag = current, f"{version} 코드 그대로", version
    elif variant == "suggestion":
        analysis = next((a for a in reversed(flow["analyses"]) if a.get("version") == version and a.get("suggestion")), None)
        if analysis is None:
            raise PackageError(f"{version}에 대한 AI 제안이 없어요")
        s = analysis["suggestion"]
        files = {**current, s["path"]: codeflow.with_constant(current[s["path"]], s["name"], s["to"])}
        label, tag = f"{version} + AI 제안 ({s['name']} {s['from']} → {s['to']})", f"{version}_ai_{s['name']}_{s['to']}".replace(".", "p")
        note = s.get("verified") or ""
    elif variant.startswith("upload:"):
        up = next((u for u in flow.get("uploads") or [] if u["id"] == variant.split(":", 1)[1]), None)
        if up is None:
            raise PackageError("올린 파일을 찾지 못했어요")
        on = up.get("version") or version
        files = {**codeflow.sources_of(flow, on), **(up.get("files") or {})}
        label, tag, version = f"{on} + 올린 파일 {up['filename']}", f"{on}_{up['id']}", on
        note = (up.get("analysis") or {}).get("headline") or ""
    else:
        raise PackageError(f"모르는 종류예요: {variant}")
    base = codeflow.base_sources()
    overrides = {p: s for p, s in files.items() if s != base[p]}
    return {"version": version, "variant": variant, "label": label, "tag": re.sub(r"[^A-Za-z0-9_.-]", "_", tag), "overrides": overrides,
            "sources": files, "note": note, "code_sha": codeflow.digest(json.dumps(overrides, sort_keys=True))}


def _platform_files() -> dict[str, bytes]:
    out = {}
    for package, names in PACKAGES.items():
        folder = sandbox.PLATFORM / package
        paths = [folder / n for n in names] if names else sorted(folder.glob("*.py"))
        for path in paths:
            out[f"sil/{package}/{path.name}"] = path.read_bytes()
    return out


def scenario_files(scenario_key: str, value) -> dict[str, bytes]:
    """The .xosc for this parameter value (fidelity.openscenario.render, as EsminiWorld writes it) + its road."""
    import sys

    if str(sandbox.PLATFORM) not in sys.path:
        sys.path.insert(0, str(sandbox.PLATFORM))
    from fidelity.openscenario import FOLDER, ROAD, render
    from fidelity.scenarios import build

    text = render(build(scenario_key, value))
    roads = sorted(set(re.findall(r'filepath="([^"]+\.xodr)"', text))) or [ROAD]
    files = {f"scenarios/{scenario_key}.xosc": text.encode()}
    for road in roads:
        files[f"scenarios/{Path(road).name}"] = (FOLDER / Path(road).name).read_bytes()
    return files


def build_zip(flow: dict, capsule, *, version: str | None = None, variant: str | None = None, find_video=None) -> tuple[str, bytes, dict]:
    """(file name, zip bytes, case.json) for one case and code version."""
    m = capsule.manifest
    picked = resolve(flow, version, variant)
    folder = f"{m.scenario.key}_{picked['tag']}_esmini"
    base = codeflow.base_sources()
    patch = "".join(codeflow.unified(p, base[p], s) for p, s in picked["sources"].items() if s != base[p])
    case = {
        "capsule_key": m.capsule_key, "scenario": m.scenario.key, "title": m.scenario.title or m.scenario.key,
        "parameter": m.scenario.parameter, "parameter_value": m.scenario.parameter_value, "seed": m.seed,
        "version": picked["version"], "variant": picked["variant"], "label": picked["label"], "version_tag": picked["tag"],
        "code_sha": picked["code_sha"], "changed_files": sorted(picked["overrides"]), "esmini": ESMINI_VERSION,
        "realism": {k: v.model_dump() for k, v in m.realism.items()}, "expected": expected_from(find_video, picked["code_sha"]), "note": picked["note"],
    }
    files: dict[str, bytes] = {}
    files.update(_platform_files())
    for path, source in picked["sources"].items():  # this version's code, edits written into the files
        files["sil/" + Path(path).relative_to("sil-failure-platform").as_posix()] = source.encode()
    files.update(scenario_files(m.scenario.key, m.scenario.parameter_value))
    files["sil_eval.py"] = KPI_EVAL.read_bytes()
    for name in ("run_case.py", "run.sh", "run_windows.ps1", "requirements.txt"):
        files[name] = (TEMPLATE / name).read_bytes()
    # Windows PowerShell 5.1 reads a file without a BOM as the ANSI code page; CRLF for Notepad.
    files["run_windows.ps1"] = b"\xef\xbb\xbf" + files["run_windows.ps1"].replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    files["case.json"] = json.dumps(case, ensure_ascii=False, indent=2).encode()
    files["changes.diff"] = (patch or "# v1 기준 코드 그대로예요 (바뀐 줄 없음)\n").encode()
    files["README.md"] = readme(case).encode()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in sorted(files):
            info = zipfile.ZipInfo(f"{folder}/{name}", date_time=(2026, 12, 14, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o755 if name in ("run.sh", "run_case.py") else 0o644) << 16
            archive.writestr(info, files[name])
    return f"{folder}.zip", buffer.getvalue(), case


def expected_from(find_video, sha: str) -> dict:
    """What the server measured on esmini for exactly this code (its esmini videos carry their run's result), when it has it."""
    out: dict = {"esmini": {}}
    for level in ("local", "sil"):
        found = find_video(level, "esmini", sha) if find_video else None
        if found:
            out["esmini"][level] = {k: found.get(k) for k in ("verdict", "contact_s", "min_gap_m", "brake_request_s")} | {"video_id": found.get("id")}
    return out


def readme(case: dict) -> str:
    changed = "\n".join(f"- `{p}`" for p in case["changed_files"]) or "- 없음 (v1 기준 코드 그대로)"
    exp = (case.get("expected") or {}).get("esmini") or {}
    exp_lines = "\n".join(f"- {LEVEL_KO[k]}: {v['verdict']}" + (f", {v['contact_s']}초 충돌" if v.get("contact_s") is not None else f", 최소 간격 {v.get('min_gap_m')} m")
                          for k, v in exp.items()) or "- 서버가 아직 이 코드를 esmini로 돌리지 않았어요. 서버가 돌린 뒤 다시 받으면 비교 줄이 생겨요."
    note = ("참고: " + case["note"]) if case.get("note") else ""
    return f"""# 로컬 실행 패키지 (esmini) — {case['title']}

케이스 `{case['capsule_key']}` · 장면 `{case['scenario']}` · {case['parameter']} = {case['parameter_value']} · seed {case['seed']}
코드: **{case['label']}** (code_sha `{case['code_sha']}`)

이 폴더 하나로 서버와 **똑같은 코드, 똑같은 장면, 똑같은 seed**를 내 PC의 esmini에서 돌려 볼 수 있어요.
판정(PASS/FAIL, 최소 간격, 최소 TTC)도 서버와 같은 계산(`sil_eval.py`)을 써요.

## 1. 준비물
- Python 3.9 이상 (따로 설치할 파이썬 패키지는 없어요)
- 인터넷 (처음 한 번만 esmini {case['esmini']}를 공식 GitHub 릴리스에서 받아요. 약 45~145 MB)

## 2. 실행하기
**윈도우**: 이 폴더에서 PowerShell을 열고 아래를 입력해요.
```
powershell -ExecutionPolicy Bypass -File .\\run_windows.ps1
```
**맥·리눅스**: 터미널에서 아래를 입력해요. (실행 권한이 없다고 나오면 `bash run.sh`)
```
./run.sh
```

옵션
- 창을 띄워서 보기: 윈도우 `-Window`, 맥·리눅스 `--window`
- SIL 조건만: 윈도우 `-Level sil`, 맥·리눅스 `--level sil`
- esmini가 이미 있으면 `ESMINI_LIB_PATH`에 esminiLib 파일 경로를 넣어 두면 다운로드를 건너뛰어요.

## 3. 결과 읽기
`[local]`은 이상적인 조건, `[sil]`은 현실적인 조건(라이다 10 Hz, 위치 노이즈, 브레이크 지연, 노면 마찰) 결과예요.
- `PASS` / `FAIL`: 부딪히지 않았으면 PASS예요. 아무 일도 없는데 먼저 브레이크를 밟아서 피한 건(조기 제동) FAIL로 쳐요.
- `min gap`: 내 차 앞길에 있던 차와 가장 가까웠던 간격이에요. 0보다 작으면 겹쳤다(충돌)는 뜻이에요.
- `min TTC`: 그대로 가면 몇 초 뒤에 부딪히는지의 최솟값이에요. 작을수록 아슬아슬했어요.
- 마지막 줄 `RESULT PASS/FAIL`이 전체 판정이에요. 자세한 기록은 `results/` 폴더의 JSON에 있어요.
- 서버가 같은 코드를 esmini로 이미 돌렸다면 `서버 esmini 결과와 같아요 ✔`가 같이 나와요.

서버가 이 코드로 측정한 esmini 결과:
{exp_lines}

## 4. 고쳐서 다시 돌려 보기
1. `sil/fidelity/stack.py`, `sil/autonomy/planning.py`, `sil/autonomy/control.py` 중 고칠 파일을 열어 고쳐요.
   (예: `stack.py`의 `IN_PATH_M`, `CONFIRM_HITS` / `planning.py`의 `TTC_THRESHOLD_S`)
2. `run_windows.ps1` 또는 `run.sh`를 다시 실행해요. 몇 초면 끝나요.
3. PASS가 나오면 고친 .py 파일을 케이스 화면의 **4. 개발팀 수정**에서 올려요. 서버가 같은 장면으로 다시 확인해요.

## 5. 들어 있는 것
| 파일 | 내용 |
| --- | --- |
| `scenarios/{case['scenario']}.xosc`, `scenarios/*.xodr` | 장면(OpenSCENARIO)과 도로(OpenDRIVE). 서버가 esmini에 주는 것과 같아요 |
| `sil/fidelity/` | 실행기(서버와 같은 코드). 0.025초마다 센서 → 판단 → 브레이크를 돌려요 |
| `sil/autonomy/`, `sil/fidelity/stack.py` | 테스트 대상 코드 (이 버전, 고친 내용이 들어가 있어요) |
| `sil/adapters/` | esmini 연결 코드 |
| `sil_eval.py` | 판정 계산 (서버와 같은 파일) |
| `run_case.py` | 실제로 돌리는 파이썬 스크립트 |
| `run.sh`, `run_windows.ps1` | esmini 자동 다운로드 + 실행 |
| `case.json` | 케이스 정보, 조건, 서버 결과 |
| `changes.diff` | v1 기준 코드에서 바뀐 부분 |

v1에서 바뀐 파일:
{changed}

{note}
"""
