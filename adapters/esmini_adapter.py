"""esmini world for the cut-in: the storyboard drives the lead, we drive the ego.

The lead car changes into the ego lane 12 m ahead (done at t=9.7 s) and
brakes at 6 m/s^2. The ego car sits under esmini's ExternalController; its
longitudinal motion comes from Control's throttle/brake through
`apply(accel, dt)` and is written back to esmini every step.
"""

from __future__ import annotations

import ctypes
import tempfile
import time
from pathlib import Path

from autonomy.interfaces import WorldTruth
from sim_stack.esmini_aeb import (
    EGO_LANE, EGO_SPEED_MPS, SAME_LANE_T, VEHICLE_LENGTH, _load, _State, esmini_home, write_scenario,
)


class EsminiWorld:
    simulator = "esmini"

    def __init__(self, home=None, *, viewer: bool = False, scenario_dir: Path | None = None, realtime: bool = False):
        self.home = esmini_home(home)
        if self.home is None:
            raise FileNotFoundError("ESMINI_HOME이 없다")
        work = Path(scenario_dir) if scenario_dir else Path(tempfile.mkdtemp(prefix="esmini_world_"))
        self.xosc = write_scenario(work, self.home)
        self.lib = _load(self.home)
        self.lib.SE_AddPath(str(self.home / "resources" / "models").encode())
        self.lib.SE_SetLogFilePath(str(work / "esmini.log").encode())
        if viewer:
            self.lib.SE_SetWindowPosAndSize(60, 60, 1280, 720)
        else:
            self.lib.SE_SetOption(b"disable_stdout")
        if self.lib.SE_Init(str(self.xosc).encode(), 0, 1 if viewer else 0, 0, 0) != 0:
            raise RuntimeError(f"esmini가 {self.xosc}를 열지 못했다")
        self.viewer = viewer
        self.realtime = realtime or viewer
        self.ego_id = self.lib.SE_GetIdByName(b"Ego")
        self.lead_id = self.lib.SE_GetIdByName(b"Lead")
        self._ego, self._lead = _State(), _State()
        self.lib.SE_GetObjectState(self.ego_id, ctypes.byref(self._ego))
        self.ego_s, self.ego_v, self.ego_a = self._ego.s, EGO_SPEED_MPS, 0.0
        self.collided = False
        self._wall = time.perf_counter()

    def truth(self, t: float) -> WorldTruth:
        self.lib.SE_GetObjectState(self.lead_id, ctypes.byref(self._lead))
        in_lane = abs(self._lead.t - self._ego.t) < SAME_LANE_T
        if in_lane and self._lead.s - self.ego_s - VEHICLE_LENGTH <= 0:
            self.collided = True
        return WorldTruth(t, self.ego_s, self.ego_v, self.ego_a, self._lead.s, self._lead.speed, in_lane, VEHICLE_LENGTH)

    def apply(self, accel: float, dt: float) -> None:
        if self.collided:
            self.ego_v, self.ego_a = 0.0, 0.0
        else:
            v = max(0.0, self.ego_v + accel * dt)
            self.ego_a = (v - self.ego_v) / dt
            self.ego_v = v
            self.ego_s += v * dt
        self.lib.SE_ReportObjectRoadPos(self.ego_id, 0, EGO_LANE, 0.0, self.ego_s)
        self.lib.SE_ReportObjectSpeed(self.ego_id, self.ego_v)
        self.lib.SE_StepDT(dt)
        self.lib.SE_GetObjectState(self.ego_id, ctypes.byref(self._ego))
        if self.realtime:
            self._wall += dt
            time.sleep(max(0.0, self._wall - time.perf_counter()))

    def quit_requested(self) -> bool:
        return bool(self.viewer and self.lib.SE_GetQuitFlag())

    def hold(self, seconds: float = 3.0) -> None:
        end = time.perf_counter() + seconds
        while self.viewer and time.perf_counter() < end and not self.lib.SE_GetQuitFlag():
            self.lib.SE_StepDT(0.0)
            time.sleep(0.05)

    def close(self) -> None:
        self.lib.SE_Close()
