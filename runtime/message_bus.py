"""Message bus between modules, with the timing that decides what Planning sees.

A message is published when its producer finishes and received some
transport time later. A consumer only sees messages whose receive_time is
at or before the moment it reads its input.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Message:
    message_id: str
    topic: str
    sequence_id: int
    payload: Any
    publish_time: float
    receive_time: float


class MessageBus:
    def __init__(self) -> None:
        self._topics: dict[str, list[Message]] = {}

    def publish(self, message: Message) -> None:
        self._topics.setdefault(message.topic, []).append(message)

    def latest(self, topic: str, at_time: float) -> Message | None:
        found = None
        for message in self._topics.get(topic, []):
            if message.receive_time <= at_time + 1e-9 and (found is None or message.sequence_id > found.sequence_id):
                found = message
        return found

    def by_sequence(self, topic: str, sequence_id: int) -> Message | None:
        for message in self._topics.get(topic, []):
            if message.sequence_id == sequence_id:
                return message
        return None
