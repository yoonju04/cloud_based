"""곡선 회피 조향 컨트롤러 v1 — 개발팀 (전수빈)

곡선 구간에서 내 차로에 정지 차량이 보이면 안쪽 차로로 차선을 바꿔 피한다.
경로 추종은 운동학 자전거 모델을 믿고 짰다: 앞바퀴 조향각 delta = atan(축거 x 경로 곡률)이면
차가 그 곡률대로 돈다고 가정한다(타이어 미끄러짐 없음, 횡가속도 한계 없음). 속도는 그대로 유지한다.

플랫폼 인터페이스: class Controller, step(obs) -> {"steer_rad": 앞바퀴 각도(왼쪽 +), "accel": m/s^2}
obs: s, e_y(차로 중심에서 왼쪽 +), e_psi, speed, kappa(s) 도로 곡률(왼쪽 회전 +), lane_width,
     obstacles[{gap, lateral}], evade_side(+1 왼쪽, -1 오른쪽 차로가 비어 있음)
"""

import math

WHEELBASE_M = 2.85
TRIGGER_GAP_M = 60.0  # 이 거리 안에 정지 차량이 보이면 회피 시작
LANE_CHANGE_M = 40.0  # 차선 변경에 쓰는 거리
K_Y = 0.15  # 횡 오차 피드백 [rad/m]
K_PSI = 1.0  # 방향 오차 피드백


class Controller:
    def __init__(self):
        self.start_s = None
        self.side = 0
        self.cruise = None

    def target(self, s, lane_width):
        """목표 횡 위치와 s에 대한 1차, 2차 미분 (코사인 차선 변경)."""
        if self.start_s is None or s <= self.start_s:
            return 0.0, 0.0, 0.0
        h, L = self.side * lane_width, LANE_CHANGE_M
        u = (s - self.start_s) / L
        if u >= 1.0:
            return h, 0.0, 0.0
        w = math.pi / L
        return h * 0.5 * (1 - math.cos(math.pi * u)), h * 0.5 * w * math.sin(math.pi * u), h * 0.5 * w * w * math.cos(math.pi * u)

    def step(self, obs):
        if self.cruise is None:
            self.cruise = obs.speed
        ahead = [o["gap"] for o in obs.obstacles if abs(o["lateral"]) < 1.5 and o["gap"] > 0]
        if self.start_s is None and ahead and min(ahead) < TRIGGER_GAP_M:
            self.start_s, self.side = obs.s, obs.evade_side
        y, dy, ddy = self.target(obs.s, obs.lane_width)
        path_kappa = obs.kappa(obs.s) + ddy  # 운동학 가정: 이 곡률대로 돈다
        delta = math.atan(WHEELBASE_M * path_kappa) + K_Y * (y - obs.e_y) + K_PSI * (math.atan(dy) - obs.e_psi)
        accel = 0.5 * (self.cruise - obs.speed)  # 속도 유지
        return {"steer_rad": delta, "accel": accel}
