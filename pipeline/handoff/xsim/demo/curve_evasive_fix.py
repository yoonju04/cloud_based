"""곡선 회피 조향 컨트롤러 v2 (수정판) — 개발팀 (전수빈)

v1 → v2: 횡가속도 한계 A_LAT_MAX_MPS2를 넣었다. 앞으로 갈 경로(도로 곡률 + 차선 변경 곡률)의
v^2 x 곡률이 한계를 넘지 않도록, 곡선과 회피 전에 미리 감속한다. 조향 로직은 그대로다.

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
A_LAT_MAX_MPS2 = 3.0  # v2: 횡가속도 한계 (젖은 노면 0.8 g = 7.8 m/s^2보다 한참 아래로)
MAX_DECEL_MPS2 = 6.0  # v2: 미리 감속할 때 쓰는 최대 감속
PREVIEW_M = 120.0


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

    def lane_change_kappa(self, lane_width):
        return 0.5 * lane_width * (math.pi / LANE_CHANGE_M) ** 2

    def curve_speed_accel(self, obs, ahead):
        """앞 PREVIEW_M 안의 모든 지점에서 v^2 x 곡률 <= A_LAT_MAX가 되도록 지금 필요한 가속도."""
        need = 1.0
        evade_from = self.start_s if self.start_s is not None else (obs.s + max(0.0, min(ahead) - TRIGGER_GAP_M) if ahead else None)
        for d in range(0, int(PREVIEW_M) + 1, 4):
            s = obs.s + d
            k = abs(obs.kappa(s))
            if evade_from is not None and evade_from <= s <= evade_from + LANE_CHANGE_M:
                k += self.lane_change_kappa(obs.lane_width)
            if k < 1e-4:
                continue
            v_max = math.sqrt(A_LAT_MAX_MPS2 / k)
            if obs.speed > v_max:
                need = min(need, (v_max ** 2 - obs.speed ** 2) / (2.0 * max(d, 2.0)))
        return max(-MAX_DECEL_MPS2, need)

    def step(self, obs):
        if self.cruise is None:
            self.cruise = obs.speed
        ahead = [o["gap"] for o in obs.obstacles if abs(o["lateral"]) < 1.5 and o["gap"] > 0]
        if self.start_s is None and ahead and min(ahead) < TRIGGER_GAP_M:
            self.start_s, self.side = obs.s, obs.evade_side
        y, dy, ddy = self.target(obs.s, obs.lane_width)
        path_kappa = obs.kappa(obs.s) + ddy  # 운동학 가정: 이 곡률대로 돈다
        delta = math.atan(WHEELBASE_M * path_kappa) + K_Y * (y - obs.e_y) + K_PSI * (math.atan(dy) - obs.e_psi)
        accel = min(0.5 * (self.cruise - obs.speed), self.curve_speed_accel(obs, ahead))
        return {"steer_rad": delta, "accel": accel}
