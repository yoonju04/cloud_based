# 시뮬레이터 어댑터 레이어 (Simulator Adapter Layer)

> 심사에서 나올 수 있는 질문: "CARLA랑 esmini에서만 되는 거 아니에요? dSPACE 환경은 VEOS와 ASM AURELION을 쓰는데요."
>
> 답: 분석 로직은 특정 시뮬레이터를 직접 부르지 않아요. 모든 시뮬레이터는 **어댑터 4개**(Scenario · Execution · Telemetry · Result)를 거쳐서 **표준 캡슐**로 들어오고, 분석은 그 캡슐만 읽어요. 지금 실제로 연결된 건 CARLA와 esmini예요. VEOS는 ASAM XIL MAPort에, SIMPHERA는 REST API 개념에 맞춰 인터페이스만 매핑해 둔 **통합 후보**예요.

코드: `pipeline/handoff/simadapters/` · 화면: `/adapters` (왼쪽 메뉴 Simulate → 시뮬레이터 어댑터) · API: `GET /v1/simulators`, `GET /v1/simulators/{id}` (읽기 전용)

## 1. 레이어 구조

```
 ┌──────────────┐ ┌──────────────┐ ┌───────────────┐ ┌────────────────┐
 │ CARLA        │ │ esmini       │ │ dSPACE VEOS   │ │ dSPACE SIMPHERA│
 │ 현재 PoC     │ │ 현재 PoC     │ │ 통합 후보     │ │ 통합 후보      │
 └──────┬───────┘ └──────┬───────┘ └───────┬───────┘ └───────┬────────┘
        └────────────────┴────────┬────────┴─────────────────┘
 ┌────────────────────────────────▼─────────────────────────────────────┐
 │ Simulator Adapter Layer                                              │
 │  Scenario Adapter · Execution Adapter · Telemetry Adapter · Result   │
 └────────────────────────────────┬─────────────────────────────────────┘
 ┌────────────────────────────────▼─────────────────────────────────────┐
 │ Canonical Investigation Capsule (표준화된 실패 데이터 구조)           │
 │  manifest(+ adapters 출처) · result · telemetry(표준 신호, SI 단위)   │
 └────────────────────────────────┬─────────────────────────────────────┘
 ┌────────────────────────────────▼─────────────────────────────────────┐
 │ Failure Handoff Platform (시뮬레이터와 독립적인 분석 로직)            │
 │  규칙 진단 · 원인 실험 · AI 분석 · A2A · 재실행 루프                  │
 └──────────────────────────────────────────────────────────────────────┘
```

내부 기준 월드인 **Python 월드**도 같은 인터페이스로 등록돼 있어요. 서버의 예측과 원인 실험에 쓰는 월드라서 제품 시뮬레이터 4개와는 따로 보여줘요.

## 2. 어댑터 4개 (`simadapters/base.py`)

| 어댑터 | 하는 일 | 입력 → 출력 |
| --- | --- | --- |
| **ScenarioAdapter** | 표준 시나리오를 시뮬레이터 입력으로 바꿔요 | `CanonicalScenario`(OpenSCENARIO 장면 key, 파라미터 값, seed, 조건 local/sil, 수정된 코드) → 시뮬레이터 입력(.xosc, 작업 묶음, XIL 설정 …) |
| **ExecutionAdapter** | 실행 시작·상태·중단 | `start()` / `status()` / `stop()` → `RunHandle`(queued · running · done · failed). 동기 실행(`sync`)이나 작업 큐(`queue`) |
| **TelemetryAdapter** | 시뮬레이터 신호를 표준 시계열로 | 시뮬레이터 신호 → `CanonicalTelemetry`(표준 이름 · SI 단위 · 캡슐 `Tick`) |
| **ResultAdapter** | 시뮬레이터 결과를 표준 판정·지표로 | 실행 기록 → `CanonicalResult`(판정, 충돌 시각, 충돌 속도, 최소 간격, 최소 TTC, 제동 요청 시각, 조기 제동) |

추가로:
- **레지스트리** (`registry.py`): 시뮬레이터 등록·조회, 실행 기록의 시뮬레이터 이름으로 어댑터 찾기(`resolve`), 출처 도장(`stamp`), 화면/API용 설명(`describe`).
- **능력 메타데이터** (`Capabilities`): 시나리오 형식, 실행 방식, 중단 가능 여부, 신호, 영상, 센서.
- **표준 스키마** (`canonical.py`): 표준 신호 사전, 단위 변환표(모르는 단위는 추측하지 않고 오류), 표준 시나리오·신호·결과 모델.
- **오류**: 통합 후보는 `NotConnected`, 연결된 어댑터가 지원하지 않는 동작은 `NotSupported`.

### 표준 신호 (Canonical Investigation Capsule v1.0)

| 표준 이름 | 단위 | 캡슐 열 |
| --- | --- | --- |
| time | s | `t` |
| ego.speed | m/s | `ego_speed` |
| ego.accel_request | m/s² | `request` (음수 = 제동) |
| perception.visible | - | `visible` |
| perception.sensor_frame | - | `sensor_frame` |
| target.gap | m | `cars.<name>.gap` |
| target.lateral | m | `cars.<name>.lateral` |
| target.speed | m/s | `cars.<name>.speed` |

판정과 지표는 시뮬레이터와 상관없이 `handoff.kpi_eval` 하나로 계산해요(로컬 패키지의 `sil_eval.py`와 같은 코드).

### 어떤 어댑터가 만들었는지 기록 (출처)

| 어디 | 기록 |
| --- | --- |
| 캡슐 manifest | `adapters.local` / `adapters.sil` = `{simulator_id, adapter, adapter_version, simulator_label, canonical_schema}` (`handoff.convert`가 캡슐을 만들 때) |
| 케이스 화면 API | `GET /v1/capsules/{key}` → `adapters` (어댑터 이전에 만든 케이스는 실행 기록의 시뮬레이터 이름으로 찾고 `recorded: false`로 표시) |
| CARLA 작업 | 결과를 받을 때 `data.adapter` → `/v1/carla/jobs/{id}`의 `adapter` |
| 영상 색인 | 영상을 저장할 때 `adapter` |

캡슐 키(`capsule_identity`)에는 넣지 않았어요. 같은 실패는 예전처럼 같은 키예요.

## 3. 시뮬레이터별 매핑과 상태

### CARLA — 현재 PoC · 연결됨 (`carla.py`)

| 어댑터 | 감싸는 기존 코드 |
| --- | --- |
| Scenario | `carla_jobs.claim`이 실행기에 주는 작업 묶음(장면 · 값 · seed · 코드) |
| Execution | `carla_jobs.enqueue` → `runner/carla_runner.py`(사내 PC GPU)가 가져가 `handoff.rerun_local --backend carla`로 실제 CARLA 0.9.16 실행·녹화 → `/v1/runner/.../result` |
| Telemetry | `fidelity.world_carla.CarlaWorld`가 동기 tick마다 읽은 액터 상태 |
| Result | `kpi_eval` (작업 패널 요약은 그대로 `carla_jobs.summarize`) |

- 실행기 HTTP API(`/v1/runner/heartbeat`, `claim`, `progress`, `fail`, `result`)와 `rerun_local`, `record_carla`는 **바꾸지 않았어요**. 지금 PC에서 돌고 있는 실행기는 재시작 없이 그대로 동작해요.
- 실제 CARLA 기록으로 확인: v1은 FAIL · 4.675초 충돌, `IN_PATH_M=2.6`은 PASS · 최소 간격 1.857 m (테스트 `test_carla_runs_through_the_result_adapter_keep_their_numbers`).
- 중단 API는 없어요(`NotSupported`). 3분 동안 실행기 응답이 없으면 서버가 실패로 처리하는 기존 동작 그대로예요.

### esmini — 현재 PoC · 연결됨 (`esmini.py`)

| 어댑터 | 감싸는 기존 코드 |
| --- | --- |
| Scenario | `fidelity.openscenario.render` → .xosc + OpenDRIVE (`localpkg.scenario_files`, 로컬 패키지와 같은 파일) |
| Execution | `sandbox.run_jobs` → `fidelity.run.run(backend="esmini")` (동기). 녹화는 `render.schedule` → `record_esmini` |
| Telemetry | `EsminiWorld`가 매 스텝 읽는 `SE_GetObjectState` |
| Result | `kpi_eval` |

- 저장된 esmini 기록 전부(`fixtures/fidelity_esmini`)를 어댑터로 통과시켜도 판정·지표·tick이 **완전히 같아요**.
- esmini 라이브러리가 있으면 어댑터 실행 결과가 직접 `fidelity.run.run`을 부른 결과와 **같은지**도 확인해요(박스에서 esmini v3.12.1로 통과).

### dSPACE VEOS — 통합 후보 · 미연결 (`veos.py`)

VEOS는 dSPACE의 XIL API 구현(Platform API Package: VEOS 모델 변수의 read · write · capture · stimulus를 하는 MAPort 서버)으로 접근해요. ASM 차량·환경 모델이 VEOS에서 돌고, **ASM AURELION**은 그 옆에서 카메라·레이더·라이다 센서 시뮬레이션과 3D 시각화를 맡아요(이번 매핑에는 포함하지 않았어요).

| 어댑터 | ASAM XIL Testbench (MAPort) |
| --- | --- |
| Scenario | `MAPort.LoadConfiguration(path)` · `Configure(config, forceConfig)` · 시나리오 파라미터는 `Write(variable, value)` |
| Execution | `StartSimulation()` · `StopSimulation()` · `getState()` — `eSIMULATION_RUNNING` → running, `eSIMULATION_STOPPED` → done, `eDISCONNECTED` → 연결 안 됨 |
| Telemetry | `CreateCapture(taskName)` → `Capture.setVariables([...])` → `Start(writer)` → `Fetch(true)` / `getCaptureResult()` → 표준 단위로 변환 |
| Result | 캡처한 신호 → 표준 tick → `kpi_eval` (플랫폼 쪽, 시뮬레이터와 무관) |

변수 경로(`<ASM 모델>/Ego/v_x [km/h]` 등)는 **예시**예요. 실제 ASM 모델의 변수 이름으로 바꿔야 해요. 어떤 호출이든 `NotConnected`를 내고 결과를 만들지 않아요.

### dSPACE SIMPHERA — 통합 후보 · 미연결 (`simphera.py`)

공개 자료로 확인한 것: SIMPHERA에는 REST API와 인스턴스마다 대화형 API 문서 페이지가 있고, 프로젝트와 그 안의 항목을 **식별자로** 만들고 · 읽고 · 고치고 · 지워요(역할 기반 권한). Validate에서는 테스트 스위트를 만들고, **파라미터 변형**으로 구체 테스트 케이스를 만들어 클라우드에서 병렬 실행하고, 결과를 분석해요. ASM AURELION으로 센서 시뮬레이션과 3D 환경을 더할 수 있어요.

| 어댑터 | SIMPHERA REST 개념 |
| --- | --- |
| Scenario | 프로젝트 안의 scenario 항목(OpenSCENARIO 기반) + test suite 파라미터 변형의 한 점 |
| Execution | test suite 실행(job) 시작 · 상태 조회 · 중단 (식별자로 접근) |
| Telemetry | 실행 기록 신호 → 표준 tick (단위 변환) |
| Result | 테스트 케이스 결과 → 표준 판정 (지표는 `kpi_eval`로 다시 계산) |

정확한 REST 경로와 스키마는 공개 자료에 없어요(dSPACE 로그인 뒤 문서). 그래서 **경로를 지어내지 않았어요**. 실제 연동 때 인스턴스의 API 문서로 확인해야 해요. 어떤 호출이든 `NotConnected`를 내요.

> 참고: 이 웹 화면의 SIMPHERA 스타일과 `/v1/integrations/simphera/runs`(실행 JSON 폴더를 읽는 대역)는 SIMPHERA 연결이 **아니에요**.

## 4. 실제로 된 것과 계획

| | 상태 |
| --- | --- |
| 어댑터 인터페이스 4개, 레지스트리, 능력 정보, 표준 스키마 | ✅ 구현 |
| esmini · CARLA · Python 월드 어댑터 (기존 코드를 감쌈, 결과 변화 없음) | ✅ 구현 · 테스트 |
| 캡슐 · CARLA 작업 · 영상에 어댑터 출처 기록 | ✅ 구현 (예전 케이스는 시뮬레이터 이름으로 확인) |
| `/adapters` 화면, 케이스 화면의 어댑터 카드, `GET /v1/simulators` | ✅ 구현 |
| VEOS (ASAM XIL MAPort) | ⏳ 인터페이스 매핑만 · `NotConnected` |
| SIMPHERA (REST) | ⏳ 개념 매핑만 · `NotConnected` |
| ASM AURELION 센서 신호 | ⏳ 매핑하지 않음 |
| 기존 호출 경로 전부를 어댑터 경유로 바꾸기 | ⏳ 일부만. CARLA 결과 요약·출처 기록은 어댑터를 거치고, esmini 녹화·서버 재실행은 기존 함수를 그대로 부르면서 어댑터가 같은 함수를 감싸요 |

다음 단계(연동 시): VEOS는 XIL 서버 연결 → 실제 ASM 모델 변수 이름으로 `SIGNAL_MAP_DRAFT` 교체 → 캡처 결과를 `CanonicalTelemetry`로 변환하는 코드 + 테스트. SIMPHERA는 인스턴스 API 문서로 경로·스키마 확인 → 실행/결과 조회 구현.

## 5. 참고 자료

- ASAM XIL (Generic Simulator Interface) 표준 페이지: Framework와 Testbench, MA Port(메타데이터, 변수 읽기/쓰기, 캡처, 스크립트, 스텝 실행) — https://www.asam.net/standards/detail/xil/
- MathWorks, *Classes and Methods of ASAM XIL API*: `MAPort`(LoadConfiguration, Configure, StartSimulation, StopSimulation, getState, Read, Write, CreateCapture), `Capture`(setVariables, Start, Fetch, getCaptureResult) — https://www.mathworks.com/help/slrealtime/ug/classes-and-methods-of-asam-xil-api.html
- Typhoon HIL, *ASAM XIL API Python guide*: MAPort 상태(`eDISCONNECTED`, `eSIMULATION_STOPPED`, `eSIMULATION_RUNNING`)와 시작/중단 — https://typhoon-hil.com/documentation/typhoon-hil-software-manual/concepts/asam_xil_api_python_guide.html
- NI VeriStand, *ASAM XIL Interface*: Framework · MAPort · EESPort(전기 고장 주입) 설명 — https://www.ni.com/docs/en-US/bundle/veristand/page/asam-xil-interface.html
- dSPACE Platform API Package: VEOS와 실시간 플랫폼에 대한 ASAM XIL 호환 접근(모델 다운로드·시작·중단, 변수 읽기·쓰기·캡처) — https://www.dspace.com/en/ltd/home/products/sw/test_automation_software/platform_api_package.cfm
- dSPACE SIMPHERA 제품 페이지: Prepare · Simulate · Validate, 클라우드 병렬 실행, SIL·HIL — https://www.dspace.com/en/pub/home/products/sw/simulation_software/simphera.cfm
- dSPACE 도움말 *SIMPHERA: Using the API* (로그인 필요; 공개 요약: 대화형 API 문서, 식별자로 항목 CRUD) — https://www.dspace.com/en/inc/home/support/documentation.cfm?Language=en-us&Release=RLS2023-A&externalid=Topic_c58f34b6-1b6e-46b4-a43a-439fbdc37192_--_&helpsetid=SIMPHERAUsingTheAPI
- dSPACE AURELION 센서 시뮬레이션 — https://www.dspace.com/en/ltd/home/products/sw/experimentandvisualization/aurelion_sensor-realistic_sim.cfm
- esmini — https://github.com/esmini/esmini · CARLA 0.9.16 Python API — https://carla.readthedocs.io/en/0.9.16/python_api/
