from pathlib import Path

from carla_capture.extract import build_document, default_run_dir, load_run


def test_sample_run_is_the_real_drift_recording():
    root = default_run_dir()
    assert (root / "camera" / "clip.mp4").stat().st_size > 100_000
    frame = next((root / "camera" / "frames").glob("*.jpg"))
    assert frame.stat().st_size > 10_000
    run = load_run(root)
    assert run["manifest"]["sample"] is True
    assert run["manifest"]["fault_mode"] == "drift"
    assert run["manifest"]["town"] == "Town10HD_Opt"
    document = build_document(run, capsule_id="cap", tenant_id="demo", project_id="aeb", owner="sil")
    assert document["root_cause"] is None
    assert document["failure_context"]["failure_time_s"] == 41.05
    assert document["failure_context"]["failure_kind"] == "tracking_divergence"
    assert document["summary_card"]["priority_module"] == "Planning"
    topics = [lane["topic"] for lane in document["trace"]["lanes"]]
    assert topics[:4] == ["lane_offset_m", "tracking_error_m", "brake", "steer_applied_rad"]
    assert document["trace"]["marker"]["label"] == "MPC→LQR"
    assert document["camera"]["frames"]
    assert document["map"]["town"] == "Town10HD_Opt"
    assert document["actors"]["available"] is False
    assert "lead_distance_m" not in {row["topic"] for row in document["manifest"]["recorded_catalog"]}
    assert any(row["topic"] == "raw.camera" and row["classification"] == "confidential" for row in document["manifest"]["recorded_catalog"])
    assert Path(document["camera"]["frames"][0]["file"])
