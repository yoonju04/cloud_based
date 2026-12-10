"""Latest-value mailbox. A consumer that reads twice gets the same message.

Planning is the only consumer, so the stale-reconsumption cursor lives in the
main process. Perception publishes from another process through a queue that
the main loop drains down to the newest dict.
"""

from __future__ import annotations

import queue as queue_mod
from typing import Any


class LatestValueMailbox:
    def __init__(self) -> None:
        self.current: dict[str, Any] | None = None
        self.last_consumed_id: str | None = None
        self.consume_count = 0
        self.stale_count = 0

    def publish_local(self, message: dict[str, Any]) -> None:
        self.current = dict(message)

    def ingest_queue(self, message_queue: Any) -> int:
        """Drain a multiprocessing queue and keep only the newest message."""
        taken = 0
        while True:
            try:
                message = message_queue.get_nowait()
            except queue_mod.Empty:
                break
            if message is None:
                continue
            if isinstance(message, dict) and message.get("kind") == "perception_message":
                self.current = message
                taken += 1
        return taken

    def consume(self, consumer_sim_ms: int) -> dict[str, Any] | None:
        if self.current is None:
            return None
        message = dict(self.current)
        message_id = str(message["message_id"])
        stale = message_id == self.last_consumed_id
        self.last_consumed_id = message_id
        self.consume_count += 1
        if stale:
            self.stale_count += 1
        source_ms = int(message["simulation_time_ms"])
        message["stale_reconsume"] = stale
        message["data_age_ms"] = int(consumer_sim_ms - source_ms)
        message["receive_time_ms"] = int(consumer_sim_ms)
        return message
