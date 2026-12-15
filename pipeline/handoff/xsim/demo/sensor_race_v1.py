"""정지 차량 앞 정지 컨트롤러 v1 — 개발팀 (전수빈)

앞 센서(전방 거리)가 BRAKE_RANGE_M 안에 차를 잡으면 바로 최대 제동을 건다.
센서 값은 "가장 최근에 들어온 값"을 그대로 읽는다(sensor.latest()). 로컬에서는 센서 값이
항상 이번 틱 것이라 문제가 없었다.

플랫폼 인터페이스: class Controller, step(obs) -> {"steer_rad", "accel"}
obs: frame(이번 틱 번호), speed, e_y, e_psi, sensor.latest() / sensor.for_frame(frame)
     센서 측정값: .frame(어느 틱 값인지), .distance(앞차까지 빈 거리 m, 없으면 None)
"""

BRAKE_RANGE_M = 16.0  # 이 거리 안에 차가 잡히면 제동
BRAKE_REQUEST_MPS2 = 9.0
K_Y, K_PSI = 0.08, 0.8  # 차로 유지


class Controller:
    def __init__(self):
        self.braking = False
        self.cruise = None

    def read_front(self, obs):
        return obs.sensor.latest()  # 가장 최근 값 (몇 번째 틱 값인지 확인하지 않음)

    def step(self, obs):
        if self.cruise is None:
            self.cruise = obs.speed
        m = self.read_front(obs)
        if not self.braking and m is not None and m.distance is not None and m.distance <= BRAKE_RANGE_M:
            self.braking = True
        steer = -K_Y * obs.e_y - K_PSI * obs.e_psi
        if self.braking:
            return {"steer_rad": steer, "accel": -BRAKE_REQUEST_MPS2}
        return {"steer_rad": steer, "accel": 0.5 * (self.cruise - obs.speed)}
