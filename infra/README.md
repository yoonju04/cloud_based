# 인프라 스케치

`infra/terraform/stacks`는 계층별 루트 모듈이다. 서로 상태를 공유하지 않는다. 원격 상태 연결은 나중에.

```bash
terraform -chdir=infra/terraform/stacks/02_orchestration init -backend=false
terraform -chdir=infra/terraform/stacks/02_orchestration validate
```

상태 기계 정의는 `infra/terraform/statemachines/investigation.asl.json`이다. 로컬 데모는 이 정의를 실행하지 않는다.

Batch에 올리고 싶은 세 컨테이너 모양은 `p2_verification/batch_job_definition.json`이다. Terraform의 job definition은 아직 단일 컨테이너 자리다.

## 지금 코드를 실제로 배포하려면

이 스케치와 별개로, 현재 `pipeline/handoff` + `apps/web`을 그대로 올리는 1단계 루트는 [`infra/aws-phase1/`](aws-phase1/README.md)이다 (ECS Fargate, RDS, S3, SQS, Bedrock).
