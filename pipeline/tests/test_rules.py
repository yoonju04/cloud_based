from handoff.rules import diagnose_evidence


def _bundle(*, local_verdict="PASS", sil_verdict="FAIL", local_req=2.0, sil_req=2.05,
            local_onset=2.02, sil_onset=2.30, local_seen=None, sil_seen=None,
            dead=0.15, jerk=20.0, friction=0.8, local_sustained=7.5, sil_sustained=7.5,
            requested=7.5, phantom=False):
    local_seen = local_seen if local_seen is not None else {"Other": 0.0}
    sil_seen = sil_seen if sil_seen is not None else {"Other": 0.0}

    def side(verdict, request, seen):
        return {
            "verdict": verdict,
            "collision": verdict == "FAIL",
            "contact_s": 4.0 if verdict == "FAIL" else None,
            "min_gap_m": -0.1 if verdict == "FAIL" else 4.0,
            "brake_request_s": request,
            "phantom_brake": phantom and verdict == "PASS",
            "first_seen_s": seen,
        }

    def brake(onset, sustained):
        return {
            "brake_request_s": None,
            "brake_onset_s": onset,
            "sustained_pre_impact_mps2": sustained,
            "peak_including_contact_mps2": sustained,
            "requested_decel_mps2": requested,
        }

    changes = [
        {"field": "realism.brake_dead_time_s", "local": 0.0, "sil": dead, "same": dead == 0},
        {"field": "realism.brake_jerk_mps3", "local": None, "sil": jerk, "same": jerk is None},
        {"field": "realism.friction_g", "local": None, "sil": friction, "same": friction is None},
        {"field": "realism.line_of_sight", "local": False, "sil": True, "same": False},
        {"field": "realism.position_noise_m", "local": 0.0, "sil": 0.1, "same": False},
    ]
    return {
        "read_results": {"tool": "read_results", "evidence_id": "ev-read", "local": side(local_verdict, local_req, local_seen), "sil": side(sil_verdict, sil_req, sil_seen)},
        "braking_metrics": {
            "tool": "braking_metrics",
            "evidence_id": "ev-brake",
            "local": brake(local_onset, local_sustained),
            "sil": brake(sil_onset, sil_sustained),
            "first_detection_s": {"local": local_seen, "sil": sil_seen},
        },
        "diff_manifest": {"tool": "diff_manifest", "evidence_id": "ev-diff", "changes": changes},
    }


def test_control_when_brake_onset_lags_and_detection_does_not():
    diagnosis = diagnose_evidence(_bundle())
    assert diagnosis.primary_layer == "control"
    assert diagnosis.hypotheses[0].evidence_ids[0] == "ev-brake"
    assert "dead" in diagnosis.hypotheses[0].claim or "onset" in diagnosis.hypotheses[0].claim


def test_perception_when_the_hidden_car_appears_late():
    diagnosis = diagnose_evidence(_bundle(
        local_seen={"Lead": 0.0, "Stopped": 0.0},
        sil_seen={"Lead": 0.0, "Stopped": 2.5},
        local_req=2.3,
        sil_req=2.7,
        local_onset=2.32,
        sil_onset=2.95,
    ))
    assert diagnosis.primary_layer == "perception"
    layers = [item.layer for item in diagnosis.hypotheses]
    assert layers[0] == "perception"
    assert "control" in layers


def test_environment_when_friction_caps_the_sustained_decel():
    diagnosis = diagnose_evidence(_bundle(
        dead=0.0,
        jerk=None,
        friction=0.4,
        local_onset=2.02,
        sil_onset=2.04,
        local_sustained=7.5,
        sil_sustained=3.9,
        requested=7.5,
    ))
    assert diagnosis.primary_layer == "environment"


def test_planning_when_the_request_moves_without_a_detection_delay():
    diagnosis = diagnose_evidence(_bundle(
        dead=0.0,
        jerk=None,
        friction=None,
        local_req=2.0,
        sil_req=3.2,
        local_onset=2.02,
        sil_onset=3.22,
    ))
    assert diagnosis.primary_layer == "planning"


def test_shared_and_clean_pass_are_not_a_sil_only_handoff():
    assert diagnose_evidence(_bundle(local_verdict="FAIL")).primary_layer == "shared"
    assert diagnose_evidence(_bundle(sil_verdict="PASS")).primary_layer == "none"
