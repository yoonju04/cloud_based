"""Cross-simulator scenarios (handoff.xsim): local PASS, CARLA-condition replay FAIL, fix PASS in both.

The capsules in handoff/xsim/fixtures were derived from real CARLA 0.9.16 runs (Town04_Opt, 2026-12-14)
by handoff.xsim.package.make_capsule; these tests run the Python backend (no esmini, no CARLA).
"""

import io
import json
import zipfile
from pathlib import Path

import pytest

from handoff.xsim import scenarios as S
from handoff.xsim.package import build_zip

FIX = Path(S.__file__).resolve().parent / "fixtures"


def cap(key):
    return json.loads((FIX / f"{key}_capsule.json").read_text(encoding="utf-8"))


def carla_condition(key, src):
    c = cap(key)
    if key == "curve_evasive":
        return S.run_local(key, None, src, backend="python", ego_model="dynamic", vehicle=c["vehicle"])
    r = c["race"]
    return S.run_local(key, None, src, backend="python", longitudinal=r["longitudinal"], track=r["track"], gap0_m=r["gap0_m"], lags=r["sensor_lags"])


@pytest.mark.parametrize("key", ["curve_evasive", "sensor_race"])
def test_v1_passes_locally_and_fails_under_recorded_carla_conditions(key):
    v1 = S.demo_source(key, "v1")
    assert S.run_local(key, None, v1, backend="python")["verdict"] == "PASS"
    assert carla_condition(key, v1)["verdict"] == "FAIL"


@pytest.mark.parametrize("key", ["curve_evasive", "sensor_race"])
def test_fix_passes_both(key):
    fix = S.demo_source(key, "fix")
    assert S.run_local(key, None, fix, backend="python")["verdict"] == "PASS"
    assert carla_condition(key, fix)["verdict"] == "PASS"


def test_capsules_come_from_carla_runs():
    c = cap("curve_evasive")
    assert c["carla"]["verdict"] == "FAIL" and str(c["carla"]["simulator"]).startswith("carla")
    assert c["fit"]["rms_after"] < c["fit"]["rms_before"]
    r = cap("sensor_race")["race"]
    assert r["carla"]["stale_reads"] > 0 and any(r["sensor_lags"])


@pytest.mark.parametrize("key", ["curve_evasive", "sensor_race"])
def test_zip_layout(key):
    for capsule in (None, cap(key)):
        names = zipfile.ZipFile(io.BytesIO(build_zip(key, None, S.demo_source(key, "v1"), capsule=capsule))).namelist()
        root = names[0].split("/")[0]
        for f in ("controller.py", "run_local.py", "run_windows.ps1", "run.sh", "README.md", f"scenario/{key}.xosc", f"scenario/{key}.xodr",
                  "handoff/xsim/scenarios.py", "handoff/xsim/_esmini_state.py"):
            assert f"{root}/{f}" in names
        assert (f"{root}/capsule.json" in names) == (capsule is not None)
