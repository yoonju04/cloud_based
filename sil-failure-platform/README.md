# SIL 실패 재현 플랫폼 (Perception overrun → stale planning input)

같은 인지·판단·제어로 로컬에서는 멈추고, 클라우드 SIL에서는 충돌하는 실험을 한 디렉터리에 넣었다. 조사 코드(`our_product/`)는 정답 오라클을 보지 않는다. 실행 로그에서 지연과 재사용된 메시지 id를 읽고, 캡슐을 로컬 플랜트에 다시 넣어 충돌을 재현한 뒤, 낡은 입력만 빼면 통과하는지를 확인한다.

This tree is a separate project from the repository-root handoff demo. Install and run it from `sil-failure-platform/`.

## 무엇을 보여주는가

한 차선, 직진. 에고와 선행차 모두 16.67 m/s (60 km/h), 초기 간격 32 m. t=2.0 s에 선행차가 -6.5 m/s²로 정지할 때까지 감속한다. 판단은 상대속도가 음수일 때 `TTC = distance / (-relative_velocity)`와 제동거리 백업으로 비상제동을 걸고, 목표 가속도는 -7.5 m/s²다. 제어는 그 가속도를 추종하는 종방향 PID다.

| 실행 | 인지 | 결과 (이 머신에서 측정) |
| --- | --- | --- |
| 로컬 | 가벼운 연산, 백그라운드 부하 없음. data_age 25 ms | **PASS**. 제동 시작 3.90 s, 최소 간격 2.760 m, 최소 TTC 0.858 s |
| 클라우드 SIL | 별도 OS 프로세스 + CPU 부하. 부하만으로 마감(25 ms)을 안정적으로 넘기지 못하면 인지 연산에 250 ms 하한을 둔다 | **FAIL**. 한 측정: 제동 4.25 s (로컬보다 0.35 s 늦음), 충돌 t=5.6 s, 최소 간격 -3.074 m, data_age 최대 550 ms, 인지 33회가 25 ms를 넘김 (평균 264 ms). 벽시계 위상 때문에 충돌 시각은 계획 주기(50 ms) 안팎으로 움직인다. 같은 런의 캡슐 리플레이는 그 런의 충돌 시각·간격과 일치한다 |
| 캡슐 오픈루프 | 기록된 소비 입력을 `planning.py`에 순서대로 입력 | **100% 일치**. 170 step, 가속도 오차 0 |
| 캡슐 폐루프 | `execution_timeline.json`의 소비 시각을 로컬 플랜트에 주입 | **FAIL 재현**. 충돌 시각 5.6 s, 최소 간격 -3.074 m |
| 반사실 | 같은 플랜트·같은 판단, 매 스텝 최신 ObjectState | **PASS**. 최소 간격 2.760 m, 제동 시작 3.90 s |

결론 문장: *not a Planning logic bug, but stale input consumption due to Perception overrun*. `root_cause`는 사람이 확인하기 전까지 `null`이다.

이 가상머신(4코어)의 프로브는 백그라운드 8프로세스에서 인지 p95 23.1 ms, 최대 27.2 ms, data_age 최대 50 ms였다. 25 ms 마감을 한 번은 넘겼지만, 승격 조건(p95 ≥ 150 ms 그리고 data_age ≥ 120 ms)에는 못 미친다. 그래서 데모는 **`workload-contention+guaranteed-min-overrun`** 으로 올라갔다. 프로세스는 여전히 분리되어 있고 `workload_generator`도 켜져 있다. 하한은 그 위에 얹은 CPU 바쁜 대기이다. 그 조건이 만족되면 하한 없이 `workload-contention`만 쓴다. 250 ms로도 충돌이 없으면 한 번 더 350 ms로 올린다.

## 왜 월드 틱과 인지를 떼는가

CARLA 동기 모드에서는 `world.tick()`이 시뮬레이터 시계를 25 ms (`fixed_delta_seconds=0.025`) 진행한다. 인지 스레드를 그 호출 안에서 `join`하면 인지가 늦어도 세계는 멈추고, 판단은 항상 방금 만든 거리를 본다. 개발자 PC에서 그렇게 돌리면 통과하고, 클라우드에서 인지 프로세스가 밀릴 때만 깨진다.

이 런타임은 그 결합을 끊는다.

- 월드·제어는 40 Hz. 메인 프로세스만 `tick` / `step`을 호출하고 인지를 기다리지 않는다.
- 인지는 다른 OS 프로세스다. 샘플 시각의 ObjectState를 최신값 메일박스에 넣는다.
- 판단은 20 Hz로 깨어 메일박스의 최신 완료 메시지를 읽는다. 다음 메시지가 없으면 같은 `consumed_message_id`를 다시 읽고 `data_age_ms`가 50, 100, 150, … 으로 증가한다.
- 제어는 마지막으로 유효한 `PlanningOutput`을 매 틱 적용한다.

```text
world/control 40 Hz ──► plant.step(last accel) ──► shared vehicle state
                              ▲
planning 20 Hz ───────────────┘ reads latest mailbox
                              ▲
perception process ───────────┘ publishes when the job finishes
background workloads ─────────► steal CPU from perception only
```

로컬 재현은 벽을 시계로 다시 기다리지 않는다. 캡슐의 `execution_timeline.json`이 “이 판단 틱은 어느 샘플 시각의 거리를 먹었는가”를 가지고 있고, 로컬 플랜트는 그 시각의 자기 상태를 넣는다. 그래서 충돌이 결정적으로 다시 난다.

## 레이아웃

| 경로 | 역할 |
| --- | --- |
| `autonomy/` | `ObjectState` / `PlanningInput` / `PlanningOutput`, 인지·판단·제어. 로컬과 SIL이 같은 함수를 쓴다 |
| `adapters/` | `SimulatorAdapter`. esmini(ctypes 닫힌 루프 또는 기구학 폴백), CARLA 동기 틱, 캡슐 타임라인 |
| `runtime/` | 시뮬 시계, 최신값 메일박스, 프로세스 스케줄러 |
| `telemetry/` | 실행 한 줄의 스키마와 JSONL/Parquet 기록 |
| `evaluation/` | 시나리오 러너, CPU 부하, 충돌·TTC 오라클. 제품 코드가 여기를 보지 않는다 |
| `our_product/` | 신호 분석, A2A 창 확장(Rev1 5 s → Rev2 12 s), 캡슐, 리플레이, 반사실 |
| `sil_platform/cli.py` | `run-local`, `run-sil`, `build-capsule` / `analyze`, `replay`, `verify`, `demo-e2e` |
| `scenarios/aeb_deceleration.xosc` | esmini와 기구학 폴백이 같이 읽는 파라미터 |
| `tests/` | 유닛 + 실시간 지연 + 캡슐 + e2e |

생성물 `artifacts/`는 gitignore다. 데모 캡슐 경로는 `artifacts/capsule_RUN_147/`.

캡슐 안에 있는 것: `manifest.json` (버전, git, 시뮬레이터, 시드, 런타임, 리비전), `planning_inputs.parquet`, `perception_trace.parquet`, `execution_timeline.json`, `initial_state.json`, `failure_assertion.json` (`root_cause: null`), `replay_test.py`, `evidence/timing_plot.png`, `evidence/braking_comparison.png`, `investigation_report.json` (후보 순위, 제외된 모듈, A2A 이력, 반사실).

A2A: 리비전 1은 `[t_fail-5 s, t_fail+2 s]`. 그 창이 열리기 전에 인지 오버런이나 data_age 상승이 있으면 송신측 로그 브로커에 `[t_fail-12 s, t_fail+2 s]`를 요청한다. 정책이 허용하면 리비전 2다. 로그 시작보다 앞은 잘린다.

## 로컬 실행

Python 3.11+.

```bash
cd sil-failure-platform
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
pytest -v
python -m sil_platform.cli demo-e2e
```

개별 명령:

```bash
python -m sil_platform.cli run-local --backend esmini
python -m sil_platform.cli run-local --backend kinematic
python -m sil_platform.cli run-sil --backend esmini
python -m sil_platform.cli build-capsule --run-id 147
python -m sil_platform.cli replay --capsule artifacts/capsule_RUN_147
python -m sil_platform.cli verify --capsule artifacts/capsule_RUN_147
python artifacts/capsule_RUN_147/replay_test.py
```

`run-sil`은 먼저 약 1.4 s 동안 실제 부하로 인지 시간을 재고, 충돌이 날 만큼 늦지 않으면 `--min-overrun-ms`에 해당하는 250 ms CPU 하한으로 같은 시나리오를 다시 돈다. 강제로 지정하려면:

```bash
python -m sil_platform.cli run-sil --backend kinematic --min-overrun-ms 250 --workloads 8
```

## Windows: CARLA 0.9.15 와 esmini

**esmini 닫힌 루프.** `ESMINI_LIB_PATH`가 esminiLib(v3.12.x)를 가리키면 선행차는 `aeb_deceleration.xosc`의 스토리보드가 움직이고(`$BrakeTime`에 `$LeadDecel`로 정지), 에고는 esmini `ExternalController` 아래에서 스택이 움직인다. 매 틱 어댑터가 에고 위치·속도를 esmini에 보고하고(`SE_ReportObjectPosXYH`), 정확히 25 ms 진행시키고(`SE_StepDT`), 선행차 상태를 읽는다(`SE_GetObjectState`). 판단이 보는 간격과 오라클의 충돌 판정이 esmini에서 나온다. 캡슐 리플레이와 반사실 실행도 같은 어댑터를 쓴다. 결과의 `simulator`가 `esmini-lib (lead from storyboard, ego external)`이면 esmini가 돈 것이고, `esmini-kinematic-fallback`이면 라이브러리 없이 1차원 계산으로 돈 것이다. esmini의 시뮬레이션 시간 조건(`> $BrakeTime`)은 한 틱(25 ms) 늦게 걸려서 1차원 계산과 선행차 정지 위치가 약 0.2 m 다르다.


소유자 PC 기준. CARLA는 `C:\Users\omen\CARLA_0.9.15`, 저장소는 `C:\Users\omen\dev\cloud_based`. GPU는 RTX 5070. 이 저장소를 만든 리눅스 VM에는 CARLA 바이너리도 esmini 바이너리도 없어서, 아래 CARLA/esmini 경로는 코드와 문서만 맞춰 두었다. VM에서 실제로 돈 백엔드는 esmini 공유 라이브러리가 없을 때의 기구학 폴백(`esmini-kinematic-fallback`)이다.

PowerShell:

```powershell
cd C:\Users\omen\dev\cloud_based\sil-failure-platform
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"

# 로컬 통과 (esmini 없으면 같은 .xosc 파라미터의 1차원 기구학)
python -m sil_platform.cli run-local --backend esmini

# esmini 공유 라이브러리 또는 CLI가 있을 때
$env:ESMINI_LIB_PATH = "C:\path\to\esmini\bin\esminiLib.dll"
$env:ESMINI_BIN = "C:\path\to\esmini\bin\esmini.exe"
python -m sil_platform.cli run-local --backend esmini

# CARLA 서버를 먼저 켠다: C:\Users\omen\CARLA_0.9.15\CarlaUE4.exe
$egg = Get-ChildItem "C:\Users\omen\CARLA_0.9.15\PythonAPI\carla\dist\carla-0.9.15*.egg" | Select-Object -First 1
$env:PYTHONPATH = $egg.FullName
python -m sil_platform.cli run-sil --backend carla --carla-host localhost --carla-port 2000

python -m sil_platform.cli demo-e2e --backend esmini
pytest -v
```

CARLA 패키지가 없으면 `CarlaAdapter.connect()`가 ImportError로 위 경로와 `--backend kinematic|esmini` 대안을 알린다. 서버가 있으면 메인 프로세스만 `synchronous_mode=True`, `fixed_delta_seconds=0.025`로 `world.tick()`을 호출하고 인지 프로세스를 `join`하지 않는다.

Windows 다중 프로세스는 spawn이다. 워커 진입점은 모듈 최상단에 있고, CLI는 `if __name__ == "__main__"`과 `freeze_support()`를 쓴다.

## 테스트가 잠그는 것

- 신선한 논리 실행은 최소 간격 2 m 이상으로 통과하고, 250 ms 고정 지연은 충돌한다.
- 백그라운드 프로세스가 같은 인지 커널을 25 ms 마감 너머로 민다.
- 실시간 스케줄러에서 인지 PID는 부모와 다르고, 월드 틱 간격의 중앙값은 40 ms 미만이며, data_age에 50, 100, 150이 연속으로 있고, 결과는 충돌이다.
- 캡슐 리비전은 2로 확장되고, 오픈루프는 기록과 정확히 같고, 폐루프는 충돌, 반사실은 통과한다.
- `our_product/` 소스와 import 그래프에 `failure_oracle`이 없다. 출력을 일부러 깨뜨린 로그는 판단 결함으로 올리고 인지를 기각한다.

CI는 저장소 루트 `.github/workflows/sil-failure-platform.yml`이다. `sil-failure-platform/**`만 보고, 작업 디렉터리는 `sil-failure-platform`이다. Python 3.11과 3.12에서 `pytest -v` 다음 `demo-e2e`를 돌린다.
