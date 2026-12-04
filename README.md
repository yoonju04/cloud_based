# SIL 실패 재현·인계 에이전트

SIL에서 난 실패를, 로그를 통째로 넘기는 대신 **Investigation Capsule**로 묶어 개발팀이 재현과 원인 후보 조사부터 시작하게 하는 클라우드 데모 골격이다. 제품이 아니며, GPU도 AWS도 호출하지 않는다.

기준 문서는 개념 초안 `SIL 실패 재현·인계 에이전트`(2026-12-03)다. AWS 6계층은 `architecture` 노트를 따른다. 캡슐 설계 PDF는 초안이 말하지 않는 데이터 모델(가설 상태의 `proposed`/`testing`, 실행 상태와 판정의 분리, 확정 전 `root_cause = null`, 리비전 불변)에만 쓴다. 둘이 다르면 개념 초안을 따른다. 설계 PDF의 MVP 우선순위는 쓰지 않고, 아래 P0–P3를 따른다.

## 데모 시나리오

AEB 끼어들기 #137. `REQ-AEB-012` "끼어든 차와 충돌하지 않을 것". 자차 60 km/h, 간격 12 m, 앞차 감속 6 m/s², 시드 4821. 합성 로그의 충돌은 **12.4초**. 심어 둔 버그는 판단 모듈이 "15 m 미만 + 급감속"에서 필요 감속 6.5 대신 **3.0**을 내는 것이다. 로컬 재현 스탠드인은 차량 간격이 조금 달라 **12.5초**, 3/3으로 같은 실패가 난다.

## P0–P3

체크는 이 저장소의 로컬 데모에서 확인되는 범위다.

### P0 증거 추출과 Capsule

방대한 로그 분석과 인계를 줄이는 단계. 로컬에서 끝까지 돈다.

- [x] 합성 실패 로그 (CARLA 실주행 대신 `sim_stack`)
- [x] 모듈 의존 그래프: 센서·환경 → 인지 → 판단 → 제어 → 차량 → 요구사항
- [x] 충돌 신호에서 상류 토픽을 역추적하고, 센서 시계를 시뮬 시계로 정렬
- [x] 실패 앞 5초·뒤 2초 캡슐 JSON, 초기 가설(검증 전), `root_cause = null`
- [x] 원본 로그와 캡슐을 S3 API에 저장 (Compose는 MinIO, `make demo`는 moto)
- [x] 개발자 패키지와 15분 서명 URL
- [ ] 실제 MCAP, 실제 CARLA

검증: 캡슐의 구간이 7.4–14.4초이고, `raw.camera`는 빠지며, 판단 이상이 초기 가설이 된다. `pytest tests/test_backtrace.py tests/test_api_flow.py::test_p0_writes_capsule_json_to_s3_and_leaves_root_cause_null`

### P1 재현과 진단

실패를 재현하고 원인 후보를 가리는 단계. 에이전트는 결정적이다. Bedrock을 부르지 않는다.

- [x] 재현 에이전트: 해시 확인, 녹화 입력으로 판단 함수 재생, 기구학 재실행 3/3, 실행 오류와 재현 실패를 구분
- [x] 재현 에이전트가 앞 10초를 A2A로 요청 → 로그 관리 에이전트가 정책 확인 후 revision 2
- [x] 원인 분석 에이전트(오케스트레이터)와 인지·판단·제어·환경 협력 에이전트
- [x] 가설 상태 `proposed`(검증 전) / `testing`(실험 중) / `supported`(지지) / `rejected`(기각) / `inconclusive`(미정)
- [x] 실험의 실행 상태와 요구사항 판정(`pass` / `fail` / `invalid`)을 분리
- [ ] esmini, Bedrock AgentCore

검증: 재현 결과는 "12.4초 vs 12.5초, 3/3". 확장 뒤에는 환경 가설이 기각되고 판단은 검증 전으로 남는다. `pytest tests/test_api_flow.py tests/test_policy.py`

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
| 1 고객 연동 | 합성 실패를 `POST /api/v1/demo/aeb-137`로 넣는다 | PrivateLink, SIMPHERA, Jira/Slack (`p3_enterprise`, `infra/.../01_integration`) |
| 2 오케스트레이션 | API가 ASL 상태 이름을 감사 로그에 남긴다 | API Gateway, EventBridge, SQS, Step Functions (`infra/.../02_orchestration`) |
| 3 에이전트 | 역추적, 결정적 재현·진단, 정책 브로커 | Fargate/Lambda 자리 (`infra/.../03_agentic`) |
| 4 시뮬레이션 | 순수 함수로 판단만 교체 | Batch 멀티 컨테이너 (`p2_verification/containers`, `04_simulation`) |
| 5 데이터 | SQLite 또는 Postgres 메타데이터, S3에 캡슐 | RDS Multi-AZ, 테넌트 KMS, Glacier IR 30일, CloudTrail (`05_data_security`) |
| 6 화면 | Next.js + FastAPI | CloudFront, WAF, ALB, Fargate (`06_presentation`) |

## 폴더

| 경로 | 역할 |
| --- | --- |
| `sim_stack/` | 끼어들기 기구학과 판단 버그/참조 함수. CARLA가 아니다 |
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

개념 초안의 에이전트와 코드:

- **로그 관리 에이전트** — `p0_capsule`이 캡슐을 만들고, A2A가 허용되면 새 리비전을 붙인다
- **재현 에이전트** — `p1_investigation/reproduction.py`
- **원인 분석 에이전트** — `p1_investigation/diagnosis.py` (인지·판단·제어·환경)
- **근거 검증·인계** — `p2_verification/handoff.py`
- **정책 브로커** — `p1_investigation/policy.py`. LLM이 아니다. 아키텍처의 송신측 권한 검사다

## 실행

Python 3.11+ 와 Node 22.

```bash
python3 -m pip install -e ".[dev,demo]"
cd apps/web && npm install && cd ../..
bash scripts/demo.sh
```

브라우저에서 <http://127.0.0.1:3000>. "AEB #137 캡슐 만들기" 다음 작업공간에서 **재현 에이전트 → 원인 분석 → GPU 재실행 승인 → 비교 실험 실행 → 인계 카드** 순서로 누른다. A2A 화면에서 `raw.camera`는 승인 대기, 기록에 없는 맵은 승인해도 바이트가 없다.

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
| 실패 로그 | 결정적 기구학, MCAP처럼 보이는 JSON | CARLA, 실제 MCAP |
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
