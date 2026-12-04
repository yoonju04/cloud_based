from p1_investigation.policy import (
    PRESIGN_TTL_SECONDS,
    CatalogEntry,
    PolicyInput,
    evaluate,
)

CATALOG = [
    CatalogEntry("planning.target_decel_mps2", "standard", 0.0, 16.0),
    CatalogEntry("environment.sensor_delay_ms", "standard", 0.0, 16.0),
    CatalogEntry("raw.camera", "confidential", 0.0, 16.0),
]


def _req(**overrides):
    base = dict(
        tenant_id="demo",
        capsule_tenant_id="demo",
        actor_roles=("evidence:read",),
        topic="environment.sensor_delay_ms",
        t_start=2.4,
        t_end=14.4,
    )
    base.update(overrides)
    return PolicyInput(**base)


def test_standard_topic_inside_window_is_presigned_for_15_minutes():
    result = evaluate(_req(), CATALOG)
    assert result.decision == "allow_presigned"
    assert result.reason == "allowed"
    assert result.ttl_seconds == PRESIGN_TTL_SECONDS == 900


def test_window_edges_are_inclusive():
    result = evaluate(_req(topic="planning.target_decel_mps2", t_start=0.0, t_end=16.0), CATALOG)
    assert result.decision == "allow_presigned"


def test_confidential_topic_needs_a_person():
    result = evaluate(_req(topic="raw.camera", t_start=0.0, t_end=1.0), CATALOG)
    assert result.decision == "needs_approval"
    assert result.reason == "confidential_topic"
    assert result.ttl_seconds is None


def test_unrecorded_topic_needs_a_person():
    result = evaluate(_req(topic="map.raw_hdmap"), CATALOG)
    assert result.decision == "needs_approval"
    assert result.reason == "unrecorded_topic"


def test_outside_recorded_window_needs_a_person():
    result = evaluate(_req(t_start=0.0, t_end=16.1), CATALOG)
    assert result.decision == "needs_approval"
    assert result.reason == "outside_recorded_window"


def test_tenant_mismatch_is_denied():
    result = evaluate(_req(tenant_id="other"), CATALOG)
    assert result.decision == "deny"
    assert result.reason == "tenant_mismatch"


def test_missing_role_is_denied():
    result = evaluate(_req(actor_roles=()), CATALOG)
    assert result.decision == "deny"
    assert result.reason == "missing_role"


def test_invalid_range_is_denied():
    result = evaluate(_req(t_start=5, t_end=5), CATALOG)
    assert result.decision == "deny"
    assert result.reason == "invalid_range"


def test_policy_module_does_not_call_a_model():
    source = open("p1_investigation/policy.py", encoding="utf-8").read()
    assert "import boto3" not in source
    assert "openai" not in source.lower()
    assert "bedrock" not in source.lower()
