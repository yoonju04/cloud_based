# 로컬에서는 통과하고 SIL에서는 부딪히는 시나리오 두 개

같은 소프트웨어(추적, 판단, 제어)를 시뮬레이션 수준만 바꿔 돌린다. 개발팀 로컬은 이상적이고, 테스트팀 SIL은 현실 조건을 넣는다. 코드에 버그를 심거나 실패할 때까지 지연을 키우지 않는다.

| | 로컬 (`LOCAL`) | SIL (`SIL`) |
|---|---|---|
| 인식 | 모든 차의 정확한 위치, 매 25 ms | 라이다 10 Hz, 위치 노이즈 0.1 m, **가려진 차는 안 보임** |
| 브레이크 | 명령 즉시 | 150 ms 뒤에 반응, 이후 20 m/s³로 증가 |
| 노면 | 마른 노면 | 젖은 노면, 최대 0.8 g |

SIL 값의 출처는 `realism.py`에 있다. 시나리오를 돌리기 전에 정했고 시나리오마다 바꾸지 않는다. 브레이크 150 ms는 테스트팀이 준 100–200 ms의 가운데 값이라, 실제 차량 사양이 있으면 바꾼다.

## 시나리오
- **A `cut_in`**: 시속 60 km로 가는데 50 km로 가던 왼쪽 차가 14 m 앞으로 끼어들어 급제동한다.
- **B `hidden_stopped_car`**: 0.8초 간격으로 따라가던 앞차가 급히 비키고, 그 앞에 멈춘 차가 있다. 로컬은 앞차 너머의 차를 처음부터 알고, SIL은 앞차가 비킨 뒤에야 본다.

## esmini 결과 (Windows 11, v3.12.1)

| | A 끼어들기 | B 가려진 정지 차량 |
|---|---|---|
| 로컬 | PASS, 4.9 m | PASS, 9.7 m |
| **SIL** | **충돌** 4.8 s | **충돌** 4.5 s |
| 가려짐만 | PASS | PASS |
| 라이다 주기·노이즈만 | PASS | PASS |
| 브레이크 반응만 | PASS, 0.07 m | PASS |
| 젖은 노면만 | PASS | PASS |
| SIL, 시드 20개 | 20/20 충돌 | 17/20 충돌 |

하나씩은 부딪히지 않고 겹치면 부딪힌다. 젖은 노면 0.8 g는 요청 감속(7.5 m/s²)보다 커서 이 두 장면에서는 영향이 없다. B에서 SIL 조건을 그대로 두고 앞차 너머만 보이게 하면 20번 모두 통과한다.

조건을 바꾸면 갈린다 (`sweep`). A는 차간거리 10–14 m와 24 m에서 SIL만 충돌하고 16–20 m에서는 둘 다 통과한다. B는 앞차가 정지 차량 0.8–1.1초 전에 비킬 때 SIL만 충돌하고 1.2초 이상이면 둘 다 통과한다.

알아둘 것
- B의 첫 버전(차간 1초, 2초에 걸친 차선 변경)은 모든 조건에서 통과했다. 그래서 장면을 급회피로 바꿨다. SIL 값은 바꾸지 않았다.
- B의 20번 중 부딪히지 않은 3번은 노이즈 때문에 일이 벌어지기 전에 밟은 헛브레이크다. 결과에 `phantom_brake`로 표시한다.
- A의 충돌 속도는 상대 1.9 m/s로 작다. CARLA에서는 결과가 달라질 수 있다.

## 실행

```powershell
cd sil-failure-platform
$env:ESMINI_LIB_PATH = "C:\path\to\esmini-demo\bin\esminiLib.dll"
python -m fidelity.cli demo
python -m fidelity.cli run hidden_stopped_car sil --play
python -m fidelity.cli sweep cut_in
```

## CARLA 0.9.15

두 번 돌렸고 (2026-12-06, Town04_Opt, 시드 1), 두 번 다 CARLA 차가 위 표의 조건과 다르게 설정돼 있었다.

| | 1차 CARLA | 2차 CARLA | 2차를 esmini에서 재현 |
|---|---|---|---|
| A 로컬 | 충돌 | PASS 4.83 m | PASS 4.92 m |
| A SIL | 충돌 | PASS 0.33 m | PASS 0.33 m |
| B 로컬 | PASS 2.83 m | PASS 11.23 m | PASS 11.12 m |
| B SIL | 충돌 | PASS 1.56 m | PASS 0.33 m |

- 1차: 요청 7.5 m/s²에 5.3 m/s²만 나왔다. 바퀴 네 개의 브레이크 토크가 800 Nm, 차가 1696 kg이라 그만큼이 한계다. 토크를 차 무게에 맞췄고 2차에서 7.4 m/s²가 나왔다.
- 2차: 6 m/s 아래에서 18–20 m/s²(약 2 g)로 섰다. CARLA 기본 타이어의 접지력이 젖은 노면 0.8 g보다 훨씬 크다. 이제 시나리오 전에 빈 도로에서 급정지해 접지력을 재고, 표의 노면과 맞을 때까지 타이어를 조정한다.
- 2차: 정지 차량이 조금만 삐져나와도 보였다. esmini와 같은 기준(폭의 1/4)으로 맞췄다.

2차의 저속 감속과 인식 기준을 esmini에 넣으면 네 판정이 모두 같다. **마지막 두 수정 뒤에는 아직 CARLA에서 돌려보지 않았다.** 그 결과가 통과여도 SIL 값을 키우지 않는다. `sweep`으로 장면을 훑어 로컬만 통과하는 구간을 찾는다.

CARLA가 2차와 똑같이 움직여 수정이 전혀 듣지 않는 경우를 esmini로 흉내 내도, A는 차간거리 10, 12, 24 m에서 로컬만 통과하고 SIL은 시드 3개 모두 부딪힌다. B는 0.8초에서 3번 중 2번 부딪힌다. 2차는 A를 14 m 한 장면만 돌렸다.

```powershell
# CarlaUE4.exe를 먼저 켠다. carla 0.9.15 파이썬 패키지가 필요하다.
$env:CARLA_TOWN = "Town04"
python -m fidelity.cli sweep hidden_stopped_car --backend carla
python -m fidelity.cli sweep cut_in --backend carla
# 한 장면만
python -m fidelity.cli run hidden_stopped_car sil --backend carla
```

- 차를 실제로 만들고 카메라가 따라간다. 다른 차는 시나리오대로 움직이고, 자차는 브레이크를 밟는 순간부터 CARLA의 타이어와 서스펜션으로 선다.
- 무엇이 보이는지는 자차 앞 범퍼의 semantic 라이다가 정한다. CARLA가 광선을 쏘므로 가려진 차에는 점이 찍히지 않는다. 물체 검출 모델은 쓰지 않는다.
- 브레이크 반응 지연은 CARLA가 계산하지 않아서 우리가 넣는다.
- CARLA의 `tire_friction`은 노면 마찰계수가 아니라서 직접 재서 맞춘다. 맞추지 못하면 `WARNING tyres`가 나온다. 측정값은 결과 파일의 `notes`에 남는다.
- 진행 상황은 0.5초마다 화면에, 매 틱은 `artifacts/fidelity/*.progress.jsonl`에 남는다. 죽으면 `*.crash.txt`가 생긴다.
