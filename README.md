# SIL 실패 재현·인계 에이전트

SIL에서 난 실패를, 로그를 통째로 넘기는 대신 **Investigation Capsule**로 묶어 개발팀이 재현과 원인 후보 조사부터 시작하게 하는 클라우드 데모 골격이다. 제품이 아니며, GPU도 AWS도 호출하지 않는다.

기준 문서는 개념 초안 `SIL 실패 재현·인계 에이전트`(2026-12-03)다. AWS 6계층은 `architecture` 노트를 따른다. 캡슐 설계 PDF는 초안이 말하지 않는 데이터 모델(가설 상태의 `proposed`/`testing`, 실행 상태와 판정의 분리, 확정 전 `root_cause = null`, 리비전 불변)에만 쓴다. 둘이 다르면 개념 초안을 따른다. 설계 PDF의 MVP 우선순위는 쓰지 않고, 아래 P0–P3를 따른다.

## 데모 시나리오

화면의 캡슐은 CARLA 런이다. origin에 `tecs-run` 브랜치는 없고, 같은 스택은 `inter_final` (`e4a35e5`)의 `pipeline/08_carla_paired_run/av_stack`에 있다. 그 코드의 MPC→LQR 인계와 drift 주입을 `carla_capture/vendor`로 가져왔다.

샘플은 그 저장소 `result_10`의 **R00-0006-drift**다. Town10HD_Opt, 시드 17, t=38.02s부터 MPC 조향에 drift 0.0457 rad/s. 프로세스는 예외 없이 끝났고 경로 점수는 40.64다. 충돌 목록은 비어 있다. t=41.05s에 횡오차가 0.6 m를 넘겨 감독기가 LQR로 넘긴다. 전방 프레임과 클립은 그 런의 카메라다. 이 샘플에는 레코더 파일과 주변 차량 궤적이 없다. PC에서 `run_capture.ps1`을 돌리면 그 칸이 채워진다.

## P0–P3

체크는 이 저장소의 로컬 데모에서 확인되는 범위다.

### P0 증거 추출과 Capsule

방대한 로그 분석과 인계를 줄이는 단계. 로컬에서 끝까지 돈다.

- [x] CARLA 런 폴더에서 틱 로그와 전방 프레임으로 캡슐을 만든다 (`fixtures/carla_r00_0006_drift`)
- [x] 신호 카탈로그. 기본 레인은 횡오차, 제어기가 본 횡오차, 브레이크, 적용 조향
- [x] 인계 시각 전후 창, 의심 구간, `root_cause = null`
- [x] 캡슐 JSON을 S3 API에 저장. 프레임은 런 폴더에서 그대로 연다
- [ ] 이 데모 머신에서 CARLA를 실행 (GPU 없음). 녹화 스크립트는 Windows용

검증: 실패 시각 41.05s, 우선 모듈 Planning, 카메라 JPEG가 실제 런 프레임. `pytest tests/test_carla_extract.py tests/test_api_flow.py`

### P1 재현과 진단

실패를 재현하고 원인 후보를 가리는 단계. 에이전트는 결정적이다. Bedrock을 부르지 않는다.

- [x] CARLA 캡슐은 종료 코드로 재현하지 않는다. 다시 돌리려면 PC의 `run_capture.py`
- [x] 기구학 재현 에이전트(`p1_investigation/reproduction.py`)는 예전 합성 로그용으로 남아 있다
- [x] 재현 에이전트가 앞 10초를 A2A로 요청 → 로그 관리 에이전트가 정책 확인 후 revision 2
- [x] 원인 분석 에이전트(오케스트레이터)와 인지·판단·제어·환경 협력 에이전트
- [x] 가설 상태 `proposed`(검증 전) / `testing`(실험 중) / `supported`(지지) / `rejected`(기각) / `inconclusive`(미정)
- [x] 실험의 실행 상태와 요구사항 판정(`pass` / `fail` / `invalid`)을 분리
- [ ] esmini, Bedrock AgentCore

검증: 기록된 신호에 없는 `lead_distance_m`은 승인해도 바이트가 없고, 기록된 `measured_speed_mps`는 15분 URL과 revision 2다. 리비전 1은 그대로다. `pytest tests/test_api_flow.py tests/test_policy.py`

### P2 실험 검증

로그 분석만 하는 도구보다 원인 조사를 정확하게 하려는 단계. 여기부터는 인터페이스와 IaC이고, 데모만 로컬 스텁으로 끝까지 눌러 볼 수 있다.

- [x] 판단 모듈만 참조 버전으로 바꾸는 비교 실험 설계
- [x] 개발자 승인 전에는 실행이 409. 토큰은 Step Functions `waitForTaskToken`과 같은 멈춤이다
- [x] 로컬 기구학 스텁이 참조 판단으로 재실행하면 요구사항 `pass`, 가설은 지지. `root_cause`는 그대로 null
- [x] 인계 카드: 확인된 사실, 불확실성, 남은 일
- [x] ASL에 데이터 승인과 GPU 승인 두 곳의 `waitForTaskToken`
- [ ] AWS Batch GPU (CARLA + 스택 + 사이드카), Step Functions 실제 실행

검증: 승인 없이 실행하면 409. `pytest tests/test_runner.py tests/test_asl.py`

### P3 기업 연동

- [ ] SIMPHERA, PrivateLink, 고객별 IAM/KMS, Jira·Slack·IDE
- 테넌트 칸과 토픽 정책은 P1 데모 표로만 있다
- 검증: `POST /api/v1/integrations/simphera/events` 와 권한 API가 501

## 여섯 계층

```mermaid
flowchart LR
  subgraph L1 [1 고객 연동 P3]
    SIL[SIMPHERA / CARLA]
    COLLAB[Jira / Slack]
  end
  subgraph L2 [2 오케스트레이션 P2]
    APIGW[API Gateway]
    EB[EventBridge]
    SQS[SQS + DLQ]
    SFN[Step Functions]
  end
  subgraph L3 [3 에이전트]
    LOG[로그 관리 에이전트 P0]
    POL[정책 브로커 P1]
    REPRO[재현 에이전트 P1]
    DIAG[원인 분석 에이전트 P1]
  end
  subgraph L4 [4 시뮬레이션 P2]
    BATCH[Batch GPU 스텁]
  end
  subgraph L5 [5 데이터]
    S3[S3 + KMS]
    RDS[RDS Postgres]
  end
  subgraph L6 [6 화면]
    WEB[Next.js]
    API[FastAPI]
  end
  SIL --> APIGW --> EB --> SQS --> SFN
  SFN --> LOG --> S3
  LOG --> REPRO --> DIAG
  REPRO -->|A2A| POL
  POL --> LOG
  SFN --> BATCH
  WEB --> API
  API --> RDS
  API --> S3
  DIAG --> COLLAB
```

| 계층 | 데모에서 도는 것 | 아직 스케치인 것 |
| --- | --- | --- |
| 1 고객 연동 | CARLA 런 폴더를 `POST /api/v1/demo/carla-run`으로 넣는다 | PrivateLink, SIMPHERA, Jira/Slack (`p3_enterprise`, `infra/.../01_integration`) |
| 2 오케스트레이션 | API가 ASL 상태 이름을 감사 로그에 남긴다 | API Gateway, EventBridge, SQS, Step Functions (`infra/.../02_orchestration`) |
| 3 에이전트 | 역추적, 결정적 재현·진단, 정책 브로커 | Fargate/Lambda 자리 (`infra/.../03_agentic`) |
| 4 시뮬레이션 | 순수 함수로 판단만 교체 | Batch 멀티 컨테이너 (`p2_verification/containers`, `04_simulation`) |
| 5 데이터 | SQLite 또는 Postgres 메타데이터, S3에 캡슐 | RDS Multi-AZ, 테넌트 KMS, Glacier IR 30일, CloudTrail (`05_data_security`) |
| 6 화면 | Next.js + FastAPI | CloudFront, WAF, ALB, Fargate (`06_presentation`) |

## 폴더

| 경로 | 역할 |
| --- | --- |
| `carla_capture/` | CARLA 0.9.15 녹화, 신호 추출, vendored MPC→LQR |
| `fixtures/carla_r00_0006_drift/` | 실제 CARLA 샘플 런. 레코더 파일은 없다 |
| `sim_stack/` | 예전 기구학 스탠드인. 데모 캡슐은 더 이상 이걸 쓰지 않는다 |
| `p0_capsule/` | 로그 관리 에이전트의 정렬, 역추적, 캡슐 JSON, S3 |
| `p1_investigation/` | 재현 에이전트, 원인 분석 에이전트, 결정적 정책 브로커 |
| `p2_verification/` | 승인 게이트가 쓰는 실행기, 인계 카드, ASL 상태 이름, Batch JSON |
| `p3_enterprise/` | SIMPHERA·고객 권한·알림 포트. 호출하면 미구현 |
| `sil_core/` | 테이블, 가설 전이, `root_cause` 가드 |
| `backend/` | FastAPI. 화면이 누르는 흐름 |
| `apps/web/` | 캡슐 목록, 작업공간, A2A, 인계 |
| `schemas/` | 캡슐·A2A·인계 카드 JSON 스키마 |
| `fixtures/aeb_cutin_137/` | 시나리오 설명. 신호는 실행할 때 생성 |
| `alembic/` | 메타데이터 리비전. 데모 기동도 `create_all`로 같은 모델을 만든다 |
| `infra/terraform/stacks/` | 계층별 Terraform. 적용하지 않는다 |
| `infra/terraform/statemachines/investigation.asl.json` | `waitForTaskToken` 두 곳 |
| `sil-failure-platform/` | 인지 프로세스 지연으로 SIL에서만 나는 AEB 충돌을, 로그로 캡슐을 만들어 로컬에서 다시 재현하는 독립 실험. 루트 패키지와 설치가 겹치지 않는다. 실행은 그 폴더의 README |

개념 초안의 에이전트와 코드:

- **로그 관리 에이전트** — `p0_capsule`이 캡슐을 만들고, A2A가 허용되면 새 리비전을 붙인다
- **재현 에이전트** — `p1_investigation/reproduction.py`
- **원인 분석 에이전트** — `p1_investigation/diagnosis.py` (인지·판단·제어·환경)
- **근거 검증·인계** — `p2_verification/handoff.py`
- **정책 브로커** — `p1_investigation/policy.py`. LLM이 아니다. 아키텍처의 송신측 권한 검사다

## sil-failure-platform

`sil-failure-platform/`는 위 데모와 별개의 Python 프로젝트다. 같은 인지·판단·제어를 로컬 기구학에서는 통과시키고, 백그라운드 CPU 부하로 인지가 월드 틱(`world.tick`)을 못 따라가면 판단이 낡은 거리를 다시 읽어 충돌하게 만든다. 조사 코드는 오라클을 보지 않고 실행 로그만으로 캡슐을 만든다. 설치와 테스트는 그 디렉터리 안에서 한다. GitHub Actions 워크플로는 루트의 `.github/workflows/sil-failure-platform.yml`이다.

## 실행

Python 3.11+ 와 Node 22.

```bash
python3 -m pip install -e ".[dev,demo]"
cd apps/web && npm install && cd ../..
bash scripts/demo.sh
```

브라우저에서 <http://127.0.0.1:3000>. **CARLA 런으로 캡슐 만들기**를 누르면 Overview / Signal Trace / Diagnosis / Experiments / Handoff 탭이 열린다. 기본 런은 샘플이다. 자기 PC에서 만든 폴더를 쓰려면 API를 띄우기 전에 `CARLA_RUN_DIR`을 그 폴더로 둔다.

### Windows에서 새 런 녹화

CARLA 0.9.15를 먼저 켠다. `C:\Users\omen\CARLA_0.9.15\CarlaUE4.exe`.

```powershell
cd <이 저장소>
powershell -ExecutionPolicy Bypass -File .\carla_capture\run_capture.ps1 -CarlaRoot C:\Users\omen\CARLA_0.9.15 -Out .\runs\run_137
$env:CARLA_RUN_DIR = (Resolve-Path .\runs\run_137)
```

스크립트는 `client.start_recorder('run_137.log', additional_data=True)`로 레코더를 열고, 전방 RGB를 프레임으로 남기고, MPC/LQR가 내는 조향·횡오차·브레이크·목표 속도를 틱마다 적는다. 맵 경로와 주변 차량 위치도 같이 쓴다. 끝난 뒤 `python -m carla_capture.extract .\runs\run_137`로 `capsule.json`을 만든다. 예외 없이 끝나도 차는 차선을 벗어날 수 있다.

같은 폴더에 `map.xodr`(`Map.to_opendrive()`)와 `poses.json`(매 틱 모든 차량의 월드 좌표)도 남는다. 이 두 파일이 있으면 CARLA 없이 esmini로 같은 장면을 다시 볼 수 있다.

### 클라우드 실험 (12-05): 로컬에선 통과, 클라우드에선 실패, 캡슐로 재현

`1205 클라우드 자료.pdf`의 설계를 따른다. 같은 커밋의 Perception·Planning·Control이 개발자 esmini에서는 **PASS**, 클라우드 SIL에서는 **FAIL**이다. 원인은 알고리즘이 아니라 실행 환경이다. 부하가 걸리면 Perception이 늦고, Planning은 마감을 넘기고, 새 메시지가 도착했는데도 예전 메시지를 계속 읽는다. 그래서 개발자가 로컬에서 그냥 돌리면 재현되지 않는다. 우리 제품은 실패에 영향을 준 **실행 맥락**만 캡슐에 담아 로컬 esmini에서 같은 실패를 다시 일으킨다.

| 폴더 | 역할 |
|---|---|
| `autonomy/` | 양쪽에서 같은 알고리즘. `interfaces.py`(ObjectState·PlanningInput·PlanningOutput), `perception.py`, `planning.py`(TTC·제동), `control.py`(PID) |
| `runtime/` | 시뮬레이터 시계와 별개로 도는 모듈 스케줄, 메시지 버스 |
| `telemetry/` | 공통 기록기. 문서의 필드(`scheduled_time`·`execution_start/end`·`publish/receive_time`·`consumed_message_id`·payload·state_snapshot) |
| `adapters/` | `esmini_adapter`(esmini), `replay_adapter`(캡슐 맥락 재생), `kinematic_adapter`(CI용 1차원 대역) |
| `evaluation/` | `workload_generator`(local / cloud_contention), `scenario_runner`, `failure_oracle` |
| `our_product/` | `signal_analyzer`, `evidence_agent`, `capsule_builder`, `replay_engine`(재현 에이전트), `verification` |

Inbox의 **클라우드 SIL 실패 가져오기**로 시작한다.

1. **SIL 실행**: 같은 커밋을 `cloud_contention` 부하로 돌린다. t≈12.1s 충돌.
2. **증거 에이전트**: 정답 없이 텔레메트리만 본다. "새 메시지가 있는데 P190을 27회 소비, 마감 초과 14회, Perception 지연 급증"을 찾고, 맥락 구간을 골라 캡슐을 만든다 (`var/capsules/capsule_RUN_…/`, 문서의 파일 구성).
3. **재현 에이전트**: 로컬 esmini에서 맥락 없이 돌리면 PASS, 캡슐 맥락으로 재생하면 같은 시각에 FAIL. 소비 메시지 82/82 일치.
4. **검증 실험**: 지연은 그대로 두고 최신 메시지를 소비하게 하면 PASS → 오래된 입력 소비가 원인 가설 지지, Perception 지연 단독은 기각. Planning에 150 ms 감시를 넣어도 PASS.
5. **인계**: 개발팀에 Planning 입력 경로 검토를 넘긴다. 원인 확정은 개발자가 한다.

```powershell
py -m evaluation.scenario_runner --workload local --play              # 로컬: PASS
py -m evaluation.scenario_runner --workload cloud_contention --play   # 클라우드 대역: FAIL
py -m evaluation.scenario_runner --timeline var\capsules\capsule_RUN_xxx\execution_timeline.json --play   # 캡슐 재생: FAIL
```

**누구에게 넘기나 — 타이밍 예산** (`our_product/timing_budget.py`). 클라우드에서 난 타이밍 실패는 두 종류다. 차량 ECU에서도 생길 수 있는 지연에 소프트웨어가 못 견뎠으면 **코드 결함 → 개발팀**, 실제 차에서는 생기지 않을 클라우드 지연이면 **환경 문제 → SIL 팀**. 환경 쪽 지표(Perception 지연, Planning 시작 지연·실행 시간, 도착해 있던 최신 입력의 나이)를 ECU 예산과 비교하고, 소프트웨어가 고른 입력의 나이는 따로 본다. 검증 실험 `budget-clamp`(환경 지연만 예산 안으로 줄여 재생)가 이 판정을 실험으로 확인한다. Inbox의 **클라우드 과부하 실패**가 SIL 팀 경로다. 예산 값은 데모용 자리 표시자이고 프로젝트의 실제 ECU 사양으로 바꿔야 한다.

**LLM 조사 에이전트** (`our_product/llm_investigator.py`). API 서버 환경에 `OPENAI_API_KEY`가 있으면 캡슐을 만들 때 OpenAI 모델(기본 `gpt-5.4-mini`, `OPENAI_MODEL`로 변경)이 증거 도구를 직접 골라 부르고 분류·인계 대상·가설을 낸다. 필수 도구를 안 부르거나 구간이 실패 시각을 포함하지 않으면 제출을 반려한다. 인계 경로는 규칙(타이밍 예산)이 정하고, 모델 판정이 다르면 불일치로 표시한다. 키가 없거나 호출이 실패하면 규칙 기반 에이전트만 돈다. 테스트는 키를 쓰지 않는다.

**LLM 재현 에이전트** (`our_product/llm_reproducer.py`). 같은 키가 있으면 재현 단계에서 모델이 이 PC의 시뮬레이터 작업을 도구로 골라 돌린다: 맥락 없는 로컬 재실행, 캡슐 맥락 재생(그대로 / 최신 메시지 소비 / 오래된 입력 감시 / 예산 안 지연), 소비 메시지 일치 확인. 로컬에서 왜 안 났는지 설명하고 재현 여부를 낸다. 판정은 수치 규칙(재생 FAIL, 클라우드와 ±0.1 s)과 대조하고, 다르면 규칙을 유지한다. 두 LLM 에이전트는 `our_product/llm_agent.py`의 같은 도구 호출 루프를 쓴다.

**한계**: 지금 "클라우드"는 실제 AWS CARLA가 아니라 esmini에 클라우드 부하 워크로드를 건 대역이다. CARLA adapter가 같은 텔레메트리 기록기로 실제 타이밍을 남기면 그걸로 바꾼다. 부하 구간(9.55–10.95s)과 판단 임계값은 "로컬은 여유 있게 통과, 부하에선 접촉"이 되도록 맞춘 값이다. 레이턴시 숫자도 측정값이 아니라 워크로드가 만든 값이다. 실측하려면 모듈을 별도 프로세스로 띄우고 같은 기록기로 로컬·클라우드 분포(p50/p95/p99)를 비교해야 한다.

### 레이턴시 실측: 로컬과 클라우드의 차이

재현 데모의 레이턴시는 워크로드가 만든 값이다. 실제 차이를 제시하려면 재야 한다. `runtime/process_runtime.py`는 Perception과 Planning을 **별도 OS 프로세스**로 띄우고, 월드(esmini)는 메인 프로세스에서 실제 시간에 맞춰 돈다. Planning 안의 수신 스레드가 메시지가 도착하는 순간 시각을 찍는다. 모든 시각은 `time.perf_counter_ns()`(Windows QPC / Linux CLOCK_MONOTONIC, 프로세스 간 공통)이고, 두 프로세스가 준비됐다고 알린 뒤에 시간 0을 잡아 기동 시간이 지연으로 섞이지 않는다.

```powershell
py -m evaluation.latency_bench --label laptop --runs 5
py -m evaluation.latency_bench --label laptop_stress --runs 5 --stress 44
py -m our_product.latency_report var\latency\laptop.json var\latency\laptop_stress.json
```

결과는 웹의 **Latency** 화면에도 나온다. 클라우드 쪽은 CARLA 노드에서 같은 명령(`--simulator carla`, `adapters/carla_adapter.py`, 이 PC에서는 실행해 보지 못함)으로 만든 파일을 `var/latency/`에 넣으면 같은 표에 열이 추가된다. 시나리오가 말썽이면 CARLA와 로그 수집을 띄워 둔 채 `--simulator kinematic`으로 재도 노드의 실제 부하 아래 모듈 지연이 나온다.

### AEB 끼어들기 데모: esmini로 실패 → 재현 → 검증

CARLA 없이 노트북 한 대로 인계 흐름 전체를 실제로 돌린다. esmini는 [릴리스](https://github.com/esmini/esmini/releases)의 `esmini-demo_Windows.zip`을 풀어 두고 API를 띄우기 전에 `ESMINI_HOME`을 둔다.

```powershell
$env:ESMINI_HOME = "C:\tools\esmini-demo"
```

1. **SIL 실행** — Inbox의 **SIL 실패 가져오기 · AEB**. API가 클라우드 SIL 잡 대신 esmini를 헤드리스로 돌린다. 앞차가 12 m 앞으로 끼어들어 6 m/s²로 서고, 자차는 버그 있는 판단 함수(`sim_stack.aeb.planning_buggy`, 15 m 안 급감속에 3.0 m/s²만 냄)가 몬다. t=12.4s 충돌이 캡슐이 된다. 캡슐에는 `.xosc` 시나리오가 같이 들어간다.
2. **재현** — 받은 개발자가 **재현 실행**. 같은 시나리오를 이 머신의 esmini로 세 번 다시 돌려 SIL 충돌 시각과 비교한다 (12.4s vs 12.4s, 3/3). **esmini 창으로 보기**는 같은 실행을 창으로 띄운다.
3. **원인 분석 → 검증 실험** — 판단 함수만 참조 버전으로 바꾼 실험을 승인하고 실행한다. esmini에서 충돌이 사라지면 PASS, 판단 가설이 지지로 바뀐다. **esmini로 보기**로 피하는 장면을 띄운다.
4. **인계** — 사실·불확실성·남은 일을 개발팀으로 넘긴다. 원인 확정은 개발자가 한다.

같은 실행을 터미널에서:

```powershell
py -m sim_stack.esmini_aeb --play
py -m sim_stack.esmini_aeb --play --planning reference
```

`ESMINI_HOME`이 없으면 API는 예전처럼 기구학 스탠드인(`sim_stack.aeb`)으로 돈다. 테스트도 그 경로다.

### 재현 에이전트: CARLA 실패를 로컬 esmini에서 다시 일으키기

클라우드(SIL)는 CARLA로, 개발자 PC는 esmini로 돈다. 차량 모델이 달라 같은 스택·같은 fault여도 실패 시점이 조금 움직일 수 있다. 재현 에이전트(`p1_investigation/carla_reproduction.py`)는 그 차이를 재서 보고한다.

1. `inspect_run` — 런 폴더에 `map.xodr`·`poses.json`·`map.json` 경로·`manifest.json`이 있는지 본다.
2. `request_inputs` — 없으면 SIL에 A2A로 요청하고 멈춘다 (샘플 R00-0006-drift가 이 경우).
3. `rerun_on_esmini` — vendored MPC→LQR 스택을 같은 도로·경로·시작 자세·fault로 esmini에서 닫힌 루프로 다시 돌린다 (`carla_capture/esmini_closed_loop.py`). 자차는 스택의 VehicleParams로 만든 선형 동역학 자전거 모델, 주변 차는 녹화 궤적을 따라간다.
4. `compare` — MPC→LQR 인계 시각·사유, 최대 횡오차, fault 전 추종 오차 차이.
5. 차이가 허용(±0.5s)을 넘으면 스스로 더 돌린다: `rerun_without_fault`(로컬 플랜트만으로도 벗어나는지), `rerun_with_tyre_scale`(CARLA 타이어 마찰 배율을 적용하면 차이가 줄어드는지).
6. `explain_gap` — 숫자에 맞는 차이 원인 후보를 적는다.

캡슐 화면의 **재현** 탭에서 **재현 에이전트 실행**. 터미널에서는:

```powershell
py -m p1_investigation.carla_reproduction .\runs\run_137 --esmini $env:ESMINI_HOME
py -m carla_capture.esmini_closed_loop .\runs\run_137 --play
```

새 캡처가 오기 전에는 `py -m tests.carla_like_run <폴더>`로 esmini 도로 위 합성 런을 만들어 돌려볼 수 있다. 합성 런의 "CARLA" 틱은 타이어 강성을 마찰 배율만큼 줄인 같은 닫힌 루프다. 규칙 기반이며 LLM 호출은 없다. 스택은 `numpy`·`scipy`가 필요하다 (`pip install -e ".[sim]"`).

### 받은 런을 esmini로 재현 (개발팀 엔지니어 쪽)

시뮬 팀(CARLA PC)이 만든 런 폴더를 받아 노트북에서 돌린다. CARLA는 필요 없다. esmini는 [릴리스](https://github.com/esmini/esmini/releases)의 `esmini-demo_Windows.zip`을 풀어 둔다.

```powershell
$env:ESMINI_HOME = "C:\tools\esmini-demo"
py -m carla_capture.to_esmini .\runs\run_137 --from 35 --to 45 --play
```

`runs\run_137\esmini\replay.xosc`가 생기고 esmini 창이 뜬다. 모든 차량이 녹화된 위치를 시간대로 따라간다. 다시 시뮬레이션하지 않고 그때 일어난 일을 보여준다. 시나리오 0초는 CARLA `--from` 시각이다. CARLA 좌표는 왼손 좌표계라 y와 yaw 부호를 뒤집는다. 샘플 런(`fixtures/carla_r00_0006_drift`)에는 두 파일이 없어서 재현할 수 없다.

`scripts/demo.sh`는 포트 9000에 S3 API(moto)를 띄운다. Docker가 있으면 MinIO와 Postgres로 같은 API를 띄울 수 있다.

```bash
docker compose up --build
```

Compose의 서명 URL은 브라우저가 `localhost:9000`으로 열도록 `S3_PUBLIC_ENDPOINT_URL`을 쓴다. 이 환경에서는 Docker 없이 moto 경로만 확인했다.

테스트:

```bash
pytest -q
```

Terraform은 계층마다 `terraform init -backend=false && terraform validate` 만 한다. AWS에 적용하지 않는다.

## 구현과 스텁

| | 로컬 데모 | 없는 것 |
| --- | --- | --- |
| 실패 로그 | 샘플은 실제 CARLA 틱·전방 프레임. 새 런은 `run_capture.py` | 이 머신에서 CARLA 실행, 샘플의 레코더 파일 |
| 역추적·그래프·시계 정렬 | 의존 그래프를 걷는다 | — |
| 객체 저장 | boto3 → MinIO 또는 moto. 15분 서명 | 고객 버킷, KMS |
| 메타데이터 | SQLAlchemy. 리비전·스냅샷·감사는 수정 불가 | 운영 RDS |
| 재현·진단 | 규칙. 정답은 로그 안에 있다 | Bedrock, esmini |
| 정책 | 토픽 표. 표준/기밀/미기록/테넌트/역할 | 고객 IAM |
| GPU 재실행 | 참조 판단 함수. 응답에 `local-stub` | Batch, GPU |
| 승인 | DB의 task token. 없으면 409 | Step Functions 실행 |
| 인계 | 카드 JSON | Jira, Slack, IDE |
| SIMPHERA | 501 | PrivateLink |

판정 `fail`은 요구사항이 깨졌다는 뜻이다. 재현 실험의 `fail`은 충돌이 다시 났다는 뜻이지, 재현이 실패했다는 뜻이 아니다. 재현 실패와 해시 불일치(실행 오류)는 재현 결과 필드로 구분한다.

`root_cause`는 에이전트가 채우지 않는다. 인계 화면에서 개발자가 확인을 켜야 하고, 가설이 지지 상태일 때만 기록된다.

## 데이터 모델 한 줄

캡슐 신원은 바뀌고, 리비전과 환경 스냅샷은 불변이다. 추가 자료는 다음 리비전이다. 가설은 위의 다섯 상태. 실험은 `execution_status`와 `verdict`가 따로다. 자세한 칸은 `docs/data-model.md`.

## 테스트가 잠그는 것

- 정책: 허용 시 TTL 900초, 기밀·미기록·범위 밖은 승인, 테넌트·역할·시간 오류는 거절
- P0: 그래프가 간선을 따르고, 캡슐 JSON이 S3 키 `demo/{id}/rev/1/capsule.json`에 있다
- 흐름: 재현 → revision 2(리비전 1은 그대로) → 진단 → 무승인 실행 409 → 승인 → `pass` → `root_cause`는 null → 인계 카드 → 개발자 확정
