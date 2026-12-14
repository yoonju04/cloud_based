# AWS 1단계 배포 (ECS Fargate · RDS · S3 · SQS · Bedrock)

지금 PC에서 Docker로 돌리던 구성(`pipeline/docker-compose.yml` + `apps/web`)을 **그대로** AWS에 올리는 폴더예요.
로직은 바꾸지 않고, 큐와 저장소 연결만 AWS 서비스로 바꿨어요.

> `infra/terraform/` (stacks 01~06)는 예전 설계(p1/p2, Step Functions) 스케치라서 건드리지 않았어요.
> 이 폴더는 그와 별개로, 지금 코드(`pipeline/handoff`)를 바로 배포하는 독립된 Terraform 루트예요.
> 2단계(API Gateway, Step Functions, AgentCore 등)로 갈 때 저 스케치를 참고하면 돼요.

## Terraform이 뭐예요?

AWS 콘솔에서 서버·DB를 하나씩 클릭해서 만드는 대신, "이런 걸 만들어 줘"를 `.tf` 파일에 적어 두는 도구예요.

- `terraform apply`: 파일에 적힌 대로 AWS에 만들거나 고쳐요. 실행 전에 무엇을 만들지 보여주고 `yes`를 물어봐요.
- `terraform destroy`: 만든 걸 전부 지워요. 데모가 끝나면 이걸로 비용을 멈춰요.
- **state(상태 파일)**: Terraform이 "내가 뭘 만들었는지" 적어 두는 파일이에요. 잃어버리지 않게 S3 버킷에 저장해요(`bootstrap-state` 스크립트가 만들어 줘요).

## 무엇이 무엇으로 바뀌나

| 로컬 (docker-compose) | AWS | 하는 일 |
|---|---|---|
| `api` 컨테이너 | **ECS Fargate** 서비스 `api` | FastAPI (`python -m handoff.api`). 서버 관리 없이 컨테이너만 실행 |
| `worker` 컨테이너 | ECS Fargate 서비스 `worker` | 큐에서 케이스를 꺼내 조사 에이전트·재현 실험 실행 |
| `npm run dev` (apps/web) | ECS Fargate 서비스 `web` | Next.js 화면 |
| localhost 포트 | **ALB** (로드밸런서) | 인터넷 주소 하나. `/v1/*`는 API로, 나머지는 웹으로 보냄 |
| Postgres | **RDS Postgres 16** (db.t4g.micro) | 케이스·진단·감사 로그 DB. 행 단위 보안(RLS) 그대로 |
| MinIO | **S3** 버킷 | 캡슐 파일(텔레메트리, manifest) 저장 |
| (로컬 `var/objects`) | **S3** 영상 버킷 (비공개) | 모든 시뮬레이터 실행이 자동으로 찍은 MP4 + frames.json + run.json. 브라우저는 API가 주는 presigned URL(1시간)로 받아요 |
| Redis 큐 | **SQS** + **DLQ** | 조사 작업 큐. 3번 실패한 작업은 DLQ(실패함)로 |
| 코드 속 비밀번호 | **Secrets Manager** | DB 접속 주소·비밀번호 |
| `HANDOFF_LLM_PROVIDER=mock` | **Bedrock** (Claude Haiku 4.5) | 조사 에이전트의 LLM |
| 터미널 로그 | **CloudWatch Logs** `/ecs/handoff` | 컨테이너 로그 |
| 로컬 이미지 | **ECR** | Docker 이미지 저장소 |
| — | **VPC** (공개 서브넷 2개, NAT 없음) | 네트워크. NAT(월 ~$32)를 안 쓰려고 태스크에 공인 IP를 주고, 보안그룹으로 ALB에서 오는 요청만 받게 막음 |
| — | **IAM 역할** | 컨테이너가 S3·SQS·Bedrock만 쓸 수 있게 하는 권한 |

코드에서 바뀐 것(환경변수로 선택, 로컬 compose는 그대로 동작):

- `HANDOFF_QUEUE_BACKEND=sqs` + `SQS_QUEUE_URL` / `SQS_DLQ_URL` → `SQSQueue`
- `HANDOFF_OBJECT_STORE=s3` → 진짜 S3 (키 없이 태스크 역할 권한 사용)
- `HANDOFF_APP_DB_PASSWORD` → RLS용 `handoff_app` 계정 비밀번호. RDS 관리자 계정은 슈퍼유저가 아니라서, 재시작할 때 예전 코드가 `ALTER ROLE ... NOSUPERUSER`에서 실패하던 걸 고쳤어요.
- `BEDROCK_MODEL_ID`, `BEDROCK_REGION` → Bedrock 모델과 리전
- 재현 실험은 컨테이너 안에서 **Python 시뮬레이터**(`HANDOFF_SIM_BACKEND=python`)를 써요.
- `HANDOFF_VIDEO_BUCKET` → 영상 버킷. `GET /v1/videos/{id}`가 presigned URL로 307 리다이렉트해요(로컬은 같은 주소에서 Range 스트리밍).
- `HANDOFF_RENDER_VIDEOS=auto` → 케이스가 열릴 때(v1)와 서버 재실행 뒤마다, 그 버전의 코드를 컨테이너 안에서 **esmini로 한 번 더 돌려** 영상으로 찍어요. GPU 없이 Xvfb + Mesa(소프트웨어 렌더링) + ffmpeg. 이미지에 esmini v3.12.1 Linux 릴리스가 들어가요(이미지가 수백 MB 커져요). 화면의 영상에는 "esmini 자동 렌더러"라고 표시돼요. 판정(PASS/FAIL)은 여전히 Python 시뮬레이터 결과예요.
- CARLA 영상은 CARLA가 도는 곳(지금은 테스트 PC, 나중에 GPU EC2)에서 `rerun_local --backend carla` / `record_carla`가 실행할 때마다 자동으로 찍어 결과 파일에 같이 넣거나 `POST /v1/videos`로 올려요. GPU EC2 러너에서도 같은 코드가 그대로 돌아요.
- 영상 저장소가 비어 있으면 `fixtures/videos`의 CARLA 러너 녹화 8개(두 시나리오 × 4개 코드)를 처음 데이터로 넣어요("초기 데이터"로 표시).

## 준비물 (한 번만)

1. **AWS 계정**: https://aws.amazon.com 에서 가입(카드 필요).
2. **IAM 사용자 + 액세스 키**: 콘솔 → IAM → Users → Create user. 데모용이면 `AdministratorAccess` 정책을 붙이는 게 제일 간단해요. 만든 뒤 Security credentials → Create access key (CLI용).
3. **예산 알림**(권장): 콘솔 → Billing → Budgets → 월 $50 같은 알림 만들기.
4. **설치** (Windows):
   - AWS CLI v2: `winget install Amazon.AWSCLI`
   - Terraform 1.10 이상: `winget install Hashicorp.Terraform`
   - Docker Desktop: `winget install Docker.DockerDesktop` (설치 후 실행해 두기)
   - 새 PowerShell 창을 열고 확인: `aws --version`, `terraform version`, `docker version`
5. **로그인**: `aws configure` → 액세스 키, 시크릿 키, 리전 `us-east-2`, 출력 `json`. 확인: `aws sts get-caller-identity`
6. **Bedrock 모델 사용**: 콘솔 → Amazon Bedrock (리전 us-east-2) → Model catalog에서 Claude Haiku 4.5를 열어 사용 가능한지 확인해요. Anthropic 모델은 처음 쓸 때 사용 목적 양식을 내야 할 수 있어요. 정확한 모델 ID(`us.anthropic.claude-haiku-4-5-20251001-v1:0` 같은 inference profile ID)도 여기서 확인하고, 다르면 아래 `bedrock_model_id`를 바꿔요.

7. **내 IP 확인**: https://checkip.amazonaws.com 에 나오는 주소예요. 아래 `allowed_cidrs`에 `/32`를 붙여 넣어요. HTTPS·로그인이 없어서 이 값이 없으면 배포가 멈추게 해 두었어요(`0.0.0.0/0`, 즉 모두에게 열기는 거부).

## 배포 순서 (PowerShell, 레포 루트에서)

```powershell
cd <레포 폴더>                   # 예: C:\Users\<이름>\dev\cloud_based
git checkout aws-phase1
cd infra\aws-phase1\scripts

# (처음 한 번) 스크립트 실행 허용
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

# 0) 설정 파일 만들기: allowed_cidrs에 내 IP/32 넣기 (필수)
Copy-Item ..\terraform\terraform.tfvars.example ..\terraform\terraform.tfvars
notepad ..\terraform\terraform.tfvars

# 1) Bedrock이 내 계정에서 호출되는지 먼저 확인 ("ok"가 나오면 성공)
.\bedrock-check.ps1

# 2) Terraform 상태 버킷 만들기 + terraform init (계정당 한 번)
.\bootstrap-state.ps1

# 3) 배포: ECR 생성 → 이미지 빌드·푸시 → 전체 apply → 서비스 안정화 대기
#    중간에 Terraform이 만들 목록을 보여주면 yes 입력. 첫 배포는 RDS 때문에 15~20분.
.\deploy.ps1

# 끝나면 "ready: http://handoff-alb-....elb.amazonaws.com" 이 출력돼요. 브라우저로 열기.
```

macOS/Linux/WSL이면 같은 이름의 `.sh` 스크립트를 쓰면 돼요 (`./bedrock-check.sh`, `./bootstrap-state.sh`, `./deploy.sh`).

설정은 `terraform\terraform.tfvars`에서 바꿔요. 리전·프로젝트 이름은 환경변수(`$env:AWS_REGION`, `$env:PROJECT`)로 바꿔요.

- Bedrock이 아직 안 되면: `terraform.tfvars`에 `llm_provider = "mock"` 넣고 다시 `.\deploy.ps1`. 모델 호출 없이 데모가 돌아가요.
- 다른 곳(발표장 와이파이 등)에서 열어야 하면: 그곳 IP를 `allowed_cidrs`에 추가하고 `.\deploy.ps1`을 다시 실행해요. IP는 여러 개 넣을 수 있어요.
- 모델: 기본은 Claude Haiku 4.5예요. Bedrock 승인이 나면 `bedrock_model_id`만 바꿔서 opus/sonnet 5.5와 비교할 수 있어요(권한은 Anthropic 모델 전체에 열려 있어요).

코드를 고친 뒤 다시 올릴 때도 `.\deploy.ps1` 한 번이면 돼요(새 이미지 태그로 ECS가 교체돼요).

## 데모 일정 (12월 15일 저녁)

켜 두는 동안 하루 약 $3씩 나가요. 첫 배포는 한두 군데 막힐 수 있어서 하루 여유를 두는 게 좋아요.

| 언제 | 할 일 |
|---|---|
| 12/14 | `.\deploy.ps1`로 첫 배포. 케이스 하나로 큐 → worker → Bedrock까지 확인 |
| 12/15 낮 | 발표장 IP를 `allowed_cidrs`에 추가하고 `.\deploy.ps1` 다시 실행 |
| 12/15 저녁 | 데모 |
| 12/15 데모 직후 | `.\destroy.ps1`로 전부 삭제 (비용 멈춤) |

## 데모 해보기

1. 브라우저에서 출력된 주소를 열어요.
2. **Runs** 화면에서 SIMPHERA 런(`cut_in_carla_sil` 등)을 눌러 케이스를 만들어요. 큐(SQS) → worker → Bedrock 조사 → 결과가 화면에 나타나요.
3. PC에서 픽스처를 직접 넣을 수도 있어요 (pipeline 폴더, Python 패키지 설치된 상태):
   `python -m handoff.cli ingest fixtures/capsules/cut_in_gap_m_14_seed1 --api http://<ALB주소>`

## 문제 생겼을 때

- 로그 보기: `aws logs tail /ecs/handoff --since 15m --follow` (`api/`, `worker/`, `web/` 접두사로 구분)
- 서비스 상태: 콘솔 → ECS → Clusters → handoff → Services → Events 탭
- 실패한 작업: 콘솔 → SQS → `handoff-events-dlq` → Send and receive messages → Poll (`dlq_reason`에 에러가 적혀 있어요)
- 컨테이너 안에 들어가기: `aws ecs execute-command --cluster handoff --task <태스크ID> --container worker --interactive --command sh` (Session Manager 플러그인 필요)

## 대략적인 비용 (us-east-2, 켜 두면)

| 항목 | 월 |
|---|---|
| ALB | ~$18 |
| Fargate (api 1vCPU/2GB, worker 1/2GB, web 0.25/0.5GB — esmini 영상 렌더링 때문에 api·worker를 두 배로) | ~$80 |
| 공인 IPv4 (태스크 3 + ALB 2) | ~$18 |
| RDS db.t4g.micro + 20GB | ~$14 |
| S3, SQS, ECR, Secrets Manager, CloudWatch | ~$2 |
| Bedrock (Haiku, 데모 수십 건) | 몇 센트~$1 |
| **합계** | **약 $125/월 ≈ 하루 $4** (`render_videos=false`에 api/worker를 512/1024로 되돌리면 약 $90) |

프리 티어(가입 12개월 등)면 RDS·ALB 일부가 무료일 수 있어요. 데모가 끝나면 바로 지우는 게 제일 싸요.

## 지우기

```powershell
cd infra\aws-phase1\scripts
.\destroy.ps1      # yes 입력. DB, 버킷 내용, 이미지까지 전부 삭제
```

Terraform 상태 버킷(거의 0원)은 남겨 둬요. 지우고 싶으면 스크립트가 마지막에 알려주는 명령을 쓰면 돼요.

## 아직 검증 안 된 것

- 실제 AWS 계정에 `terraform apply`는 아직 안 해봤어요(`terraform validate`까지만). 첫 배포에서 권한·네트워크 문제가 몇 개 나올 수 있어요.
- Bedrock 실제 호출은 이번이 처음이에요. `bedrock-check`로 먼저 확인하고, 에이전트가 기대하는 JSON 형식을 모델이 잘 지키는지는 배포 후 케이스 하나로 확인해야 해요.
- 재현 실험은 Python 시뮬레이터로 돌아요. 결과가 PC의 esmini 결과와 다를 수 있어요.
- 영상 버킷·esmini 렌더링이 들어간 Docker 이미지는 아직 빌드해 보지 않았어요. 같은 렌더링 코드는 Linux 박스(Xvfb + Mesa, GPU 없음)에서만 확인했어요. Fargate 1 vCPU에서 영상 하나에 걸리는 시간도 아직 재 보지 않았어요.
- HTTPS·로그인이 없어요(HTTP 주소만). 그래서 `allowed_cidrs`를 필수로 두었어요.
- `/latency`, `/legacy` 화면은 예전 backend(`/api/*`)를 불러서 AWS에서는 열리지 않아요. 데모는 Inbox·Runs·케이스 화면으로 해요.


## CARLA 실행기 토큰 (선택)

1단계 코드 인계·새 버전은 CARLA 작업 큐에 들어가고, GPU가 있는 실행기(지금은 사내 PC, 나중에 AWS GPU 서버)가 가져가서 실제 CARLA로 돌려요
(runner/README.md). 실행기를 AWS의 API에 붙이려면 배포 전에 토큰을 넘기세요. 값은 runner/runner.env.local의 HANDOFF_RUNNER_TOKEN과 같아야 해요.

    $env:TF_VAR_runner_token = (Get-Content runner\runner.env.local | Select-String '^HANDOFF_RUNNER_TOKEN=').ToString().Split('=',2)[1]

설정하면 Secrets Manager 비밀 1개(약 $0.40/월)가 생기고 API 태스크에 HANDOFF_RUNNER_TOKEN으로 들어가요. 비워 두면 아무것도 안 생기고 실행기 엔드포인트는 503을 돌려줘요.
