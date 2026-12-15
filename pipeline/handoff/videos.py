"""Simulator videos: recorded automatically by every simulator run, kept in the object store, found by lookup.

Who records
* CARLA runs record themselves (handoff.record_carla: the CARLA run path with a chase camera). The
  test PC runner uploads the MP4 + frames.json + run.json: a stage-5 CARLA rerun carries it inside
  the uploaded result (handoff.rerun_local), a plain SIL run posts it to POST /v1/videos.
* esmini renders the local run and every server rerun headlessly (handoff.render: esmini's own
  viewer under Xvfb, software OpenGL), right after the case opens and after each rerun.

Where it is kept
* The object store: S3 on AWS (HANDOFF_VIDEO_BUCKET, private; the browser gets a presigned URL),
  FileObjectStore/MinIO/memory elsewhere. Keys:
    <tenant>/cases/<case>/videos/<version>/<level>-<sim>-<id>/{video.mp4,frames.json,run.json}   a case's rerun
    <tenant>/runs/<scenario>/<value>/s<seed>/<level>-<sim>/<code_sha>/<id>/...                     a runner upload
* The videos table holds one row per recording (scenario, value, seed, level, sim, code_sha).
  A case version shows a video only when code_sha matches exactly the code that version ran.

fixtures/videos holds eight CARLA runner recordings (2026-12-14, CARLA 0.9.16, test PC) that seed an
empty store as the initial data of the two existing runs. Nothing serves files from that folder.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path

SAMPLES = Path(os.environ.get("HANDOFF_VIDEO_SAMPLES") or Path(__file__).resolve().parents[1] / "fixtures" / "videos")
FONTS = (os.environ.get("HANDOFF_VIDEO_FONT", ""), "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "C:/Windows/Fonts/consola.ttf")
HOW = {
    "carla_runner": "CARLA 러너가 이 실행을 돌리면서 자차 추적 카메라로 자동 녹화해 올렸어요(틱마다 한 장).",
    "esmini_renderer": "서버가 이 버전의 코드를 esmini로 한 번 더 돌리면서 자동으로 찍었어요(GPU 없이 Xvfb 소프트웨어 렌더링). 서버 재실행 판정은 Python 월드라 이 영상의 판정과 다를 수 있어요.",
    "local_renderer": "서버가 같은 코드를 로컬 Python 월드(차량 모델)로 돌린 결과를, 틱마다 위에서 본 그림으로 자동으로 그렸어요. 3D 시뮬레이터 녹화가 아니라 그 실행의 궤적을 그린 영상이에요.",
}
SOURCES = {
    "carla_runner": "CARLA 러너 (테스트 PC, CARLA 0.9.16)",
    "esmini_renderer": "esmini 자동 렌더러 (서버, Xvfb 소프트웨어 렌더링)",
    "local_renderer": "로컬 실행 궤적 렌더러 (서버, Python 월드 결과를 위에서 본 그림)",
}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def code_sha(overrides: dict[str, str]) -> str:
    """Same digest as codeflow.code_sha: the files that differ from the repository, sorted."""
    return digest(json.dumps(overrides, sort_keys=True))


def kind_of(simulator: str) -> str:
    name = str(simulator).lower()
    return "carla" if name.startswith("carla") else "python" if name.startswith("python") else "esmini"


def store_of(services):
    return getattr(services, "videos", None) or services.objects


# ---------------------------------------------------------------- encoding (runner and renderer)

def ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _font() -> str | None:
    return next((f for f in FONTS if f and Path(f).is_file()), None)


def _font_arg(path: str) -> str:
    """A font path for drawtext: forward slashes, and the drive colon escaped (C\\:/Windows/...), or Windows paths break the filter."""
    return path.replace("\\", "/").replace(":", "\\:")


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "\\%").replace(",", "\\,")


def labels(meta: dict) -> tuple[str, str]:
    kind = kind_of(meta["simulator"])
    sim = (f"CARLA {meta.get('server_version', '')} {str(meta.get('town', '')).split('/')[-1]}".strip() if kind == "carla"
           else "Python world (local vehicle model)" if kind == "python"
           else f"esmini {str(meta.get('esmini', '')).split()[0] if meta.get('esmini') else ''}".strip())
    level = meta.get("conditions") or ("SIL conditions (lidar 10 Hz, occlusion, brake lag, wet)" if meta["level"] == "sil" else "local, ideal conditions")
    code = meta.get("code_label") or ("stack as sent (v1)" if meta.get("code_sha") == code_sha({}) else f"code {meta.get('code_sha')}")
    return f"{sim} | {level}", f"{meta['scenario']} value={meta.get('value')} seed={meta['seed']} | {code}"


def encode(frames: Path, pattern: str, meta: dict, out: Path, *, crf: int = 28, preset: str = "veryfast") -> Path:
    """Frames (frames/<pattern>, one per simulation tick) -> browser-playable H.264 MP4 with a label and the simulation clock."""
    exe = ffmpeg()
    if exe is None:
        raise RuntimeError("ffmpeg가 없어요. 'pip install imageio-ffmpeg'로 설치하거나 PATH에 ffmpeg를 두세요.")
    fps, t0 = meta["fps"], meta["t0"]
    vf = ["scale=960:-2"]
    font = _font()
    if font:
        head, sub = labels(meta)
        box = f"fontfile='{_font_arg(font)}':fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=6"
        clock = f"t=%{{eif\\:floor(({t0}+n/{fps})*100)/100\\:d}}.%{{eif\\:mod(floor(({t0}+n/{fps})*100)\\,100)\\:d\\:2}} s"
        vf += [f"drawtext={box}:fontsize=17:x=10:y=10:text='{_esc(head)}'", f"drawtext={box}:fontsize=15:x=10:y=40:text='{_esc(sub)}'",
               f"drawtext={box}:fontsize=22:x=w-tw-12:y=h-th-12:text='{clock}'"]
    source = ["-framerate", str(fps), "-i", str(frames / pattern)] if frames.is_dir() else ["-i", str(frames)]
    subprocess.run([exe, "-v", "error", "-y", *source, "-vf", ",".join(vf), "-r", str(fps), "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-crf", str(crf), "-preset", preset, "-movflags", "+faststart", "-an", str(out)], check=True)
    return out


# ---------------------------------------------------------------- the store

def _entry(row) -> dict:
    return {**row.meta, "id": row.id, "url": f"/v1/videos/{row.id}"}


def _adapter_stamp(simulator: str) -> dict | None:
    from handoff.simadapters.registry import stamp

    return stamp(simulator)


def save(services, tenant: str, *, mp4: bytes, meta: dict, run: dict | None, source: str, capsule_key: str | None = None,
         version: str | None = None, vid: str | None = None) -> dict:
    """Upload one recording and index it. meta: frames.json of the recording (scenario, value, seed, level, simulator, code_sha, t0, fps, ...)."""
    for field in ("scenario", "seed", "level", "simulator", "code_sha", "fps", "t0"):
        if field not in meta:
            raise ValueError(f"영상 정보(frames.json)에 {field}가 없어요")
    if source not in SOURCES:
        raise ValueError(f"모르는 녹화 출처예요: {source}")
    from handoff.db import VideoRecord

    if not mp4[4:8] == b"ftyp":
        raise ValueError("MP4 파일이 아니에요")
    kind = kind_of(meta["simulator"])
    vid = vid or uuid.uuid4().hex[:12]
    value = meta.get("value")
    if capsule_key:
        prefix = f"{tenant}/cases/{capsule_key}/videos/{version}/{meta['level']}-{kind}-{vid}"
    else:
        prefix = f"{tenant}/runs/{meta['scenario']}/{value}/s{meta['seed']}/{meta['level']}-{kind}/{meta['code_sha']}/{vid}"
    store = store_of(services)
    frames = meta.get("frames") or []
    head, sub = labels(meta)
    entry = {
        "scenario": meta["scenario"], "value": value, "seed": int(meta["seed"]), "level": meta["level"], "simulator_kind": kind, "simulator": meta["simulator"],
        "simulator_label": head.split(" | ")[0], "code_sha": meta["code_sha"], "settings_label": sub.split(" | ")[-1],
        "stack_settings": meta.get("stack_settings") or {}, "verdict": meta.get("verdict"), "contact_s": meta.get("contact_s"),
        "contact_speed_mps": meta.get("contact_speed_mps"), "min_gap_m": meta.get("min_gap_m"), "brake_request_s": meta.get("brake_request_s"),
        "phantom_brake": bool(meta.get("phantom_brake")), "t0": meta["t0"], "fps": meta["fps"],
        "duration_s": meta.get("duration_s") or round(len(frames) / meta["fps"], 3), "bytes": len(mp4),
        "source": source, "source_label": SOURCES[source], "seeded": bool(meta.get("seeded")), "how": meta.get("how") or HOW[source],
        "capsule_key": capsule_key, "version": version, "object_key": prefix + "/video.mp4", "recorded_at": meta.get("recorded_at") or now(),
        "adapter": _adapter_stamp(meta["simulator"]),
    }
    store.put_bytes(prefix + "/video.mp4", mp4, "video/mp4")
    store.put_bytes(prefix + "/frames.json", json.dumps(meta).encode(), "application/json")
    if run is not None:
        store.put_bytes(prefix + "/run.json", json.dumps(run).encode(), "application/json")
    session = services.sessions()
    session.info["tenant"] = tenant
    try:
        session.add(VideoRecord(id=vid, tenant_id=tenant, scenario=entry["scenario"], value=None if value is None else float(value), seed=entry["seed"],
                                level=entry["level"], kind=kind, code_sha=entry["code_sha"], capsule_key=capsule_key, version=version, source=source,
                                object_key=entry["object_key"], meta=entry))
        session.commit()
    finally:
        session.close()
    return {**entry, "id": vid, "url": f"/v1/videos/{vid}"}


def lookup(services, tenant: str, scenario: str, value, seed: int, level: str, kind: str, sha: str) -> dict | None:
    from sqlalchemy import select

    from handoff.db import VideoRecord

    session = services.sessions()
    session.info["tenant"] = tenant
    try:
        rows = session.scalars(select(VideoRecord).where(VideoRecord.tenant_id == tenant, VideoRecord.scenario == scenario, VideoRecord.seed == int(seed),
                                                         VideoRecord.level == level, VideoRecord.kind == kind, VideoRecord.code_sha == sha)
                               .order_by(VideoRecord.created_at.desc())).all()
    finally:
        session.close()
    for row in rows:
        if value is None or row.value is None or abs(row.value - float(value)) < 1e-6:
            return _entry(row)
    return None


def get(services, tenant: str, vid: str) -> dict | None:
    from handoff.db import VideoRecord

    session = services.sessions()
    session.info["tenant"] = tenant
    try:
        row = session.get(VideoRecord, vid)
        return _entry(row) if row is not None and row.tenant_id == tenant else None
    finally:
        session.close()


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------- initial data

def seed_samples(services, tenant: str) -> int:
    """Seed an empty store with the bundled CARLA runner recordings (the two existing SIMPHERA runs). Idempotent."""
    from sqlalchemy.exc import IntegrityError

    index = SAMPLES / "index.json"
    if not index.is_file():
        return 0
    added = 0
    for item in json.loads(index.read_text(encoding="utf-8")).get("videos", []):
        vid = "seed-" + item["id"].replace("_", "-")[:59]
        if get(services, tenant, vid) is not None or not (SAMPLES / item["file"]).is_file():
            continue
        run_path = SAMPLES / item["file"].replace(".mp4", ".run.json")
        meta = {**item, "seeded": True, "how": "초기 데이터: 테스트 PC의 CARLA 러너(handoff.record_carla)가 이 실행을 돌리며 자차 추적 카메라로 녹화했어요. 이후 CARLA 실행은 녹화가 자동으로 올라와요."}
        try:
            save(services, tenant, mp4=(SAMPLES / item["file"]).read_bytes(), meta=meta, run=json.loads(run_path.read_text()) if run_path.is_file() else None,
                 source="carla_runner", vid=vid)
            added += 1
        except IntegrityError:  # another process seeded it at the same moment
            continue
    return added


def bundle(sources: list[Path]) -> None:
    """Maintainer tool: turn CARLA runner output folders into fixtures/videos (index.json, MP4, run.json)."""
    SAMPLES.mkdir(parents=True, exist_ok=True)
    items = []
    for folder in sources:
        meta = json.loads((folder / "frames.json").read_text(encoding="utf-8"))
        name = f"{meta['scenario']}_{meta['level']}_carla_{meta['code_sha']}.mp4"
        shutil.copyfile(folder / "video.mp4", SAMPLES / name)
        shutil.copyfile(folder / "run.json", SAMPLES / name.replace(".mp4", ".run.json"))
        items.append({k: v for k, v in meta.items() if k != "frames"} | {"id": name[:-4], "file": name, "duration_s": round(len(meta["frames"]) / meta["fps"], 3)})
    (SAMPLES / "index.json").write_text(json.dumps({"videos": sorted(items, key=lambda i: i["id"])}, ensure_ascii=False, indent=1), encoding="utf-8")


def post(api: str, folder: Path, tenant: str | None = None) -> dict:
    """Runner side: send a recording folder (video.mp4, frames.json, run.json) to POST /v1/videos."""
    import urllib.request

    body = {"meta": json.loads((folder / "frames.json").read_text(encoding="utf-8")), "run": json.loads((folder / "run.json").read_text(encoding="utf-8")),
            "mp4_base64": base64.b64encode((folder / "video.mp4").read_bytes()).decode(), "source": "carla_runner"}
    request = urllib.request.Request(api.rstrip("/") + "/v1/videos", data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", **({"X-Tenant": tenant} if tenant else {})})
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("bundle", help="maintainer: runner output folders -> fixtures/videos")
    b.add_argument("folders", nargs="+", type=Path)
    p = sub.add_parser("post", help="send a runner output folder to the API")
    p.add_argument("folder", type=Path)
    p.add_argument("--api", required=True)
    args = parser.parse_args(argv)
    if args.command == "bundle":
        bundle(args.folders)
    else:
        print(json.dumps(post(args.api, args.folder), ensure_ascii=False)[:400])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
