"""캡슐 동봉 → 전송 → 개발팀 (AI 분석 · 캡슐 실행), and the local side's video next to CARLA's.

A case the test team opens stays a draft capsule with them; the dev team sees it only after 전송.
"""

import base64

import pytest

from handoff import videos
from handoff.xsim import scenarios as S
from handoff.xsim.package import build_zip

from test_carla_jobs import AUTH, claim, client  # noqa: F401  (fixture)
from test_xsim_jobs import xsim_result
from pathlib import Path

DATA = Path(__file__).parent / "xsim_data"


def _failed_curve_job(client):
    blob = base64.b64encode(build_zip("curve_evasive", None, S.demo_source("curve_evasive", "v1"))).decode()
    job = client.post("/v1/handovers", json={"by": "전수빈", "run_id": "cut_in_carla_sil", "filename": "curve_evasive_v1.zip", "content": blob, "encoding": "base64"}).json()
    got = claim(client)
    done = client.post(f"/v1/runner/jobs/{job['id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"], DATA / "curve_evasive_v1_carla_run.json")},
                       headers=AUTH).json()
    return job, done


@pytest.mark.skipif(videos.ffmpeg() is None, reason="ffmpeg is needed to encode the local video")
def test_an_xsim_job_gets_the_local_video_next_to_the_carla_video(client):
    from handoff.workflow import process_one

    job, done = _failed_curve_job(client)
    lv = done["local_video"]
    assert lv and lv["url"] and lv["level"] == "local" and lv["source"] == "local_renderer" and lv["simulator"].startswith("python"), lv
    assert client.get(lv["url"]).content[4:8] == b"ftyp"
    assert client.post(f"/v1/carla/jobs/{job['id']}/local-video").json()["id"] == lv["id"]  # drawn once, found again
    key = client.post(f"/v1/carla/jobs/{job['id']}/case").json()["capsule_key"]
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})
    process_one(client.services)
    v1 = client.get(f"/v1/capsules/{key}/videos").json()["versions"]["v1"]
    assert v1["local_python"] and v1["local_python"]["id"] == lv["id"] and v1["sil_carla"]


def test_a_new_case_is_a_draft_capsule_until_the_test_team_sends_it(client):
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case?by=정윤주").json()["capsule_key"]
    process_one(client.services)
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["dispatch"]["state"] == "draft" and view["stage"]["state"] == "draft" and view["stage"]["turn"] == "test"
    listed = [c for c in client.get("/v1/capsules").json()["capsules"] if c["capsule_key"] == key][0]
    assert listed["dispatch"]["state"] == "draft"

    edited = client.patch(f"/v1/capsules/{key}/dispatch", json={"by": "정윤주", "notes": "곡선 진입 직후 바깥으로 밀림", "severity": "high",
                                                                  "exclude_files": ["telemetry/local.parquet", "manifest.json"], "evidence": {"local_video": False},
                                                                  "run": {"target": "both", "repeats": 2}})  # an old client may still send run settings: ignored
    assert edited.status_code == 200, edited.text
    d = edited.json()
    assert d["severity"] == "high" and d["exclude_files"] == ["telemetry/local.parquet"] and d["evidence"]["local_video"] is False
    assert "run" not in d and d["history"][-1]["by"] == "정윤주"
    assert client.patch(f"/v1/capsules/{key}/dispatch", json={"severity": "urgent"}).status_code == 422

    files = client.get(f"/v1/capsules/{key}/code").json()["files"]
    path = next(iter(files))
    early = client.post(f"/v1/capsules/{key}/versions", json={"by": "전수빈", "why": "x", "files": {path: files[path] + "\n# x\n"}})
    assert early.status_code == 409 and "전송" in early.json()["detail"]
    assert client.post(f"/v1/capsules/{key}/run", json={"by": "전수빈", "target": "local"}).status_code == 422

    sent = client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"}).json()
    assert sent["state"] == "sent" and sent["sent_by"] == "정윤주"
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["stage"]["turn"] == "dev" and view["flow"]["analyses"] and view["llm"]["provider"] == "mock" and view["llm"]["real"] is False
    assert any(e["step"] == "CapsuleSent" and e["capsule_key"] == key for e in client.get("/v1/events").json()["events"])
    assert client.patch(f"/v1/capsules/{key}/dispatch", json={"notes": "late"}).status_code == 422


def test_the_dev_team_runs_the_received_capsule_without_moving_the_case(client):
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case").json()["capsule_key"]
    client.patch(f"/v1/capsules/{key}/dispatch", json={"run": {"target": "both", "repeats": 2}})
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})
    process_one(client.services)
    out = client.post(f"/v1/capsules/{key}/run", json={"by": "전수빈", "target": "both"})
    assert out.status_code == 200, out.text
    runs = out.json()["runs"]
    carla = next(r for r in runs if r["target"] == "carla")
    local = next(r for r in runs if r["target"] == "local")
    assert local["state"] == "done" and local["verdict"] in ("PASS", "FAIL") and local["simulator"].startswith("python")
    got = claim(client)
    assert got["job"]["id"] == carla["job_id"] and got["job"]["origin"] == "capsule_run" and got["bundle"]["repeats"] == 1
    done = client.post(f"/v1/runner/jobs/{carla['job_id']}/result", json={"runner_id": "pc-1", "run": xsim_result(got["bundle"], DATA / "curve_evasive_v1_carla_run.json")},
                       headers=AUTH).json()
    assert done["state"] == "done" and "캡슐 실행" in (done["case_note"] or "")
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["flow"]["state"] == "dev_fix" and len(view["dispatch"]["runs"]) == 2

def _skills(client, key):
    return [t.get("skill") or (t.get("metadata") or {}).get("skill") for t in client.get(f"/v1/capsules/{key}/a2a/tasks").json().get("tasks", [])]


def test_a_case_reopened_by_another_run_or_without_a_dispatch_never_reaches_the_dev_team_before_send(client):
    """The live bug: the same failure run again maps to the same case key; that older case had no dispatch row and counted as sent."""
    from handoff.db import CaseDispatchRecord
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case?by=정윤주").json()["capsule_key"]
    process_one(client.services)
    assert "request_evidence" not in str(_skills(client, key))  # the dev agent does not act on a draft
    session = client.services.sessions()
    try:  # as if the case was made before bundling existed
        session.delete(session.get(CaseDispatchRecord, key))
        session.commit()
    finally:
        session.close()
    listed = [c for c in client.get("/v1/capsules").json()["capsules"] if c["capsule_key"] == key][0]
    assert listed["dispatch"]["state"] == "draft"  # no row is a draft, not "sent"
    assert client.post(f"/v1/capsules/{key}/run", json={"by": "전수빈", "target": "local"}).status_code == 422

    again, _ = _failed_curve_job(client)  # the same failure, uploaded again
    reopened = client.post(f"/v1/carla/jobs/{again['id']}/case?by=정윤주").json()
    assert reopened["capsule_key"] == key and reopened["status"] != "queued"
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["dispatch"]["state"] == "draft" and view["stage"]["turn"] == "test"
    assert not any(e["step"] == "CapsuleSent" and e["capsule_key"] == key for e in client.get("/v1/events").json()["events"])
    assert client.post(f"/v1/carla/jobs/{again['id']}/case").json()["capsule_key"] == key  # opening it from the job again keeps the draft
    assert client.get(f"/v1/capsules/{key}").json()["dispatch"]["state"] == "draft"

    assert client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"}).json()["state"] == "sent"
    assert client.get(f"/v1/capsules/{key}").json()["stage"]["turn"] == "dev"
    assert "request_evidence" in str(_skills(client, key))  # now the dev agent asks for the evidence

def _finish_point(client, job_id, value, run_file="curve_evasive_v1_carla_run.json"):
    """What the PC runner posts for one point: the stored real CARLA run, re-tagged to this job's value and code."""
    import json as _json

    from test_carla_jobs import AUTH as _A  # noqa: F401

    job = client.get(f"/v1/carla/jobs/{job_id}").json()
    run = xsim_result({"capsule_key": job["capsule_key"], "version": job["version"], "code_sha": job["code_sha"], "parameter_value": job["value"]}, DATA / run_file)
    run["value"] = job["value"]
    run["handoff_video"]["meta"]["value"] = job["value"]
    return client.post(f"/v1/runner/jobs/{job_id}/result", json={"runner_id": "pc-1", "run": run}, headers=AUTH).json()


def test_a_boundary_search_queues_one_carla_job_per_value_and_marks_where_the_verdict_flips(client):
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case?by=정윤주").json()["capsule_key"]
    process_one(client.services)
    params = client.get(f"/v1/capsules/{key}/sweeps/parameters").json()
    assert params["mode"] == "carla" and params["parameters"][0]["value"] == 80.0 and params["default_points"] == 5
    name = params["parameters"][0]["name"]
    bad = [dict(parameter="nope", start=60, end=90, steps=5), dict(parameter=name, start=90, end=60, steps=5), dict(parameter=name, start=60, end=90, steps=2),
           dict(parameter=name, start=60, end=90, steps=40)]
    assert all(client.post(f"/v1/capsules/{key}/sweeps", json=b).status_code == 422 for b in bad)

    made = client.post(f"/v1/capsules/{key}/sweeps", json={"by": "정윤주", "parameter": name, "start": 60, "end": 100, "steps": 5})
    assert made.status_code == 200, made.text
    sw = made.json()
    assert [p["value"] for p in sw["points"]] == [60.0, 70.0, 80.0, 90.0, 100.0] and sw["mode"] == "carla" and not sw["done"] and sw["finished"] == 0
    assert all(p["state"] == "queued" and p["passed"] is None for p in sw["points"])
    assert client.post(f"/v1/capsules/{key}/sweeps", json={"parameter": name, "start": 60, "end": 100, "steps": 5}).status_code == 422  # one at a time

    for _ in range(5):  # the runner takes the jobs one by one; the real results come back point by point
        got = claim(client)
        assert got["job"]["origin"] == "sweep" and got["bundle"]["repeats"] == 1 and got["bundle"]["parameter_value"] in sw_values(sw)
        pv = got["bundle"]["parameter_value"]  # stored real CARLA runs stand in for the PC: the fixed code passes below 80 km/h, v1 fails from there
        _finish_point(client, got["job"]["id"], pv, "curve_evasive_fix_carla_run.json" if pv < 80 else "curve_evasive_v1_carla_run.json")
        mid = client.get(f"/v1/capsules/{key}/sweeps").json()["sweeps"][0]
        assert mid["finished"] >= 1
    final = client.get(f"/v1/capsules/{key}/sweeps").json()["sweeps"][0]
    assert final["done"] and final["judged"] == 5 and all(p["verdict"] in ("PASS", "FAIL") and p["min_gap_m"] is not None for p in final["points"])
    assert [p["verdict"] for p in final["points"]] == ["PASS", "PASS", "FAIL", "FAIL", "FAIL"]
    assert final["boundary"] == [{"from": 70.0, "to": 80.0, "from_passed": True, "to_passed": False, "unjudged_between": 0}]
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["flow"]["state"] == "dev_fix" and view["dispatch"]["state"] == "draft"  # the sweep never moves the case

    sent = client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"}).json()
    assert sent["sweeps"] and sent["sweeps"][0]["id"] == sw["id"]  # it travels with the capsule
    assert client.get(f"/v1/capsules/{key}/sweeps").json()["sweeps"][0]["id"] == sw["id"]
    assert client.post(f"/v1/capsules/{key}/sweeps", json={"parameter": name, "start": 60, "end": 100, "steps": 5}).status_code == 422  # after 전송 no new sweep


def sw_values(sw):
    return [p["value"] for p in sw["points"]]


def test_boundary_is_the_interval_between_neighbouring_points_whose_verdict_differs():
    from handoff.workflow import boundary_of, judge

    pts = [{"value": v, "passed": p} for v, p in [(60, True), (70, True), (80, False), (90, False), (100, None)]]
    assert boundary_of(pts) == [{"from": 70, "to": 80, "from_passed": True, "to_passed": False, "unjudged_between": 0}]
    assert boundary_of([{"value": 1, "passed": False}, {"value": 2, "passed": False}]) == []
    gap = [{"value": 1, "passed": True}, {"value": 2, "passed": None}, {"value": 3, "passed": False}]
    assert boundary_of(gap)[0]["unjudged_between"] == 1  # a point that did not run is not guessed
    assert judge({"verdict": "PASS", "phantom_brake": False})["passed"] is True and judge({"verdict": "PASS", "phantom_brake": True})["passed"] is False
    assert judge({"verdict": "FAIL"})["passed"] is False and judge(None) is None and judge({"verdict": None}) is None


def test_deleting_a_draft_sweep_cancels_points_the_runner_has_not_taken(client):
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case").json()["capsule_key"]
    process_one(client.services)
    name = client.get(f"/v1/capsules/{key}/sweeps/parameters").json()["parameters"][0]["name"]
    sw = client.post(f"/v1/capsules/{key}/sweeps", json={"parameter": name, "start": 70, "end": 90, "steps": 3}).json()
    gone = client.delete(f"/v1/capsules/{key}/sweeps/{sw['id']}").json()
    assert gone["sweeps"] == []
    assert client.post("/v1/runner/claim", json={"runner_id": "pc-1"}, headers=AUTH).json()["claimed"] is None  # nothing left for the runner
    assert client.get(f"/v1/carla/jobs/{sw['points'][0]['job_id']}").json()["state"] == "failed"


def test_every_carla_job_of_a_zip_case_carries_the_zips_controller_that_the_runner_accepts(client):
    """The live bug: sweep / capsule jobs of a case handed over as a zip had no controller in their bundle (v1 has no files of its own),
    so carla_run refused them. Goes through the real job-creation and claim path and checks what carla_run itself checks."""
    from handoff.workflow import process_one
    from handoff.xsim import service as xsim
    from handoff.xsim.carla_run import controller_source

    scene, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{scene['id']}/case?by=정윤주").json()["capsule_key"]
    process_one(client.services)
    handed = S.demo_source("curve_evasive", "v1")
    scene_sha = client.get(f"/v1/carla/jobs/{scene['id']}").json()["code_sha"]
    name = client.get(f"/v1/capsules/{key}/sweeps/parameters").json()["parameters"][0]["name"]

    def check(got, origin):
        assert got["job"]["origin"] == origin
        assert controller_source(got["bundle"]) == handed  # what carla_run.record() reads first; raises unless exactly one file
        assert list(got["bundle"]["overrides"]) == [xsim.path_of("curve_evasive")] and got["bundle"]["code_sha"] == scene_sha

    client.post(f"/v1/capsules/{key}/sweeps", json={"parameter": name, "start": 60, "end": 100, "steps": 3})
    for _ in range(3):
        got = claim(client)
        check(got, "sweep")
        assert got["bundle"]["parameter_value"] in (60.0, 80.0, 100.0) and got["bundle"]["repeats"] == 1
        client.post(f"/v1/runner/jobs/{got['job']['id']}/fail", json={"runner_id": "pc-1", "message": "test"}, headers=AUTH)
    client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})
    client.post(f"/v1/capsules/{key}/run", json={"by": "전수빈", "target": "carla"})
    got = claim(client)
    check(got, "capsule_run")
    assert got["bundle"]["repeats"] == 1


def test_boundary_search_jobs_stay_out_of_the_main_job_list_but_can_be_listed_apart(client):
    from handoff.workflow import process_one

    scene, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{scene['id']}/case").json()["capsule_key"]
    process_one(client.services)
    name = client.get(f"/v1/capsules/{key}/sweeps/parameters").json()["parameters"][0]["name"]
    sw = client.post(f"/v1/capsules/{key}/sweeps", json={"parameter": name, "start": 60, "end": 100, "steps": 3}).json()
    main = client.get("/v1/carla/status").json()
    assert main["jobs"] and all(j["origin"] != "sweep" for j in main["jobs"])
    assert all(j["origin"] != "sweep" for j in client.get(f"/v1/carla/status?capsule_key={key}").json()["jobs"])
    apart = client.get(f"/v1/carla/status?origin=sweep&capsule_key={key}").json()["jobs"]
    assert sorted(j["id"] for j in apart) == sorted(p["job_id"] for p in sw["points"])
    assert client.get(f"/v1/carla/jobs/{sw['points'][0]['job_id']}").status_code == 200  # still reachable by id (the sweep table links to it)


def test_failure_verdict_and_defect_report_are_prefilled_from_real_data_saved_and_sent_with_the_capsule(client):
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case?by=정윤주").json()["capsule_key"]
    process_one(client.services)
    pre = client.get(f"/v1/capsules/{key}/report-prefill").json()
    cap = client.get(f"/v1/capsules/{key}").json()
    sil, local = cap["result"]["sil"], cap["result"]["local"]
    assert str(sil["contact_s"]) in pre["actual"] and str(sil["min_gap_m"]) in pre["actual"] and "FAIL" in pre["actual"]  # numbers of the stored run, nothing else
    assert pre["repro"]["seed"] == "0" and pre["repro"]["version"] == "v1" and "curve_evasive" in pre["repro"]["scenario"] and pre["repro"]["simulator"] == sil["simulator"]
    assert pre["frequency"] == "" and pre["auto"]["frequency"] is False and pre["auto"]["actual"] is True and pre["auto"]["repro"]["seed"] is True
    view = client.get(f"/v1/capsules/{key}").json()
    assert view["dispatch"].get("triage") is None and view["dispatch"].get("report") is None  # nothing is stored until the engineer saves

    bad = client.patch(f"/v1/capsules/{key}/dispatch", json={"triage": {"verdict": "who_knows"}})
    assert bad.status_code == 422
    assert client.patch(f"/v1/capsules/{key}/dispatch", json={"report": {"title": "x" * 500}}).status_code == 422

    report = {**{k: pre[k] for k in ("title", "expected", "actual", "frequency", "repro")}, "auto": pre["auto"]}
    report["expected"] = "정지 차량 앞에서 멈춰야 해요"  # edited by the engineer
    report["auto"] = {**report["auto"], "expected": False}
    saved = client.patch(f"/v1/capsules/{key}/dispatch", json={"by": "정윤주", "notes": "곡선 진입 직후", "triage": {"verdict": "product_defect", "reason": "로컬은 통과, CARLA만 충돌"}, "report": report})
    assert saved.status_code == 200, saved.text
    d = saved.json()
    assert d["triage"] == {"verdict": "product_defect", "reason": "로컬은 통과, CARLA만 충돌"} and d["report"]["expected"] == "정지 차량 앞에서 멈춰야 해요"
    assert d["report"]["auto"]["expected"] is False and d["report"]["auto"]["actual"] is True and any("실패 판정" in h["what"] for h in d["history"])
    listed = [c for c in client.get("/v1/capsules").json()["capsules"] if c["capsule_key"] == key][0]
    assert listed["dispatch"]["state"] == "draft" and listed["dispatch"]["triage"] == "product_defect"

    sent = client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"}).json()
    assert sent["state"] == "sent" and sent["triage"]["verdict"] == "product_defect" and sent["report"]["title"] == report["title"]
    assert client.get(f"/v1/capsules/{key}").json()["dispatch"]["report"]["actual"] == pre["actual"]
    assert client.patch(f"/v1/capsules/{key}/dispatch", json={"triage": {"verdict": "undecided"}}).status_code == 422  # locked after 전송
    ev = [e for e in client.get("/v1/events").json()["events"] if e["step"] == "CapsuleSent" and e["capsule_key"] == key]
    assert ev


def test_a_capsule_saved_before_the_report_existed_still_loads_and_sends(client):
    from handoff.db import CaseDispatchRecord
    from handoff.workflow import process_one

    job, _ = _failed_curve_job(client)
    key = client.post(f"/v1/carla/jobs/{job['id']}/case").json()["capsule_key"]
    process_one(client.services)
    session = client.services.sessions()
    try:  # an older row: no triage, no report, and the run settings that were dropped
        row = session.get(CaseDispatchRecord, key)
        data = {k: v for k, v in row.data.items() if k not in ("triage", "report")}
        data["run"] = {"target": "both", "repeats": 4}
        row.data = data
        session.commit()
    finally:
        session.close()
    assert client.get(f"/v1/capsules/{key}").json()["dispatch"]["state"] == "draft"
    sent = client.post(f"/v1/capsules/{key}/dispatch/send", json={"by": "정윤주"})
    assert sent.status_code == 200 and sent.json().get("triage") is None
    out = client.post(f"/v1/capsules/{key}/run", json={"by": "전수빈", "target": "carla"})
    assert out.status_code == 200
    assert claim(client)["bundle"]["repeats"] == 1  # the old repeats setting is ignored
