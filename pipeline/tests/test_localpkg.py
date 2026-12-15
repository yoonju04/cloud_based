"""로컬 실행 패키지 (handoff/localpkg.py): the zip runs the same code and scene as the server."""

import io
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import handoff.api as api
from handoff import codeflow, kpi_eval
from handoff.resources import Settings, build_services
from handoff.sandbox import run_jobs
from handoff.workflow import process_one

HERE = Path(__file__).resolve().parents[1]


@pytest.fixture
def case(tmp_path, monkeypatch):
    monkeypatch.setenv("HANDOFF_SIM_BACKEND", "python")
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    client = TestClient(api.create_app(services))
    key = client.post("/v1/integrations/simphera/runs/cut_in_carla_sil").json()["capsule_key"]
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(services)
    return client, key


def unzip(client, url, into: Path) -> Path:
    got = client.get(url)
    assert got.status_code == 200 and got.headers["content-type"] == "application/zip"
    name = got.headers["content-disposition"].split('filename="')[1].rstrip('"')
    zipfile.ZipFile(io.BytesIO(got.content)).extractall(into)
    return into / name[:-4]


def packaged_run(folder: Path, level: str, backend: str) -> dict:
    """Run the packaged code alone (only the zip's sil/ on the path), the way run_case.py does."""
    code = ("import json,sys; from fidelity.realism import LOCAL,SIL; from fidelity.run import run; from fidelity.scenarios import build; "
            "from sil_eval import evaluate; c=json.load(open('case.json',encoding='utf-8')); "
            f"r=run(build(c['scenario'],c['parameter_value']),{{'local':LOCAL,'sil':SIL}}['{level}'],'{backend}',seed=int(c['seed'])).to_dict(); print(json.dumps(evaluate(r)))")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"PYTHONPATH": os.pathsep.join([str(folder / "sil"), str(folder)])}
    done = subprocess.run([sys.executable, "-c", code], cwd=folder, capture_output=True, text=True, env=env, timeout=120)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_the_zip_has_scene_code_scripts_and_readme(case, tmp_path):
    client, key = case
    folder = unzip(client, f"/v1/capsules/{key}/local-package?version=v1&variant=suggestion", tmp_path)
    assert folder.name == "cut_in_v1_ai_IN_PATH_M_2p6_esmini"
    for name in ("scenarios/cut_in.xosc", "scenarios/curved_two_lane.xodr", "run.sh", "run_windows.ps1", "run_case.py", "requirements.txt", "README.md",
                 "case.json", "changes.diff", "sil_eval.py", "sil/fidelity/run.py", "sil/fidelity/world.py", "sil/autonomy/planning.py", "sil/adapters/esmini_adapter.py"):
        assert (folder / name).is_file(), name
    assert 'filepath="curved_two_lane.xodr"' in (folder / "scenarios/cut_in.xosc").read_text(encoding="utf-8")
    assert "IN_PATH_M = 2.6" in (folder / "sil/fidelity/stack.py").read_text(encoding="utf-8")
    assert (folder / "sil_eval.py").read_bytes() == (HERE / "handoff" / "kpi_eval.py").read_bytes()
    case_json = json.loads((folder / "case.json").read_text(encoding="utf-8"))
    assert (case_json["scenario"], case_json["parameter_value"], case_json["seed"], case_json["variant"]) == ("cut_in", 14.0, 0, "suggestion")
    assert case_json["changed_files"] == [codeflow.STACK]
    readme = (folder / "README.md").read_text(encoding="utf-8")
    assert "run_windows.ps1" in readme and "run.sh" in readme and "PASS" in readme
    ps1 = (folder / "run_windows.ps1").read_bytes()
    assert ps1.startswith(b"\xef\xbb\xbf") and b"\r\n" in ps1 and b"releases/download/$EsminiVersion/esmini-bin_Windows.zip" in ps1 and b'"v3.12.1"' in ps1
    sh = (folder / "run.sh").read_text(encoding="utf-8")
    assert 'ESMINI_VERSION="v3.12.1"' in sh and "esmini-bin_Linux.zip" in sh and "esmini-bin_macOS.zip" in sh
    assert subprocess.run(["bash", "-n", str(folder / "run.sh")]).returncode == 0
    assert (zipfile.ZipFile(io.BytesIO(client.get(f"/v1/capsules/{key}/local-package").content)).getinfo("cut_in_v1_esmini/run.sh").external_attr >> 16) & 0o111


def test_the_packaged_code_alone_gives_the_server_result(case, tmp_path):
    """The zip is self-contained: its own sil/ reproduces the server's run (Python world here, esmini below)."""
    client, key = case
    original = unzip(client, f"/v1/capsules/{key}/local-package?version=v1", tmp_path / "a")
    fixed = unzip(client, f"/v1/capsules/{key}/local-package?version=v1&variant=suggestion", tmp_path / "b")
    jobs = [{"id": "sil", "scenario": "cut_in", "value": 14.0, "seed": 0, "realism": "sil"}]
    stack = codeflow.base_sources()[codeflow.STACK]
    server_v1 = kpi_eval.evaluate(run_jobs({}, jobs)[0]["result"])
    server_fix = kpi_eval.evaluate(run_jobs({codeflow.STACK: stack.replace("IN_PATH_M = 1.8", "IN_PATH_M = 2.6")}, jobs)[0]["result"])
    mine_v1, mine_fix = packaged_run(original, "sil", "python"), packaged_run(fixed, "sil", "python")
    assert (mine_v1["verdict"], mine_fix["verdict"]) == ("FAIL", "PASS")
    for mine, server in ((mine_v1, server_v1), (mine_fix, server_fix)):
        assert {k: mine[k] for k in ("verdict", "contact_s", "min_gap_m", "min_ttc_s", "brake_request_s")} == {k: server[k] for k in ("verdict", "contact_s", "min_gap_m", "min_ttc_s", "brake_request_s")}


@pytest.mark.skipif(not Path(os.environ.get("ESMINI_LIB_PATH", "/nonexistent")).is_file(), reason="esmini is not installed (ESMINI_LIB_PATH)")
def test_run_case_on_esmini_matches_the_server_esmini_run(case, tmp_path):
    client, key = case
    stack = codeflow.base_sources()[codeflow.STACK]
    for variant, overrides, want in (("", {}, "FAIL"), ("&variant=suggestion", {codeflow.STACK: stack.replace("IN_PATH_M = 1.8", "IN_PATH_M = 2.6")}, "PASS")):
        folder = unzip(client, f"/v1/capsules/{key}/local-package?version=v1{variant}", tmp_path / (variant or "v1").strip("&="))
        done = subprocess.run([sys.executable, "run_case.py", "--level", "sil", "--esmini", os.environ["ESMINI_LIB_PATH"]], cwd=folder, capture_output=True, text=True, timeout=180,
                              env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
        assert done.returncode == 0, done.stderr
        assert f"RESULT {want}" in done.stdout
        mine = json.loads(next((folder / "results").glob("*_sil_esmini.json")).read_text(encoding="utf-8"))["kpi"]
        server = run_jobs(overrides, [{"id": "sil", "scenario": "cut_in", "value": 14.0, "seed": 0, "realism": "sil", "backend": "esmini"}])[0]["result"]
        assert (mine["verdict"], mine["contact_s"], mine["min_gap_m"]) == (kpi_eval.evaluate(server)["verdict"], server["contact_s"], server["min_gap_m"])


def test_unknown_variants_and_versions_are_refused(case):
    client, key = case
    assert client.get(f"/v1/capsules/{key}/local-package?variant=upload:nope").status_code == 422
    assert client.get(f"/v1/capsules/{key}/local-package?version=v7").status_code == 422
    assert client.get("/v1/capsules/cap_missing/local-package").status_code == 404


def test_kpi_eval_reads_ttc_and_the_pass_rule_from_ticks():
    record = json.loads((api.SIMPHERA_RUNS / "cut_in_carla_sil.json").read_text(encoding="utf-8"))
    k = kpi_eval.evaluate(record)
    assert k["verdict"] == "FAIL" and k["contact_s"] == record["contact_s"] and k["min_ttc_s"] == 0.0
    assert kpi_eval.evaluate({"verdict": "PASS", "phantom_brake": True, "ticks": []})["verdict"] == "FAIL"
    tick = {"ego_speed": 20.0, "cars": {"A": {"gap": 10.0, "lateral": 0.2, "speed": 15.0}, "B": {"gap": 2.0, "lateral": 3.5, "speed": 0.0}}}
    assert kpi_eval.ttc_of(tick) == (2.0, "A")  # B is in the next lane
