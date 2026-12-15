"""Simulator Adapter Layer: registry, honest skeletons, and no change in what esmini/CARLA/Python runs give."""

import base64
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import handoff.api as api
from handoff import carla_jobs, codeflow, kpi_eval, sandbox, videos
from handoff.convert import _load_ticks, _tick, convert_tree
from handoff.resources import Settings, build_services
from handoff.simadapters import NotConnected, NotSupported, RunContext, registry
from handoff.simadapters.canonical import SIGNALS, CanonicalScenario, to_canonical_unit
from handoff.workflow import process_one

ROOT = Path(__file__).resolve().parents[1]
ESMINI_RECORDS = sorted((ROOT / "fixtures" / "fidelity_esmini").rglob("*.json"))
CARLA_RUNS = videos.SAMPLES
TOKEN = "adapter-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
STACK_SRC = (Path(api.__file__).resolve().parents[2] / "sil-failure-platform" / "fidelity" / "stack.py").read_text(encoding="utf-8")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv(carla_jobs.TOKEN_ENV, TOKEN)
    services = build_services(Settings(database_url=f"sqlite:///{tmp_path}/handoff.db"))
    c = TestClient(api.create_app(services))
    c.services = services
    return c


# ---------------------------------------------------------------- registry

def test_registry_mirrors_the_diagram_and_says_what_is_real():
    ids = [a.id for a in registry.all_adapters()]
    assert ids == ["carla", "esmini", "veos", "simphera", "python"]
    status = {a.id: a.status for a in registry.all_adapters()}
    assert status == {"carla": "poc_connected", "esmini": "poc_connected", "veos": "integration_candidate", "simphera": "integration_candidate", "python": "internal"}
    d = registry.describe()
    assert [c["id"] for c in d["simulators"]] == ["carla", "esmini", "veos", "simphera"] and [c["id"] for c in d["internal"]] == ["python"]
    assert [i["name"] for i in d["layers"][1]["items"]] == ["Scenario Adapter", "Execution Adapter", "Telemetry Adapter", "Result Adapter"]
    assert d["layers"][2]["title"] == "Canonical Investigation Capsule" and d["layers"][3]["title"] == "Failure Handoff Platform"
    for card in d["simulators"]:
        assert card["mapping"] and card["references"] and set(card["adapters"]) == {"scenario", "execution", "telemetry", "result"}
        assert card["connected"] == (card["status"] == "poc_connected")
    assert set(SIGNALS) >= {"time", "ego.speed", "ego.accel_request", "target.gap", "target.lateral", "target.speed"}


def test_resolve_and_stamp_from_the_run_simulator_label():
    assert registry.resolve("carla (Carla/Maps/Town04_Opt)").id == "carla"
    assert registry.resolve("esmini").id == "esmini"
    assert registry.resolve("python (no simulator)").id == "python"
    assert registry.resolve("veos") is None and registry.resolve("") is None and registry.resolve(None) is None  # nothing ever comes from a candidate
    s = registry.stamp("carla (Carla/Maps/Town04_Opt)")
    assert s == {"simulator_id": "carla", "adapter": "handoff.simadapters.carla", "adapter_version": registry.get("carla").version,
                 "simulator_label": "carla (Carla/Maps/Town04_Opt)", "canonical_schema": "1.0"}
    assert registry.stamp("python (no simulator)")["adapter"] == "handoff.simadapters.python_world"
    with pytest.raises(KeyError):
        registry.get("aurelion")


def test_canonical_units_convert_and_never_guess():
    assert to_canonical_unit(36.0, "km/h") == pytest.approx((10.0, "m/s"))
    assert to_canonical_unit(250.0, "ms") == pytest.approx((0.25, "s"))
    assert to_canonical_unit(1.0, "g")[1] == "m/s^2"
    with pytest.raises(ValueError):
        to_canonical_unit(1.0, "furlong/fortnight")


@pytest.mark.parametrize("simulator_id", ["veos", "simphera"])
def test_candidates_raise_not_connected_and_never_make_a_result(simulator_id):
    a = registry.get(simulator_id)
    sc, ctx = CanonicalScenario(key="cut_in", parameter_value=14.0, seed=0), RunContext()
    calls = [lambda: a.scenario.prepare(sc), lambda: a.execution.start(sc, ctx), lambda: a.execution.status("x", ctx), lambda: a.execution.stop("x", ctx),
             lambda: a.telemetry.to_canonical({"ticks": []}), lambda: a.result.to_canonical({"verdict": "PASS"})]
    for call in calls:
        with pytest.raises(NotConnected) as err:
            call()
        assert err.value.simulator_id == simulator_id and "결과도 만들지 않았어요" in str(err.value)
    card = a.card()
    assert card["connected"] is False and card["status_label"] == "통합 후보 · 미연결" and card["live"]["ok"] is False


def test_veos_mapping_uses_asam_xil_maport_and_simphera_uses_rest_concepts():
    veos = " ".join(row["reference"] for row in registry.get("veos").mapping)
    for name in ("LoadConfiguration", "StartSimulation", "StopSimulation", "getState", "CreateCapture", "Fetch", "eSIMULATION_RUNNING"):
        assert name in veos
    simphera = " ".join(row["reference"] for row in registry.get("simphera").mapping)
    assert "test suite" in simphera and "파라미터 변형" in simphera
    assert all(ref["url"].startswith("https://") for a in ("veos", "simphera") for ref in registry.get(a).references)


# ---------------------------------------------------------------- esmini / Python: identical results through the adapter

@pytest.mark.parametrize("path", ESMINI_RECORDS, ids=lambda p: p.relative_to(ROOT / "fixtures" / "fidelity_esmini").as_posix())
def test_esmini_records_through_the_adapter_are_identical(path):
    run = json.loads(path.read_text(encoding="utf-8"))
    run["ticks"] = _load_ticks(path, run)
    a = registry.resolve(run["simulator"])
    assert a.id == "esmini"
    canon = a.result.to_canonical(run)
    kpi = kpi_eval.evaluate(run)
    for key in ("verdict", "raw_verdict", "collision", "contact_s", "contact_speed_mps", "min_gap_m", "min_ttc_s", "min_ttc_at_s", "brake_request_s", "phantom_brake", "ticks"):
        assert getattr(canon, key) == kpi[key], key
    assert canon.adapter.simulator_id == "esmini"
    tele = a.telemetry.to_canonical(run)
    assert [t.model_dump() for t in tele.ticks] == [_tick(row).model_dump() for row in run["ticks"]]


def test_python_world_run_through_the_execution_adapter_is_the_sandbox_run():
    sc = CanonicalScenario(key="cut_in", parameter_value=14.0, seed=1, level="sil")
    handle = registry.get("python").execution.start(sc, RunContext())
    [direct] = sandbox.run_jobs({}, [{"id": "sil", "scenario": "cut_in", "value": 14.0, "seed": 1, "realism": "sil", "backend": "python"}])
    assert handle.state == "done" and handle.mode == "sync" and handle.native == direct["result"]
    assert registry.get("python").execution.status(handle.run_id).native == direct["result"]
    with pytest.raises(NotSupported):
        registry.get("python").execution.stop(handle.run_id)


@pytest.mark.skipif(not Path(os.environ.get("ESMINI_LIB_PATH") or "missing").is_file(), reason="esmini library not installed (ESMINI_LIB_PATH)")
@pytest.mark.parametrize("level", ["local", "sil"])
def test_live_esmini_through_the_adapter_equals_the_direct_fidelity_run(level):
    import sys

    sys.path.insert(0, str(sandbox.PLATFORM))
    from dataclasses import asdict

    from fidelity.realism import LOCAL, SIL
    from fidelity.run import run
    from fidelity.scenarios import build

    realism = {"local": LOCAL, "sil": SIL}[level]
    direct = run(build("cut_in", 14.0), realism, "esmini", seed=1).to_dict() | {"realism": asdict(realism)}
    handle = registry.get("esmini").execution.start(CanonicalScenario(key="cut_in", parameter_value=14.0, seed=1, level=level), RunContext())
    assert handle.state == "done", handle.message
    assert handle.native == json.loads(json.dumps(direct))
    assert registry.get("esmini").result.to_canonical(handle.native).model_dump(exclude={"adapter"}) == \
        registry.get("esmini").result.to_canonical(direct).model_dump(exclude={"adapter"})


def test_esmini_scenario_adapter_gives_the_openscenario_the_local_package_ships():
    from handoff.localpkg import scenario_files

    prepared = registry.get("esmini").scenario.prepare(CanonicalScenario(key="cut_in", parameter_value=14.0))
    assert prepared["files"] == {k: v.decode() for k, v in scenario_files("cut_in", 14.0).items()}
    assert "<OpenSCENARIO" in prepared["files"]["scenarios/cut_in.xosc"]


# ---------------------------------------------------------------- CARLA: the real runs keep their numbers

@pytest.mark.parametrize("sample,verdict,contact,gap", [("cut_in_sil_carla_44136fa3", "FAIL", 4.675, -0.052), ("cut_in_sil_carla_ad91fc68", "PASS", None, 1.857)])
def test_carla_runs_through_the_result_adapter_keep_their_numbers(sample, verdict, contact, gap):
    run = json.loads((CARLA_RUNS / f"{sample}.run.json").read_text())
    a = registry.resolve(run["simulator"])
    assert a.id == "carla"
    canon = a.result.to_canonical(run)
    assert (canon.verdict, canon.contact_s, canon.min_gap_m) == (verdict, contact, gap)
    assert a.result.summarize(run) == carla_jobs.summarize(run)  # the job panel's summary is the same function


def test_carla_execution_adapter_queues_a_runner_job_and_reads_it_back(client):
    a = registry.get("carla")
    ctx = RunContext(services=client.services, tenant=client.services.settings.tenant, by="adapter-test", extra={"filename": "stack.py"})
    handle = a.execution.start(CanonicalScenario(key="cut_in", parameter_value=14.0, seed=0), ctx)
    assert handle.mode == "queue" and handle.state == "queued" and handle.native["code_sha"] == carla_jobs.baseline_sha()
    assert a.execution.status(handle.run_id, ctx).state == "queued"
    assert a.scenario.prepare(CanonicalScenario(key="cut_in", parameter_value=14.0))["code_sha"] == carla_jobs.baseline_sha()
    with pytest.raises(NotSupported):
        a.execution.stop(handle.run_id, ctx)
    with pytest.raises(NotSupported):
        a.execution.start(CanonicalScenario(key="cut_in", parameter_value=14.0, level="local"), ctx)
    st = client.get("/v1/simulators").json()
    carla = next(c for c in st["simulators"] if c["id"] == "carla")
    assert carla["live"]["queued"] == 1 and carla["live"]["ok"] is False  # no runner has called in


# ---------------------------------------------------------------- provenance in runs and capsules

def test_converted_capsules_record_the_adapter_of_each_side(tmp_path):
    for folder in convert_tree(ROOT / "fixtures" / "fidelity", tmp_path / "out", revision="t"):
        manifest = json.loads((folder / "manifest.json").read_text())
        assert manifest["adapters"]["local"]["simulator_id"] == "python" and manifest["adapters"]["sil"]["simulator_id"] == "python"


def test_runner_job_and_case_record_the_carla_adapter(client):
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "stack.py", "content": STACK_SRC}).json()
    got = client.post("/v1/runner/claim", json={"runner_id": "pc-1", "name": "사내 PC"}, headers=AUTH).json()["claimed"]
    sample = "cut_in_sil_carla_44136fa3"
    index = {i["id"]: i for i in json.loads((videos.SAMPLES / "index.json").read_text())["videos"]}
    run = json.loads((videos.SAMPLES / f"{sample}.run.json").read_text())
    run["handoff_rerun"] = {"capsule_key": None, "version": None, "code_sha": got["bundle"]["code_sha"]}
    run["handoff_video"] = {"meta": dict(index[sample]), "mp4_base64": base64.b64encode((videos.SAMPLES / index[sample]["file"]).read_bytes()).decode(),
                            "recording": run.pop("recording", None)}
    done = client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": run}, headers=AUTH).json()
    assert done["state"] == "done" and done["result"]["contact_s"] == 4.675 and done["result"]["verdict"] == "FAIL"
    assert done["adapter"]["simulator_id"] == "carla" and done["adapter"]["adapter_version"] == registry.get("carla").version
    case = client.post(f"/v1/carla/jobs/{job['id']}/case").json()
    client.post(f"/v1/capsules/{case['capsule_key']}/dispatch/send", json={"by": "정윤주"})  # 캡슐 동봉 → 전송 (the dev team gets it now)
    process_one(client.services)
    view = client.get(f"/v1/capsules/{case['capsule_key']}").json()
    assert view["adapters"]["sil"]["simulator_id"] == "carla" and view["adapters"]["sil"]["recorded"] is True
    assert view["adapters"]["local"]["simulator_id"] == "python"  # HANDOFF_SIM_BACKEND=python in the tests


def test_simulators_endpoint_is_read_only(client):
    assert client.get("/v1/simulators").status_code == 200
    assert client.get("/v1/simulators/veos").json()["connected"] is False
    assert client.get("/v1/simulators/nope").status_code == 404
    assert client.post("/v1/simulators", json={}).status_code == 405
