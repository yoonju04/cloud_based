"""SQS consumer. One process, one investigation at a time.

A message that still fails after three attempts is published to the dead-letter
queue. The call shape matches a Lambda subscribed to SQS plus a DLQ.
"""

from __future__ import annotations

import signal
import time

from handoff.resources import Settings, build_services
from handoff.workflow import process_one


def serve(services=None) -> None:
    services = services or build_services(Settings.from_env())
    try:  # the analysis checks suggestions against CARLA runner recordings
        from handoff.videos import seed_samples

        seed_samples(services, services.settings.tenant)
    except Exception as exc:
        print(f"video seed skipped: {exc}", flush=True)
    stopped = {"flag": False}

    def stop(signum, frame) -> None:
        stopped["flag"] = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    while not stopped["flag"]:
        if not process_one(services):
            time.sleep(0.3)


def main() -> None:
    serve()


if __name__ == "__main__":
    main()
