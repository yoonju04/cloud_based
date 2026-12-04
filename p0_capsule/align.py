"""Shift sensor-clock stamps onto the simulation clock.

The concept draft asks the log agent to record the gap between the
simulation clock, the sensor timestamp, and the message clock. This
function is that alignment step. It does not drop or invent samples.
"""

from __future__ import annotations


def align_messages(messages: list[dict]) -> list[dict]:
    aligned: list[dict] = []
    for message in messages:
        item = dict(message)
        offset = float(message.get("alignment_offset_s") or 0.0)
        if message.get("clock_domain") == "sensor":
            item["t_source"] = message["t"]
            item["t"] = round(float(message["t"]) - offset, 3)
            item["clock_domain"] = "sim"
            item["aligned_from"] = "sensor"
        else:
            item["t"] = round(float(message["t"]), 3)
        aligned.append(item)
    return aligned
