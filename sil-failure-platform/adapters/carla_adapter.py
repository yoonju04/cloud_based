"""CARLA synchronous adapter.

With a server: `world.apply_settings(synchronous_mode=True, fixed_delta_seconds=0.025)`.
Only the main sim thread calls `world.tick()`. The call does not join perception.

Without the `carla` package this raises ImportError naming the Windows egg path,
unless `allow_mock=True`, which counts ticks and integrates the kinematic plant
so the runtime loop can be exercised without a GPU.
"""

from __future__ import annotations

from adapters.base import SimulatorAdapter
from adapters.esmini_adapter import KinematicAdapter
from adapters.kinematics import KinematicState
from adapters.scenario import ScenarioParams

CARLA_IMPORT_HELP = (
    "carla Python API is not installed. On the teammate PC, add the CARLA 0.9.15 "
    "egg to PYTHONPATH (Windows: "
    r"C:\Users\omen\CARLA_0.9.15\PythonAPI\carla\dist\carla-0.9.15-py3.x-win-amd64.egg"
    ") and start CarlaUE4.exe before this process. "
    "Or rerun with --backend kinematic or --backend esmini."
)


class CarlaAdapter(SimulatorAdapter):
    name = "carla"

    def __init__(
        self,
        *,
        host: str = "localhost",
        port: int = 2000,
        fixed_delta_s: float = 0.025,
        allow_mock: bool = False,
        params: ScenarioParams | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.fixed_delta_s = fixed_delta_s
        self.allow_mock = allow_mock
        self.params = params
        self.tick_count = 0
        self.detail = "carla-unconnected"
        self._world = None
        self._client = None
        self._mock = False
        self._kinematic = KinematicAdapter(params)
        self._connected = False

    def connect(self) -> None:
        try:
            import carla  # type: ignore
        except ImportError as exc:
            if not self.allow_mock:
                raise ImportError(CARLA_IMPORT_HELP) from exc
            self._mock = True
            self._connected = True
            self.detail = "carla-mock-kinematic"
            self._kinematic.reset(self._kinematic.state)
            return

        client = carla.Client(self.host, self.port)
        client.set_timeout(5.0)
        world = client.get_world()
        settings = world.get_settings()
        settings.synchronous_mode = True
        settings.fixed_delta_seconds = self.fixed_delta_s
        world.apply_settings(settings)
        self._client = client
        self._world = world
        self._connected = True
        self.detail = f"carla-sync@{self.host}:{self.port}"

    def reset(self, initial: KinematicState) -> KinematicState:
        if not self._connected:
            self.connect()
        return self._kinematic.reset(initial)

    def step(self, ego_accel: float, dt_s: float) -> KinematicState:
        if not self._connected:
            self.connect()
        if self._world is not None:
            # Synchronous tick on the main thread. Perception is not joined here.
            self._world.tick()
        self.tick_count += 1
        # Actor readout is intentionally not required for the kinematic contract.
        # A live server still receives the tick; the longitudinal plant below is
        # what the autonomy loop consumes when actors are not bound.
        return self._kinematic.step(ego_accel, dt_s)

    def close(self) -> None:
        if self._world is not None:
            try:
                settings = self._world.get_settings()
                settings.synchronous_mode = False
                self._world.apply_settings(settings)
            except Exception:
                pass
        self._world = None
        self._client = None
        self._connected = False
