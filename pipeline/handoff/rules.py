"""Rule baseline. Attributes a local-vs-SIL split to one layer, with evidence.

The agent mock calls `diagnose_evidence` on tool results, so the same rules
score the baseline and the scripted agent. A real model replaces that call.
Thresholds are comparisons of the recorded traces and the manifest, not a
latency that this code adds.
"""

from __future__ import annotations

from typing import Any

from handoff.evidence import align_timeseries, braking_metrics, diff_manifest, read_results, slice_pre_contact
from handoff.models import Capsule, Diagnosis, Hypothesis, Layer, Outcome

# A layer is named only when the numbers clear this. Smaller diffs stay in the summary.
SCORE_FLOOR = 1.5
LAYER_ORDER: tuple[Layer, ...] = ("perception", "control", "environment", "planning")
G = 9.81


def _change(bundle: dict[str, Any], field: str) -> tuple[Any, Any]:
    for row in bundle.get("diff_manifest", {}).get("changes", []):
        if row.get("field") == field and not row.get("same", False):
            return row.get("local"), row.get("sil")
    return None, None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def collect_evidence(capsule: Capsule) -> dict[str, Any]:
    """Baseline bundle. Evidence ids are stable and are not tool-call ids."""
    parts = {
        "diff_manifest": diff_manifest(capsule),
        "read_results": read_results(capsule),
        "align_timeseries": align_timeseries(capsule),
        "braking_metrics": braking_metrics(capsule),
        "slice_pre_contact": slice_pre_contact(capsule),
    }
    for name, payload in parts.items():
        payload["tool"] = name
        payload["evidence_id"] = f"rule:{name}"
    return parts


def diagnose_capsule(capsule: Capsule) -> Diagnosis:
    return diagnose_evidence(collect_evidence(capsule))


def diagnose_evidence(bundle: dict[str, Any]) -> Diagnosis:
    read = bundle.get("read_results") or {}
    braking = bundle.get("braking_metrics") or {}
    local, sil = read.get("local") or {}, read.get("sil") or {}
    local_fail = local.get("verdict") == "FAIL"
    sil_fail = sil.get("verdict") == "FAIL"
    sil_phantom = bool(sil.get("phantom_brake"))
    local_phantom = bool(local.get("phantom_brake"))

    if local_fail and sil_fail:
        return Diagnosis(
            primary_layer="shared",
            summary=(
                "Both modes collide, so this is not a local-pass / SIL-fail handoff. "
                f"Local contact {_fmt_s(local.get('contact_s'))}, SIL contact {_fmt_s(sil.get('contact_s'))}."
            ),
        )
    if not local_fail and not sil_fail and not sil_phantom and not local_phantom:
        lag = _onset_lag(braking, read)
        extra = ""
        if lag is not None and lag >= 0.1:
            extra = f" SIL brake onset still lags local by {lag:.3f}s, and that did not produce a collision."
        return Diagnosis(
            primary_layer="none",
            summary=(
                "Both modes pass "
                f"(min gap {_fmt_m(local.get('min_gap_m'))} local, {_fmt_m(sil.get('min_gap_m'))} SIL)."
                + extra
            ),
        )
    if local_fail and not sil_fail:
        return Diagnosis(
            primary_layer="none",
            summary="Local collides and SIL passes. This baseline explains SIL-only failures.",
        )

    if not sil_fail:
        noise = _num(_change(bundle, "realism.position_noise_m")[1]) or 0.0
        return Diagnosis(
            primary_layer="none",
            summary="Neither mode collides, but one braked before anything happened"
            + (f" (SIL request {_fmt_s(sil.get('brake_request_s'))}, position noise {noise} m)" if sil_phantom else "")
            + ". That pass is luck, not a safe pass.",
        )

    scores, max_delay = _score(bundle)
    ranked = sorted(scores.items(), key=lambda item: (-item[1], LAYER_ORDER.index(item[0])))
    best_layer, best_score = ranked[0]
    if best_score < SCORE_FLOOR:
        return Diagnosis(
            primary_layer="none",
            summary="SIL fails and local passes, but no layer cleared the evidence threshold.",
        )

    hypotheses = []
    for layer, score in ranked:
        if score < SCORE_FLOOR:
            continue
        hypotheses.append(Hypothesis(
            layer=layer,
            claim=_claim(layer, bundle, max_delay),
            evidence_ids=_citations(layer, bundle),
            confidence=_confidence(score, primary=layer == best_layer),
        ))
    primary: Outcome = best_layer
    lead = hypotheses[0].claim if hypotheses else ""
    return Diagnosis(
        primary_layer=primary,
        summary=f"Local passes and SIL collides. Primary layer: {primary}. {lead}",
        hypotheses=hypotheses,
    )


def _score(bundle: dict[str, Any]) -> tuple[dict[Layer, float], float]:
    scores: dict[Layer, float] = {layer: 0.0 for layer in LAYER_ORDER}
    braking = bundle.get("braking_metrics") or {}
    read = bundle.get("read_results") or {}
    seen = (braking.get("first_detection_s") or {})
    local_seen = seen.get("local") or {}
    sil_seen = seen.get("sil") or {}
    since = braking.get("in_view_since_s") or {}
    local_since, sil_since = since.get("local") or {}, since.get("sil") or {}
    max_delay = 0.0
    for name in set(local_seen) | set(sil_seen):
        local_t = local_seen.get(name)
        sil_t = sil_seen.get(name)
        if local_t is None:
            continue
        delay = 5.0 if sil_t is None else float(sil_t) - float(local_t)
        if name in local_since and name in sil_since:  # seen early and then hidden again is late too
            delay = max(delay, float(sil_since[name]) - float(local_since[name]))
        if delay > 0.2:
            scores["perception"] += 2.0
            max_delay = max(max_delay, delay)
        elif delay > 0.05:
            scores["perception"] += 0.5
            max_delay = max(max_delay, delay)
    _, sil_los = _change(bundle, "realism.line_of_sight")
    if sil_los is True and max_delay > 0.2:
        scores["perception"] += 1.0

    dead = _num(_change(bundle, "realism.brake_dead_time_s")[1]) or 0.0
    lag = _onset_lag(braking, read)
    sil_onset = ((braking.get("sil") or {}).get("brake_onset_s"))
    sil_fail = (read.get("sil") or {}).get("verdict") == "FAIL"
    if lag is not None and dead >= 0.05 and lag >= dead * 0.6:
        scores["control"] += 2.0
    elif sil_onset is None and dead >= 0.05 and sil_fail:
        scores["control"] += 2.0

    sil_brake = braking.get("sil") or {}
    local_brake = braking.get("local") or {}
    sustained = _num(sil_brake.get("sustained_pre_impact_mps2"))
    local_sustained = _num(local_brake.get("sustained_pre_impact_mps2"))
    requested = _num(sil_brake.get("requested_decel_mps2"))
    friction = _num(_change(bundle, "realism.friction_g")[1])
    jerk = _change(bundle, "realism.brake_jerk_mps3")[1]
    shortfall = (
        sustained is not None
        and requested is not None
        and local_sustained is not None
        and sustained + 0.5 < requested
        and local_sustained > sustained + 0.5
    )
    friction_binds = False
    if shortfall and friction is not None and requested is not None and sustained is not None:
        cap = friction * G
        if cap + 0.3 < requested and sustained <= cap + 0.4:
            scores["environment"] += 2.0
            friction_binds = True
    if shortfall and not friction_binds and jerk is not None:
        scores["control"] += 1.5

    local_req = _num((read.get("local") or {}).get("brake_request_s"))
    sil_req = _num((read.get("sil") or {}).get("brake_request_s"))
    if local_req is not None and sil_req is not None:
        request_delay = sil_req - local_req
        if request_delay > 0.2 and request_delay > max_delay + 0.15:
            scores["planning"] += 2.0

    if (read.get("sil") or {}).get("phantom_brake") and not (read.get("local") or {}).get("phantom_brake"):
        noise = _num(_change(bundle, "realism.position_noise_m")[1]) or 0.0
        scores["perception" if noise > 0 else "planning"] += 1.5
    return scores, max_delay


def _onset_lag(braking: dict[str, Any], read: dict[str, Any]) -> float | None:
    def lag(mode: str) -> float | None:
        onset = _num(((braking.get(mode) or {}).get("brake_onset_s")))
        request = _num(((read.get(mode) or {}).get("brake_request_s")))
        if onset is None or request is None:
            return None
        return onset - request

    local, sil = lag("local"), lag("sil")
    if local is None or sil is None:
        return None
    return sil - local


def _citations(layer: Layer, bundle: dict[str, Any]) -> list[str]:
    want = {
        "perception": ["braking_metrics", "diff_manifest", "align_timeseries"],
        "control": ["braking_metrics", "diff_manifest", "read_results"],
        "environment": ["braking_metrics", "diff_manifest"],
        "planning": ["read_results", "braking_metrics"],
    }[layer]
    ids = []
    for name in want:
        block = bundle.get(name) or {}
        evidence_id = block.get("evidence_id")
        if evidence_id:
            ids.append(evidence_id)
    return ids


def _confidence(score: float, *, primary: bool) -> float:
    value = min(0.93, 0.5 + 0.12 * score)
    if not primary:
        value *= 0.75
    return round(value, 2)


def _claim(layer: Layer, bundle: dict[str, Any], max_delay: float) -> str:
    read = bundle.get("read_results") or {}
    braking = bundle.get("braking_metrics") or {}
    local, sil = read.get("local") or {}, read.get("sil") or {}
    if layer == "perception":
        seen = braking.get("first_detection_s") or {}
        bits = []
        for name in sorted(set((seen.get("local") or {})) | set((seen.get("sil") or {}))):
            bits.append(f"{name} local {_fmt_s((seen.get('local') or {}).get(name))} / SIL {_fmt_s((seen.get('sil') or {}).get(name))}")
        _, los = _change(bundle, "realism.line_of_sight")
        occluded = " SIL uses line-of-sight, so a hidden car is absent until it is uncovered." if los else ""
        since = (braking.get("in_view_since_s") or {}).get("sil") or {}
        late = [f"{name} {_fmt_s(t)}" for name, t in sorted(since.items()) if t > ((seen.get("sil") or {}).get(name) or 0.0) + 0.2]
        if late:
            bits.append(f"hidden again on SIL, in view without a break only since: {', '.join(late)}")
        return f"Detection diverges ({'; '.join(bits)}). Largest delay {max_delay:.3f}s.{occluded}"
    if layer == "control":
        dead = _change(bundle, "realism.brake_dead_time_s")[1]
        jerk = _change(bundle, "realism.brake_jerk_mps3")[1]
        sil_b = braking.get("sil") or {}
        local_b = braking.get("local") or {}
        return (
            f"Brake request is {_fmt_s(local.get('brake_request_s'))} local and {_fmt_s(sil.get('brake_request_s'))} SIL, "
            f"but onset is {_fmt_s(local_b.get('brake_onset_s'))} local and {_fmt_s(sil_b.get('brake_onset_s'))} SIL. "
            f"SIL brake_dead_time_s={dead}, brake_jerk_mps3={jerk}. "
            f"Sustained pre-impact deceleration {_fmt_n(sil_b.get('sustained_pre_impact_mps2'))} m/s^2 "
            f"(peak including contact {_fmt_n(sil_b.get('peak_including_contact_mps2'))} m/s^2; "
            f"local sustained {_fmt_n(local_b.get('sustained_pre_impact_mps2'))} m/s^2)."
        )
    if layer == "environment":
        friction = _change(bundle, "realism.friction_g")[1]
        sil_b = braking.get("sil") or {}
        cap = None if friction is None else round(float(friction) * G, 3)
        return (
            f"SIL friction_g={friction} caps deceleration near {cap} m/s^2, below the "
            f"{_fmt_n(sil_b.get('requested_decel_mps2'))} m/s^2 request. Sustained pre-impact "
            f"deceleration is {_fmt_n(sil_b.get('sustained_pre_impact_mps2'))} m/s^2."
        )
    delay = None
    if local.get("brake_request_s") is not None and sil.get("brake_request_s") is not None:
        delay = round(float(sil["brake_request_s"]) - float(local["brake_request_s"]), 3)
    return (
        f"Brake request moved by {delay}s without a matching detection delay "
        f"(largest detection delay {max_delay:.3f}s)."
    )


def _fmt_s(value: Any) -> str:
    number = _num(value)
    return "n/a" if number is None else f"{number:.3f}s"


def _fmt_m(value: Any) -> str:
    number = _num(value)
    return "n/a" if number is None else f"{number:.3f} m"


def _fmt_n(value: Any) -> str:
    number = _num(value)
    return "n/a" if number is None else f"{number:.3f}"
