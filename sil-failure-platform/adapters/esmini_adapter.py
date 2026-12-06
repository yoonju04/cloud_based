"""esmini adapter: shared library, optional CLI binary, or built-in kinematics.

The closed-loop stack always integrates the 1D plant parsed from the same
OpenSCENARIO parameters. When `ESMINI_LIB_PATH` points at esminiLib, each
world tick also calls `SE_Step` so the esmini clock advances on the main
thread and never waits for perception. Object-state structs are not guessed:
a wrong ABI would fault the process, so positions stay on the tuned plant
and the detail string says the library clock was stepped beside it.
"""

from __future__ import annotations

import ctypes
import os
import shutil
from pathlib import Path

from adapters.base import SimulatorAdapter
from adapters.kinematics import KinematicState, step_kinematics
from adapters.scenario import DEFAULT_XOSC, ScenarioParams, parse_xosc


class EsminiAdapter(SimulatorAdapter):
    name = "esmini"

    def __init__(self, xosc_path: Path | None = None, params: ScenarioParams | None = None) -> None:
        self.xosc_path = Path(xosc_path) if xosc_path else DEFAULT_XOSC
        self.params = params if params is not None else parse_xosc(self.xosc_path)
        self.state = KinematicState(0, 0.0, self.params.ego_speed_mps, self.params.lead_gap_m, self.params.lead_speed_mps)
        self.lib = None
        self.detail = "esmini-kinematic-fallback"
        self.esmini_steps = 0
        self._bind_library()

    def _bind_library(self) -> None:
        lib_path = os.environ.get("ESMINI_LIB_PATH", "").strip()
        if not lib_path:
            return
        if not Path(lib_path).is_file():
            self.detail = f"esmini-kinematic-fallback (ESMINI_LIB_PATH missing: {lib_path})"
            return
        try:
            lib = ctypes.CDLL(lib_path)
            lib.SE_Init.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
            lib.SE_Init.restype = ctypes.c_int
            lib.SE_Step.argtypes = []
            lib.SE_Step.restype = ctypes.c_int
            lib.SE_GetSimulationTime.argtypes = []
            lib.SE_GetSimulationTime.restype = ctypes.c_float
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
        self.detail = "esmini-lib+kinematic-state"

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
        if self.lib is not None:
            # Main thread only. This call does not join a perception process.
            self.lib.SE_Step()
            self.esmini_steps += 1
        self.state = step_kinematics(
            self.state,
            ego_accel,
            lead_brake_time_s=self.params.lead_brake_time_s,
            lead_decel_mps2=self.params.lead_decel_mps2,
            dt_s=dt_s,
        )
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
