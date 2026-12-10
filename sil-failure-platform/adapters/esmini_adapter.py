"""esmini adapter: shared library closed loop, or built-in kinematics.

When `ESMINI_LIB_PATH` loads, each world tick reports the ego pose with
`SE_ReportObjectRoadPos`, advances esmini with `SE_StepDT`, and reads the lead
with `SE_GetObjectState`. The storyboard then actually moves the lead. The
struct layout is esmini 3.12.1 (`SE_ScenarioObjectState` as used by
`sim_stack/esmini_aeb.py`). If the library, the object ids, or the lead sample
cannot be used, the tick stays on the 1D plant parsed from the same `.xosc`.
The call never waits for perception.
"""

from __future__ import annotations

import ctypes
import math
import os
import shutil
import sys
from pathlib import Path

from adapters.base import SimulatorAdapter
from adapters.kinematics import KinematicState, step_kinematics
from adapters.scenario import DEFAULT_XOSC, ScenarioParams, parse_xosc


class EsminiObjectState(ctypes.Structure):
    """esmini 3.12.1 SE_ScenarioObjectState. Field order matches esminiLib.hpp."""

    _fields_ = [
        ("id", ctypes.c_int),
        ("model_id", ctypes.c_int),
        ("ctrl_type", ctypes.c_int),
        ("timestamp", ctypes.c_double),
        ("x", ctypes.c_double),
        ("y", ctypes.c_double),
        ("z", ctypes.c_double),
        ("h", ctypes.c_double),
        ("p", ctypes.c_double),
        ("r", ctypes.c_double),
        ("roadId", ctypes.c_uint32),
        ("junctionId", ctypes.c_uint32),
        ("t", ctypes.c_double),
        ("laneId", ctypes.c_int),
        ("laneOffset", ctypes.c_double),
        ("s", ctypes.c_double),
        ("speed", ctypes.c_double),
        ("centerOffsetX", ctypes.c_double),
        ("centerOffsetY", ctypes.c_double),
        ("centerOffsetZ", ctypes.c_double),
        ("width", ctypes.c_double),
        ("length", ctypes.c_double),
        ("height", ctypes.c_double),
        ("objectType", ctypes.c_int),
        ("objectCategory", ctypes.c_int),
        ("wheel_angle", ctypes.c_double),
        ("wheel_rot", ctypes.c_double),
        ("visibilityMask", ctypes.c_int),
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
        self._ego_id = -1
        self._lead_id = -1
        self._road_id = 1
        self._lane_id = -1
        self._use_esmini_lead: bool | None = None
        self._bind_library()

    def _bind_library(self) -> None:
        lib_path = os.environ.get("ESMINI_LIB_PATH", "").strip()
        if not lib_path:
            return
        if not Path(lib_path).is_file():
            self.detail = f"esmini-kinematic-fallback (ESMINI_LIB_PATH missing: {lib_path})"
            return
        if sys.platform == "win32" and hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(Path(lib_path).resolve().parent))
        try:
            lib = ctypes.CDLL(lib_path)
            lib.SE_Init.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
            lib.SE_Init.restype = ctypes.c_int
            lib.SE_StepDT.argtypes = [ctypes.c_double]
            lib.SE_StepDT.restype = ctypes.c_int
            lib.SE_GetIdByName.argtypes = [ctypes.c_char_p]
            lib.SE_GetIdByName.restype = ctypes.c_int
            lib.SE_GetObjectState.argtypes = [ctypes.c_int, ctypes.POINTER(EsminiObjectState)]
            lib.SE_GetObjectState.restype = ctypes.c_int
            lib.SE_ReportObjectRoadPos.argtypes = [
                ctypes.c_int,
                ctypes.c_uint32,
                ctypes.c_int,
                ctypes.c_double,
                ctypes.c_double,
            ]
            lib.SE_ReportObjectRoadPos.restype = ctypes.c_int
            lib.SE_ReportObjectSpeed.argtypes = [ctypes.c_int, ctypes.c_double]
            lib.SE_ReportObjectSpeed.restype = ctypes.c_int
            lib.SE_Close.argtypes = []
            lib.SE_Close.restype = None
        except (OSError, AttributeError) as exc:
            self.detail = f"esmini-kinematic-fallback (library load failed: {exc})"
            return
        rc = lib.SE_Init(str(self.xosc_path).encode("utf-8"), 0, 0, 0, 0)
        if rc != 0:
            self.detail = f"esmini-kinematic-fallback (SE_Init returned {rc})"
            try:
                lib.SE_Close()
            except Exception:
                pass
            return
        self.lib = lib
        self._ego_id = int(lib.SE_GetIdByName(b"Ego"))
        self._lead_id = int(lib.SE_GetIdByName(b"Lead"))
        if self._ego_id < 0 or self._lead_id < 0:
            self.detail = "esmini-lib+kinematic-state"
            return
        placed = self._read_object(self._ego_id)
        if placed is not None:
            self._road_id = int(placed.roadId)
            self._lane_id = int(placed.laneId)
        self.detail = "esmini-closed-loop"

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
        # Ego always follows the commanded acceleration. esmini, when present,
        # is told that pose and then advances the lead via the storyboard.
        self.state = step_kinematics(
            self.state,
            ego_accel,
            lead_brake_time_s=self.params.lead_brake_time_s,
            lead_decel_mps2=self.params.lead_decel_mps2,
            dt_s=dt_s,
        )
        if self.lib is not None:
            # Main thread only. This call does not join a perception process.
            if self._ego_id >= 0:
                self.lib.SE_ReportObjectRoadPos(
                    self._ego_id,
                    ctypes.c_uint32(self._road_id),
                    self._lane_id,
                    0.0,
                    float(self.state.ego_x),
                )
                self.lib.SE_ReportObjectSpeed(self._ego_id, float(self.state.ego_v))
            self.lib.SE_StepDT(float(dt_s))
            self.esmini_steps += 1
            self._apply_esmini_lead()
        return self.state

    def _read_object(self, object_id: int) -> EsminiObjectState | None:
        if self.lib is None or object_id < 0:
            return None
        probed = EsminiObjectState()
        rc = self.lib.SE_GetObjectState(object_id, ctypes.byref(probed))
        if rc != 0:
            return None
        return probed

    def _apply_esmini_lead(self) -> None:
        if self._use_esmini_lead is False or self._lead_id < 0:
            return
        lead = self._read_object(self._lead_id)
        usable = lead is not None and _lead_sample_usable(lead)
        if self._use_esmini_lead is None:
            self._use_esmini_lead = usable
            if not usable:
                self.detail = "esmini-lib+kinematic-state"
                return
            self.detail = "esmini-closed-loop"
        if usable and lead is not None:
            self.state.lead_x = float(lead.s)
            self.state.lead_v = max(0.0, float(lead.speed))

    def close(self) -> None:
        if self.lib is not None:
            try:
                self.lib.SE_Close()
            except Exception:
                pass
            self.lib = None


def _lead_sample_usable(lead: EsminiObjectState) -> bool:
    along = float(lead.s)
    speed = float(lead.speed)
    if not math.isfinite(along) or not math.isfinite(speed):
        return False
    # The straight-road scenario places the lead tens of metres ahead.
    # A zero or huge s means the road position was not resolved.
    return 5.0 <= along <= 5000.0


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
