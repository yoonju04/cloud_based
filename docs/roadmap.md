# 모듈 지도

README의 P0–P3와 같은 단계다. 여기에는 어느 파일이 그 단계인지 적는다.

| 단계 | 들어가는 곳 | 확인 |
| --- | --- | --- |
| P0 | `sim_stack/aeb.py`, `p0_capsule/graph.py`, `p0_capsule/align.py`, `p0_capsule/package.py`, `p0_capsule/store.py` | 역추적이 간선을 제거하고 신호가 빠지는지, 캡슐이 S3에 쓰이는지 |
| P1 | `p1_investigation/reproduction.py`, `diagnosis.py`, `policy.py`, `backend/service.py`의 재현·진단·A2A | 12.4 대 12.5, 3/3, revision 2, 정책 표 |
| P2 | `p2_verification/runner.py`, `handoff.py`, `states.py`, `batch_job_definition.json`, `containers/`, ASL, `infra/terraform/stacks/02_orchestration`, `04_simulation` | 무승인 409, 로컬 스텁 `pass`, ASL의 `waitForTaskToken` |
| P3 | `p3_enterprise/ports.py`, `infra/terraform/stacks/01_integration`, 데이터 계층의 테넌트 KMS 주석 | HTTP 501 |

화면은 `apps/web`. API는 `backend`. 표는 `sil_core/orm.py`.
