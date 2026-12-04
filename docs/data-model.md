# 데이터 모델

개념 초안이 캡슐, 리비전, 초기 가설, 인계 카드를 말한다. 아래 칸 중 초안이 이름을 주지 않은 것은 캡슐 설계 노트를 따랐다.

| 객체 | 지키는 것 |
| --- | --- |
| Capsule | `capsule_id`, `project_id`, `tenant_id`, 현재 리비전, 소유자, `baseline_run_id`. `root_cause_hypothesis_id`는 개발자 확정 전 null |
| Revision | 불변. 증거 창, 그래프, 신호, 매니페스트, `signals_sha256`. 추가 자료는 다음 번호 |
| Snapshot | 그 리비전의 환경 매니페스트 사본. 불변. 시드, 다이제스트, 맵·차량 해시 |
| Hypothesis | 대상 모듈, 문장, 예측, 상태. 상태: `proposed` 검증 전, `testing` 실험 중, `supported` 지지, `rejected` 기각, `inconclusive` 미정 |
| Experiment | 부모 실험, 스냅샷, 변경점, `execution_status` (`queued`/`running`/`succeeded`/`failed`/`cancelled`), `verdict` (`pass`/`fail`/`invalid` 또는 null) |
| A2A / Audit | 요청 토픽과 시간, 정책 판정, task token, 서명 URL, 만든 리비전. 감사 행은 추가만 |
| Handoff | 보낸/받는 팀, 리비전, 확인된 사실, 불확실성, 남은 일, 수락 상태 |

재현 실험의 판정 `fail`은 요구사항이 다시 깨졌다는 뜻이다. 실행이 죽으면 `execution_status=failed`이고 판정은 null이다. 비교할 수 없는 변경은 실행은 됐지만 판정 `invalid`이다.
