import json
from pathlib import Path

from p0_capsule.align import align_messages
from p0_capsule.graph import EDGES, TOPIC_SPECS, backtrace
from p0_capsule.package import build_package
from sim_stack.aeb import generate_log


def _aligned():
    log = generate_log()
    return log, align_messages(log.messages)


def test_failure_lands_on_the_concept_timestamp():
    log = generate_log()
    assert log.failure_time_s == 12.4


def test_sensor_stamps_align_back_to_the_sim_clock():
    log = generate_log()
    raw = next(message for message in log.messages if message["topic"] == "perception.lead_distance_m")
    assert raw["clock_domain"] == "sensor"
    aligned = align_messages([raw])[0]
    assert aligned["clock_domain"] == "sim"
    assert aligned["t"] == round(raw["t"] - raw["alignment_offset_s"], 3)


def test_backtrace_walks_edges_and_keeps_the_black_box_window():
    _log, messages = _aligned()
    traced = backtrace(messages)
    assert traced.failure_time_s == 12.4
    assert traced.t_start == 7.4
    assert traced.t_end == 14.4
    assert "planning" in traced.modules
    assert "planning.target_decel_mps2" in traced.selected_topics
    assert "raw.camera" not in traced.selected_topics
    assert all(7.4 - 1e-6 <= float(sample["t"]) <= 14.4 + 1e-6 for sample in traced.signals)
    assert traced.initial_hypothesis["target_module"] == "planning"
    assert traced.initial_hypothesis["state"] == "proposed"
    assert "3.0" in traced.initial_hypothesis["statement"]
    assert "6.5" in traced.initial_hypothesis["statement"]
    assert traced.scores["planning"] > traced.scores["perception"]
    assert traced.scores["planning"] > traced.scores["control"]


def test_dropping_the_planning_edge_drops_planning_signals():
    _log, messages = _aligned()
    trimmed = tuple(edge for edge in EDGES if "planning" not in edge[:2])
    traced = backtrace(messages, edges=trimmed, topics=TOPIC_SPECS)
    assert "planning.target_decel_mps2" not in traced.selected_topics
    assert "control.brake_decel_mps2" in traced.selected_topics


def test_package_keeps_root_cause_null_and_hashes_signals():
    log = generate_log()
    package = build_package(
        log.messages,
        manifest=log.manifest,
        capsule_id="cap",
        tenant_id="demo",
        project_id="aeb",
        owner="sil-team",
        revision=1,
        duration_s=log.duration_s,
    )
    document = package.document
    assert document["root_cause"] is None
    assert document["signals_sha256"]
    assert document["selection_tags"] == ["failure"]
    topics = {row["topic"] for row in document["evidence"]}
    assert "raw.camera" not in topics
    assert "requirement.collision" in topics
    required = json.loads(Path("schemas/investigation_capsule.v1.schema.json").read_text())["required"]
    missing = [key for key in required if key not in document]
    assert missing == []
