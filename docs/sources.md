# 기준 문서

1. 개념 초안 `SIL 실패 재현·인계 에이전트` (2026-12-03)가 용어, 에이전트, 흐름, AEB #137을 정한다.
2. AWS 6계층 노트는 API Gateway, EventBridge, SQS, Step Functions `waitForTaskToken`, Bedrock 다중에이전트 자리, 결정적 정책 브로커, 15분 서명 URL, Batch 멀티 컨테이너, RDS, S3, KMS, CloudTrail, CloudFront/WAF, Next.js, FastAPI를 정한다.
3. 캡슐 설계 PDF는 초안이 비워 둔 저장 모델만 채운다. 가설의 `proposed`/`testing`, 실행 상태와 판정의 분리, 확정 전 `root_cause = null`, 스냅샷 불변. 그 PDF의 MVP 우선순위는 이 저장소의 P0–P3가 대체한다.

충돌이 난 곳:

- 초안의 송신측은 로그 관리 에이전트 하나다. 아키텍처의 "LLM이 아닌 정책 브로커"는 그 에이전트가 A2A에 답할 때의 권한 검사로 뒀다. 진단을 정책 브로커가 하지 않는다.
- 초안은 재현 에이전트가 앞 10초를 요청한다. 원인 분석 에이전트가 먼저 요청하지 않는다.
- 초안의 비교 실험은 판단 모듈만 참조 버전으로 바꾸는 것이다. 설계 PDF의 지도 교체 예시는 다른 가상 사례라 데모에 넣지 않았다.
- 모듈 이름은 초안의 인지·판단·제어·환경이다. 코드 키는 아키텍처의 perception / planning / control / environment.
