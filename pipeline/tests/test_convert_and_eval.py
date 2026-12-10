import json
from pathlib import Path

from handoff.convert import capsule_identity, convert_tree, load_capsule_dir
from handoff.evaluate import evaluate, format_report
from handoff.models import CapsuleFile
from handoff.rules import diagnose_capsule

ROOT = Path(__file__).resolve().parents[1]
FIDELITY = ROOT / "fixtures" / "fidelity"
CAPSULES = ROOT / "fixtures" / "capsules"
SCHEMA = ROOT / "schema" / "capsule.schema.json"

EXPECTED = {
    "cut_in_gap_m_14_seed1": "control",
    "cut_in_gap_m_10_seed0": "control",
    "cut_in_gap_m_16_seed0": "none",
    "cut_in_gap_m_8_seed0": "shared",
    "hidden_stopped_car_reveal_ttc_s_1_seed1": "perception",
    "hidden_stopped_car_reveal_ttc_s_1_seed0": "perception",
    "hidden_stopped_car_reveal_ttc_s_1p2_seed0": "none",
}


def test_schema_file_matches_the_pydantic_model():
    assert json.loads(SCHEMA.read_text(encoding="utf-8")) == CapsuleFile.model_json_schema()


def test_progress_jsonl_is_the_same_tick_stream_as_the_run_json():
    data = json.loads((FIDELITY / "cut_in_sil_python.json").read_text(encoding="utf-8"))
    lines = [json.loads(line) for line in (FIDELITY / "cut_in_sil_python.progress.jsonl").read_text().splitlines() if line]
    assert len(lines) == len(data["ticks"])
    assert lines[0]["t"] == data["ticks"][0]["t"]
    assert lines[-1]["t"] == data["ticks"][-1]["t"]


def test_converter_pairs_local_and_sil_and_falls_back_to_progress(tmp_path):
    written = convert_tree(FIDELITY, tmp_path / "out", revision="testrev")
    names = sorted(path.name for path in written)
    assert names == sorted(EXPECTED)
    sample = load_capsule_dir(tmp_path / "out" / "cut_in_gap_m_14_seed1")
    assert sample.manifest.capsule_key == capsule_identity(sample.manifest, sample.result)
    assert sample.manifest.idempotency_key == sample.manifest.capsule_key
    assert sample.result.local.verdict == "PASS"
    assert sample.result.sil.collision is True
    assert len(sample.local_ticks) > 10
    assert (tmp_path / "out" / "cut_in_gap_m_14_seed1" / "telemetry" / "local.parquet").read_bytes().startswith(b"PAR1")

    bare = tmp_path / "bare"
    bare.mkdir()
    for name in ("cut_in_local_python.json", "cut_in_sil_python.json", "cut_in_local_python.progress.jsonl", "cut_in_sil_python.progress.jsonl"):
        target = bare / name
        text = (FIDELITY / name).read_text(encoding="utf-8")
        if name.endswith(".json"):
            payload = json.loads(text)
            payload["ticks"] = []
            text = json.dumps(payload)
        target.write_text(text, encoding="utf-8")
    fallback = convert_tree(bare, tmp_path / "fallback", revision="testrev")
    loaded = load_capsule_dir(fallback[0])
    progress_rows = len((bare / "cut_in_sil_python.progress.jsonl").read_text().splitlines())
    assert len(loaded.sil_ticks) == progress_rows


def test_committed_capsules_match_labels_and_the_agent_eval():
    for name, layer in EXPECTED.items():
        label = json.loads((CAPSULES / name / "expected.json").read_text(encoding="utf-8"))
        assert label["primary_layer"] == layer
        diagnosis = diagnose_capsule(load_capsule_dir(CAPSULES / name))
        assert diagnosis.primary_layer == layer, name
    report = evaluate(CAPSULES)
    assert report["n"] == len(EXPECTED)
    assert report["accuracy"] == 1
    assert report["rule_accuracy"] == 1
    assert report["agreement"] == 1
    assert report["citation_validity"] == 1
    assert report["policy_denials"] == report["n"]
    assert report["tool_calls"] == 6 * 7 + 5 * 4  # experiments only where SIL alone collides
    assert report["failed"] == 0
    text = format_report(report)
    assert "accuracy vs labels  1.00" in text
    assert "policy denials" in text


def test_cut_in_sustained_and_peak_are_both_reported():
    capsule = load_capsule_dir(CAPSULES / "cut_in_gap_m_10_seed0")
    diagnosis = diagnose_capsule(capsule)
    claim = diagnosis.hypotheses[0].claim
    assert "Sustained pre-impact" in claim
    assert "peak including contact" in claim
    assert diagnosis.primary_layer == "control"
