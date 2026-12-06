"""esmini adapter: esmini moves the lead car, the stack moves the ego car.

With `ESMINI_LIB_PATH` pointing at esminiLib (v3.12.x), the scenario's own
storyboard drives the lead car (`aeb_deceleration.xosc`: brake at $BrakeTime
with $LeadDecel). The ego car is under esmini's ExternalController: every
tick this adapter integrates the ego longitudinally from the applied
acceleration, reports the position and speed to esmini, advances esmini by
exactly `dt_s` (`SE_StepDT`, not the wall-clock `SE_Step`), and reads the
lead car's position and speed back with `SE_GetObjectState`. The gap the
stack sees and the collision the oracle judges therefore come from esmini.

Without the library the same 1D plant runs in Python and `detail` says so.
`SE_ScenarioObjectState` below follows esminiLib.hpp of v3.12.1; the fields
up to `speed` are what this adapter reads.
"""

from __future__ import annotations

import ctypes
import os
import shutil
from pathlib import Path

from adapters.base import SimulatorAdapter
from adapters.kinematics import DT_MS, KinematicState, step_kinematics
from adapters.scenario import DEFAULT_XOSC, ScenarioParams, parse_xosc


class SEScenarioObjectState(ctypes.Structure):
    _fields_ = [
        ("id", ctypes.c_int), ("model_id", ctypes.c_int), ("ctrl_type", ctypes.c_int),
        ("timestamp", ctypes.c_double), ("x", ctypes.c_double), ("y", ctypes.c_double), ("z", ctypes.c_double),
        ("h", ctypes.c_double), ("p", ctypes.c_double), ("r", ctypes.c_double),
        ("roadId", ctypes.c_uint32), ("junctionId", ctypes.c_uint32), ("t", ctypes.c_double),
        ("laneId", ctypes.c_int), ("laneOffset", ctypes.c_double), ("s", ctypes.c_double), ("speed", ctypes.c_double),
        ("centerOffsetX", ctypes.c_double), ("centerOffsetY", ctypes.c_double), ("centerOffsetZ", ctypes.c_double),
        ("width", ctypes.c_double), ("length", ctypes.c_double), ("height", ctypes.c_double),
        ("objectType", ctypes.c_int), ("objectCategory", ctypes.c_int),
        ("wheel_angle", ctypes.c_double), ("wheel_rot", ctypes.c_double), ("visibilityMask", ctypes.c_int),
    ]


def esmini_library_path() -> str | None:
    path = os.environ.get("ESMINI_LIB_PATH", "").strip()
    return path if path and Path(path).is_file() else None


def default_backend() -> str:
    """'esmini' when the library is configured, else the built-in plant."""
    return "esmini" if esmini_library_path() else "kinematic"


class EsminiAdapter(SimulatorAdapter):
    name = "esmini"

    def __init__(self, xosc_path: Path | None = None, params: ScenarioParams | None = None) -> None:
        self.xosc_path = Path(xosc_path) if xosc_path else DEFAULT_XOSC
        self.params = params if params is not None else parse_xosc(self.xosc_path)
        self.state = KinematicState(0, 0.0, self.params.ego_speed_mps, self.params.lead_gap_m, self.params.lead_speed_mps)
        self.lib = None
        self.detail = "esmini-kinematic-fallback"
        self.esmini_steps = 0
        self._ego_id = self._lead_id = -1
        self._ego_y = self._ego_h = 0.0
        self._bind_library()

    def _bind_library(self) -> None:
        lib_path = os.environ.get("ESMINI_LIB_PATH", "").strip()
        if not lib_path:
            return
        if not Path(lib_path).is_file():
            self.detail = f"esmini-kinematic-fallback (ESMINI_LIB_PATH missing: {lib_path})"
            return
        try:
            if os.name == "nt":
                os.add_dll_directory(str(Path(lib_path).parent))
            lib = ctypes.CDLL(lib_path)
            lib.SE_Init.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
            lib.SE_Init.restype = ctypes.c_int
            lib.SE_StepDT.argtypes = [ctypes.c_double]
            lib.SE_StepDT.restype = ctypes.c_int
            lib.SE_GetIdByName.argtypes = [ctypes.c_char_p]
            lib.SE_GetIdByName.restype = ctypes.c_int
            lib.SE_GetObjectState.argtypes = [ctypes.c_int, ctypes.POINTER(SEScenarioObjectState)]
            lib.SE_GetObjectState.restype = ctypes.c_int
            lib.SE_ReportObjectPosXYH.argtypes = [ctypes.c_int, ctypes.c_double, ctypes.c_double, ctypes.c_double]
            lib.SE_ReportObjectSpeed.argtypes = [ctypes.c_int, ctypes.c_double]
            lib.SE_SetOption.argtypes = [ctypes.c_char_p]
            lib.SE_SetLogFilePath.argtypes = [ctypes.c_char_p]
            lib.SE_Close.argtypes = []
            lib.SE_Close.restype = None
        except (OSError, AttributeError) as exc:
            self.detail = f"esmini-kinematic-fallback (library load failed: {exc})"
            return
        lib.SE_SetOption(b"disable_stdout")
        lib.SE_SetLogFilePath(b"")
        rc = lib.SE_Init(str(self.xosc_path).encode("utf-8"), 0, 0, 0, 0)
        if rc != 0:
            self.detail = f"esmini-kinematic-fallback (SE_Init returned {rc})"
            try:
                lib.SE_Close()
            except Exception:
                pass
            return
        self._ego_id = lib.SE_GetIdByName(b"Ego")
        self._lead_id = lib.SE_GetIdByName(b"Lead")
        if self._ego_id < 0 or self._lead_id < 0:
            self.detail = "esmini-kinematic-fallback (Ego/Lead not in scenario)"
            lib.SE_Close()
            return
        ego = self._read(lib, self._ego_id)
        self._ego_y, self._ego_h = ego.y, ego.h
        self.lib = lib
        self.detail = "esmini-lib (lead from storyboard, ego external)"

    @staticmethod
    def _read(lib, object_id: int) -> SEScenarioObjectState:
        obj = SEScenarioObjectState()
        lib.SE_GetObjectState(object_id, ctypes.byref(obj))
        return obj

    def _report_ego(self, x: float, v: float) -> None:
        self.lib.SE_ReportObjectPosXYH(self._ego_id, x, self._ego_y, self._ego_h)
        self.lib.SE_ReportObjectSpeed(self._ego_id, v)

    def reset(self, initial: KinematicState) -> KinematicState:
        if self.lib is None:
            self.state = KinematicState(initial.sim_ms, initial.ego_x, initial.ego_v, initial.lead_x, initial.lead_v)
            return self.state
        self._report_ego(initial.ego_x, initial.ego_v)
        lead = self._read(self.lib, self._lead_id)
        self.state = KinematicState(initial.sim_ms, initial.ego_x, initial.ego_v, lead.x, lead.speed)
        return self.state

    def step(self, ego_accel: float, dt_s: float) -> KinematicState:
        if self.lib is None:
            self.state = step_kinematics(
                self.state,
                ego_accel,
                lead_brake_time_s=self.params.lead_brake_time_s,
                lead_decel_mps2=self.params.lead_decel_mps2,
                dt_s=dt_s,
            )
            return self.state
        # Main thread only. This call does not join a perception process.
        a_ego = ego_accel if self.state.ego_v > 1e-9 else 0.0
        ego_x = self.state.ego_x + self.state.ego_v * dt_s + 0.5 * a_ego * dt_s * dt_s
        ego_v = max(0.0, self.state.ego_v + a_ego * dt_s)
        self._report_ego(ego_x, ego_v)
        self.lib.SE_StepDT(dt_s)
        self.esmini_steps += 1
        lead = self._read(self.lib, self._lead_id)
        self.state = KinematicState(self.state.sim_ms + DT_MS, ego_x, ego_v, lead.x, max(0.0, lead.speed))
        return self.state

    def close(self) -> None:
        if self.lib is not None:
            try:
                self.lib.SE_Close()
            except Exception:
                pass
            self.lib = None


def esmini_cli_available() -> str | None:
    explicit = os.environ.get("ESMINI_BIN", "").strip()
    if explicit and Path(explicit).is_file():
        return explicit
    return shutil.which("esmini")


class KinematicAdapter(SimulatorAdapter):
    """Same plant as the esmini fallback, without looking for a binary."""

    name = "kinematic"

    def __init__(self, params: ScenarioParams | None = None) -> None:
        self.params = params if params is not None else parse_xosc()
        self.state = KinematicState(0, 0.0, self.params.ego_speed_mps, self.params.lead_gap_m, self.params.lead_speed_mps)
        self.detail = "builtin-kinematic"

    def reset(self, initial: KinematicState) -> KinematicState:
        self.state = KinematicState(
            sim_ms=initial.sim_ms,
            ego_x=initial.ego_x,
            ego_v=initial.ego_v,
            lead_x=initial.lead_x,
            lead_v=initial.lead_v,
        )
        return self.state

    def step(self, ego_accel: float, dt_s: float) -> KinematicState:
        self.state = step_kinematics(
            self.state,
            ego_accel,
            lead_brake_time_s=self.params.lead_brake_time_s,
            lead_decel_mps2=self.params.lead_decel_mps2,
            dt_s=dt_s,
        )
        return self.state
