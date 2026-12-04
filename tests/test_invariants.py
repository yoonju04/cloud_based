from datetime import datetime, timezone

import pytest

from sil_core.db import make_engine, make_session_factory
from sil_core.errors import ImmutabilityError
from sil_core.orm import AuditEvent, Capsule, Revision
from sil_core.rules import assert_can_confirm, assert_transition


def test_hypothesis_transitions_and_root_cause_guard():
    assert_transition("proposed", "rejected")
    assert_transition("inconclusive", "rejected")
    assert_transition("testing", "supported")
    with pytest.raises(Exception):
        assert_transition("supported", "proposed")
    with pytest.raises(Exception):
        assert_can_confirm(state="supported", acknowledge=False)
    with pytest.raises(Exception):
        assert_can_confirm(state="proposed", acknowledge=True)
    assert_can_confirm(state="supported", acknowledge=True)


def test_revision_and_audit_rows_cannot_change():
    engine = make_engine("sqlite://")
    session = make_session_factory(engine)()
    now = datetime.now(timezone.utc)
    capsule = Capsule(
        id="cap",
        tenant_id="demo",
        project_id="aeb",
        status="investigating",
        owner="sil-team",
        baseline_run_id="run",
        current_revision=1,
        root_cause_hypothesis_id=None,
        flow_state="BuildCapsule",
        raw_log_key="raw",
        created_at=now,
    )
    session.add(capsule)
    session.flush()
    revision = Revision(
        id="rev",
        capsule_id="cap",
        revision=1,
        document={"root_cause": None},
        s3_key="k",
        created_at=now,
    )
    audit = AuditEvent(
        id="aud",
        capsule_id="cap",
        actor="tester",
        action="BuildCapsule",
        asl_state="BuildCapsule",
        detail={},
        created_at=now,
    )
    session.add_all([revision, audit])
    session.commit()
    revision.revision = 2
    with pytest.raises(ImmutabilityError):
        session.commit()
    session.rollback()
    audit.action = "mutated"
    with pytest.raises(ImmutabilityError):
        session.commit()
