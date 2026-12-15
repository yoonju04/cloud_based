"""정지 차량 앞 정지 컨트롤러 v2 (수정판) — 개발팀 (전수빈)

v1 → v2: (1) 센서 값을 이번 틱 번호(obs.frame)와 맞춰 읽는다(sensor.for_frame). CARLA는 센서 데이터를
별도 스레드로 보내서 "가장 최근 값"이 한 틱 전 값일 때가 있었다. (2) 제동 거리 여유를 2 m 늘렸다.

앞 센서(전방 거리)가 BRAKE_RANGE_M 안에 차를 잡으면 바로 최대 제동을 건다.
센서 값은 "가장 최근에 들어온 값"을 그대로 읽는다(sensor.latest()). 로컬에서는 센서 값이
항상 이번 틱 것이라 문제가 없었다.

플랫폼 인터페이스: class Controller, step(obs) -> {"steer_rad", "accel"}
obs: frame(이번 틱 번호), speed, e_y, e_psi, sensor.latest() / sensor.for_frame(frame)
     센서 측정값: .frame(어느 틱 값인지), .distance(앞차까지 빈 거리 m, 없으면 None)
"""

BRAKE_RANGE_M = 18.0  # v2: 여유 +2 m
BRAKE_REQUEST_MPS2 = 9.0
K_Y, K_PSI = 0.08, 0.8  # 차로 유지


class Controller:
    def __init__(self):
        self.braking = False
        self.cruise = None

    def read_front(self, obs):
        return obs.sensor.for_frame(obs.frame)  # v2: 이번 틱의 측정값을 기다려서 읽음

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
