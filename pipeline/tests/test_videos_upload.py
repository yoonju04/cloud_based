"""Simulator videos (recorded by every run, kept in the object store, found by lookup) and the .py / .ipynb upload."""

import base64
import json
import os
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import handoff.api as api
from handoff import codeflow, render, videos
from handoff.resources import Settings, build_services
from handoff.upload import UploadError, read_upload
from handoff.workflow import process_one

STACK_SRC = (Path(api.__file__).resolve().parents[2] / "sil-failure-platform" / "fidelity" / "stack.py").read_text(encoding="utf-8")
V1 = codeflow.digest(json.dumps({}))
ESMINI = Path("/workspace/esmini/esmini-demo/bin/libesminiLib.so")


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    client = TestClient(api.create_app(services))

    def open_case(run_id: str) -> str:
        key = client.post(f"/v1/integrations/simphera/runs/{run_id}").json()["capsule_key"]
        client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
        process_one(services)
        return key

    client.services = services
    return client, open_case


def notebook(*cells: tuple[str, str]) -> str:
    return json.dumps({"nbformat": 4, "nbformat_minor": 5, "metadata": {},
                       "cells": [{"cell_type": k, "metadata": {}, "source": s.splitlines(True), **({"outputs": [], "execution_count": None} if k == "code" else {})} for k, s in cells]})


def test_an_empty_store_is_seeded_with_the_carla_runner_recordings_once(case):
    client, _ = case
    services = client.services
    assert videos.seed_samples(services, "demo") == 0  # create_app already did it
    v1 = videos.lookup(services, "demo", "cut_in", 14.0, 0, "sil", "carla", V1)
    assert v1["source"] == "carla_runner" and v1["seeded"] and v1["verdict"] == "FAIL" and v1["object_key"].startswith("demo/runs/cut_in/")
    assert services.objects.exists(v1["object_key"]) and services.objects.exists(v1["object_key"].replace("video.mp4", "run.json"))
    assert videos.lookup(services, "demo", "cut_in", 14.0, 1, "sil", "carla", V1) is None  # another seed is another run
    assert videos.lookup(services, "other", "cut_in", 14.0, 0, "sil", "carla", V1) is None  # tenants do not share


def test_case_videos_are_looked_up_by_the_code_of_each_version_and_streamed(case):
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    got = client.get(f"/v1/capsules/{key}/videos").json()
    v1 = got["versions"]["v1"]["sil_carla"]
    assert v1["verdict"] == "FAIL" and v1["url"] == f"/v1/videos/{v1['id']}"
    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    v2 = codeflow.with_constant(files[codeflow.STACK], "IN_PATH_M", "2.6")
    client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "경로 기준 넓힘", "files": {codeflow.STACK: v2}})
    got = client.get(f"/v1/capsules/{key}/videos").json()
    assert got["versions"]["v2"]["sil_carla"]["verdict"] == "PASS" and got["versions"]["v2"]["sil_carla"]["code_sha"] == got["versions"]["v2"]["code_sha"]
    part = client.get(v1["url"], headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100 and part.headers["content-range"].endswith(f"/{v1['bytes']}")
    assert client.get(v1["url"]).content[4:8] == b"ftyp"
    assert client.get("/v1/videos/nope").status_code == 404


def test_a_runner_upload_is_stored_and_found(case):
    client, _ = case
    mp4 = (videos.SAMPLES / "cut_in_sil_carla_44136fa3.mp4").read_bytes()
    meta = {"scenario": "cut_in", "value": 12.0, "seed": 3, "level": "sil", "simulator": "carla (Carla/Maps/Town04_Opt)", "code_sha": V1, "fps": 40, "t0": 0.025,
            "frames": [], "verdict": "FAIL", "contact_s": 4.0, "server_version": "0.9.16", "town": "Carla/Maps/Town04_Opt"}
    made = client.post("/v1/videos", json={"meta": meta, "run": {"ticks": []}, "mp4_base64": base64.b64encode(mp4).decode()}).json()
    assert made["object_key"].startswith("demo/runs/cut_in/12.0/s3/sil-carla/")
    assert videos.lookup(client.services, "demo", "cut_in", 12.0, 3, "sil", "carla", V1)["id"] == made["id"]
    bad = client.post("/v1/videos", json={"meta": meta, "mp4_base64": base64.b64encode(b"not a video").decode()})
    assert bad.status_code == 422


def test_a_carla_rerun_upload_carries_its_video_into_the_store(case):
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    v2 = codeflow.with_constant(files[codeflow.STACK], "IN_PATH_M", "2.6")
    client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "경로 기준 넓힘", "files": {codeflow.STACK: v2}})
    bundle = client.get(f"/v1/capsules/{key}/bundle").json()
    run = json.loads((videos.SAMPLES / "cut_in_sil_carla_c89fde63.run.json").read_text())
    run["handoff_rerun"] = {k: bundle[k] for k in ("capsule_key", "version", "code_sha")}
    meta = next(i for i in json.loads((videos.SAMPLES / "index.json").read_text())["videos"] if i["id"] == "cut_in_sil_carla_c89fde63")
    run["handoff_video"] = {"meta": meta, "mp4_base64": base64.b64encode((videos.SAMPLES / meta["file"]).read_bytes()).decode()}
    after = client.post(f"/v1/capsules/{key}/reruns/carla?by=정윤주", json=run).json()
    assert after["stage"]["state"] == "passed"
    found = client.get(f"/v1/capsules/{key}/videos").json()["versions"]["v2"]["sil_carla"]
    assert found["capsule_key"] == key and found["version"] == "v2" and found["object_key"].startswith(f"demo/cases/{key}/videos/v2/")
    audit = client.get(f"/v1/capsules/{key}/audit").json()["entries"]
    assert any(e["tool_name"] == "video" and "CARLA" in e["reason"] for e in audit)


def test_hidden_stopped_car_suggestion_is_held_against_the_real_carla_run(case):
    client, open_case = case
    key = open_case("hidden_stopped_car_carla_sil")
    a = client.get(f"/v1/capsules/{key}").json()["flow"]["analyses"][0]
    s = a["suggestion"]
    assert (s["name"], s["to"]) == ("CONFIRM_HITS", "2") and s["passes"]  # the Python world passes, barely
    assert s["carla"]["verdict"] == "FAIL" and s["carla"]["contact_s"] == 4.55
    assert "실제 CARLA에서는 아직 충돌" in a["headline"] and "고쳐졌다고 보면 안 돼요" in s["verified"]


@pytest.mark.skipif(not ESMINI.is_file() or not shutil.which("xvfb-run"), reason="esmini + Xvfb not installed here")
def test_the_server_films_v1_and_each_rerun_on_esmini(case, monkeypatch):
    monkeypatch.setenv("ESMINI_LIB_PATH", str(ESMINI))
    monkeypatch.setenv("HANDOFF_RENDER_VIDEOS", "auto")
    monkeypatch.setenv("HANDOFF_RENDER_SYNC", "1")
    monkeypatch.delenv("DISPLAY", raising=False)
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    got = client.get(f"/v1/capsules/{key}/videos").json()
    local, sil = got["versions"]["v1"]["local_esmini"], got["versions"]["v1"]["sil_esmini"]
    assert local["source"] == "esmini_renderer" and local["verdict"] == "PASS" and sil["level"] == "sil"
    assert client.get(local["url"]).content[4:8] == b"ftyp"
    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    v2 = codeflow.with_constant(files[codeflow.STACK], "IN_PATH_M", "2.6")
    client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "x", "files": {codeflow.STACK: v2}})
    client.post(f"/v1/capsules/{key}/reruns", json={"by": "정윤주"})
    after = client.get(f"/v1/capsules/{key}/videos").json()["versions"]["v2"]
    assert after["sil_esmini"]["capsule_key"] == key and after["sil_esmini"]["version"] == "v2"


def test_without_esmini_the_renderer_says_why(monkeypatch):
    monkeypatch.delenv("ESMINI_LIB_PATH", raising=False)
    monkeypatch.setenv("HANDOFF_RENDER_VIDEOS", "auto")
    ok, why = render.available()
    assert not ok and "esmini" in why


@pytest.mark.parametrize("name,content,expected", [
    ("notes.txt", "x = 1", "지원하지 않는 파일 형식"),
    ("empty.ipynb", notebook(("markdown", "# 메모")), "코드 셀이 없어요"),
    ("bad.ipynb", "{not json", "JSON 형식이 아니에요"),
    ("broken.py", "IN_PATH_M = 2.6\ndef step(self, t\n    return 0\n", "2번째 줄 문법 오류"),
    ("cells.ipynb", notebook(("code", "IN_PATH_M = 2.6\n"), ("code", "def f(:\n  pass")), "코드 셀 2의 1번째 줄 문법 오류"),
    ("unrelated.py", "def hello():\n    return 1\n", "이름이 같은 함수·클래스·상수를 찾지 못했어요"),
])
def test_wrong_uploads_get_korean_reasons(case, name, content, expected):
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    r = client.post(f"/v1/capsules/{key}/uploads", json={"by": "전수빈", "filename": name, "content": content})
    assert r.status_code == 422 and expected in r.json()["detail"]


def test_an_uploaded_py_is_mapped_run_and_explained_against_that_code(case):
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    source = STACK_SRC.replace("CONFIRM_HITS = 3", "CONFIRM_HITS = 2")
    r = client.post(f"/v1/capsules/{key}/uploads", json={"by": "전수빈", "filename": "stack.py", "content": source}).json()
    assert r["mapping"][0]["path"] == codeflow.STACK and r["mapping"][0]["mode"] == "whole"
    assert [(c["name"], c["from"], c["to"]) for c in r["changed"][0]["constants"]] == [("CONFIRM_HITS", "3", "2")]
    assert r["kpi"]["upload"]["sil"]["verdict"] == "FAIL" and not r["passes"]
    a = r["analysis"]
    assert a["gate"]["function"] == "Stack.step" and "CONFIRM_HITS" in a["gate"]["code"]
    assert any("제동 시점을 바꾸지 못했어요" in line for line in a["explain"])
    assert any("CARLA" in line and "FAIL" in line for line in a["explain"])  # the CARLA runner filmed exactly this code
    s = a["suggestion"]
    assert (s["name"], s["to"], s["passes"]) == ("IN_PATH_M", "2.6", True) and s["carla"]["verdict"] == "PASS"
    assert "CONFIRM_HITS = 2" in s["files"][codeflow.STACK] and "IN_PATH_M = 2.6" in s["files"][codeflow.STACK]
    sent = client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "업로드 + AI 제안", "files": s["files"], "source": "upload:stack.py+ai"}).json()
    assert sent["flow"]["current"] == "v2" and sent["flow"]["versions"][-1]["origin"] == "upload:stack.py+ai"
    assert client.post(f"/v1/capsules/{key}/reruns", json={"by": "정윤주"}).json()["stage"]["state"] == "passed"
    audit = {e["tool_name"] for e in client.get(f"/v1/capsules/{key}/audit").json()["entries"]}
    assert {"code_upload", "upload_analysis"} <= audit


def test_a_notebook_cell_replaces_only_the_matching_definition(case):
    client, open_case = case
    key = open_case("cut_in_carla_sil")
    nb = notebook(("markdown", "# 실험"), ("code", "%load_ext autoreload\nimport json"), ("code", "IN_PATH_M = 2.6\n"), ("code", "print(json.dumps({}))"))
    r = client.post(f"/v1/capsules/{key}/uploads", json={"by": "전수빈", "filename": "fix.ipynb", "content": nb}).json()
    assert r["kind"] == "ipynb" and r["cells"] == [1, 2, 3]
    assert [m["from"] for m in r["mapping"]] == ["코드 셀 2"] and r["mapping"][0]["mode"] == "merged"
    assert r["files"][codeflow.STACK] == STACK_SRC.replace("IN_PATH_M = 1.8", "IN_PATH_M = 2.6")
    assert r["passes"] and r["analysis"]["suggestion"] is None
    assert r["videos"]["sil"]["verdict"] == "PASS" and r["videos"]["sil"]["source"] == "carla_runner"
    again = client.post(f"/v1/capsules/{key}/uploads", json={"by": "전수빈", "filename": "same.py", "content": STACK_SRC})
    assert again.status_code == 422 and "바뀐 곳이 없어요" in again.json()["detail"]


def test_magics_are_commented_out_of_notebooks():
    name, kind, chunks = read_upload("a.ipynb", notebook(("code", "%matplotlib inline\n!pip install x\nIN_PATH_M = 2.0")))
    assert kind == "ipynb" and chunks[0]["source"].splitlines()[:2] == ["# %matplotlib inline", "# !pip install x"]
    with pytest.raises(UploadError):
        read_upload("a.py", "   ")
