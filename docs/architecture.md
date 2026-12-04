# 계층과 폴더

README의 그림과 같다. Terraform은 `infra/terraform/stacks`에 계층마다 하나씩 있고, `terraform validate`만 통과하면 된다. 적용하지 않는다.

로컬 프로세스는 Step Functions를 해석하지 않는다. API가 남기는 `asl_state`가 `infra/terraform/statemachines/investigation.asl.json`의 상태 이름과 같다. 대기 상태는 `WaitForDataApproval`, `WaitForGpuApproval`이고 둘 다 `waitForTaskToken`이다.

객체 키는 `{tenant}/{capsule_id}/raw/log.json`, `{tenant}/{capsule_id}/rev/{n}/capsule.json`, `{tenant}/{capsule_id}/raw/camera.json`이다.
