"""esmini as the local host of the cross-simulator scenarios: esmini loads the road (OpenDRIVE) and the stopped car
(OpenSCENARIO); the ego's motion comes from the Python vehicle model and is reported to esmini every step.
Needs ESMINI_LIB_PATH (esminiLib.dll / libesminiLib.so, esmini v3.12.1). Raises instead of falling back,
so a result is never labelled esmini when esmini did not run.
"""

from __future__ import annotations

import ctypes
import math
import os
import tempfile
from pathlib import Path

from handoff.xsim.common import DT_S, Road
from handoff.xsim.scenarios import XScenario


def esmini_state_type():
    """The platform's SE_ScenarioObjectState mirror (sil-failure-platform/adapters/esmini_adapter.py), read-only use."""
    try:
        from handoff.xsim._esmini_state import EsminiObjectState  # inside a local package
        return EsminiObjectState
    except ImportError:
        pass
    try:
        from adapters.esmini_adapter import EsminiObjectState  # type: ignore
        return EsminiObjectState
    except ImportError:
        import sys

        from handoff import sandbox

        if str(sandbox.PLATFORM) not in sys.path:
            sys.path.insert(0, str(sandbox.PLATFORM))
        from adapters.esmini_adapter import EsminiObjectState  # type: ignore
        return EsminiObjectState


class EsminiHost:
    def __init__(self, sc: XScenario, road: Road, *, viewer: bool = False, folder: Path | None = None) -> None:
        from handoff.xsim.opendrive import write

        path = os.environ.get("ESMINI_LIB_PATH", "").strip()
        if not path or not Path(path).is_file():
            raise FileNotFoundError("ESMINI_LIB_PATH must point at esminiLib (bin/esminiLib.dll or bin/libesminiLib.so of esmini v3.12.1)")
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(Path(path).resolve().parent))
        lib = ctypes.CDLL(path)
        d, i = ctypes.c_double, ctypes.c_int
        lib.SE_Init.argtypes = [ctypes.c_char_p, i, i, i, i]
        lib.SE_StepDT.argtypes = [d]
        lib.SE_GetIdByName.argtypes = [ctypes.c_char_p]
        self._State = esmini_state_type()
        lib.SE_GetObjectState.argtypes = [i, ctypes.POINTER(self._State)]
        lib.SE_ReportObjectPosXYH.argtypes = [i, d, d, d]
        lib.SE_ReportObjectSpeed.argtypes = [i, d]
        lib.SE_SetLogFilePath.argtypes = [ctypes.c_char_p]
        lib.SE_SetOption.argtypes = [ctypes.c_char_p]
        lib.SE_SetLogFilePath(b"")
        lib.SE_SetOption(b"disable_stdout")
        self._tmp = None
        if folder is None:
            self._tmp = tempfile.TemporaryDirectory(prefix="xsim-esmini-")
            folder = Path(self._tmp.name)
        self.file = write(sc, folder)
        if lib.SE_Init(str(self.file).encode(), 0, 1 if viewer else 0, 0, 0) != 0:
            raise RuntimeError(f"esmini could not open {self.file}")
        self.lib, self.road, self.viewer = lib, road, viewer
        self.ego_id, self.ob_id = lib.SE_GetIdByName(b"Ego"), lib.SE_GetIdByName(b"Stopped")
        self.version = "esmini (esminiLib)"

    def _state(self, oid: int):
        st = self._State()
        if self.lib.SE_GetObjectState(oid, ctypes.byref(st)) != 0:
            raise RuntimeError("esmini object missing")
        return st

    def obstacle_s(self) -> float:
        st = self._state(self.ob_id)
        return float(st.s)

    def report(self, s: float, e_y: float, e_psi: float, speed: float) -> None:
        x, y, h = self.road.pose(s, e_y)
        self.lib.SE_ReportObjectPosXYH(self.ego_id, x, y, h + e_psi)
        self.lib.SE_ReportObjectSpeed(self.ego_id, speed)
        self.lib.SE_StepDT(DT_S)

    def place_obstacle(self, s: float) -> None:
        x, y, h = self.road.pose(s, 0.0)
        self.lib.SE_ReportObjectPosXYH(self.ob_id, x, y, h)

    def ego_s(self) -> float:
        return float(self._state(self.ego_id).s)

    def close(self) -> None:
        try:
            self.lib.SE_Close()
        finally:
            if self._tmp is not None:
                self._tmp.cleanup()
