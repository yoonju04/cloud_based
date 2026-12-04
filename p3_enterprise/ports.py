"""Ports the platform will need for a real customer deployment.

Nothing here talks to SIMPHERA, Jira, Slack, or a customer VPC.
"""

from __future__ import annotations


class SimpheraIngress:
    phase = "P3"

    def pull_run(self, run_id: str) -> dict:  # noqa: ARG002
        raise NotImplementedError(
            "P3 TODO: SIMPHERA PrivateLink로 실패 이벤트와 실행 ID를 받는다. "
            "데모는 합성 AEB #137 픽스처를 쓴다."
        )


class CustomerPermissionBroker:
    """Per-customer IAM. Distinct from the P1 topic policy, which is a demo table."""

    phase = "P3"

    def allow(self, customer_id: str, action: str) -> bool:  # noqa: ARG002
        raise NotImplementedError(
            "P3 TODO: 고객 계정별 IAM·KMS·테넌트 격리를 연결한다. "
            "데모 정책 브로커는 토픽 표만 본다."
        )


class LogOnlyNotifier:
    """Records the notification the handoff would have sent."""

    phase = "P3"
    implementation = "stub"

    def send(self, channel: str, payload: dict) -> dict:
        return {
            "channel": channel,
            "delivered": False,
            "implementation": self.implementation,
            "todo": "P3 TODO: Jira·Slack·IDE 알림을 실제로 보내지 않는다.",
            "payload": payload,
        }
