from copy import deepcopy

import pytest

from test_preprocessing_candidate_gate import fixture
from tools.model_training.qualify_preprocessing_candidate import _digest, qualify_preprocessing_candidate


def test_native_report_and_receipt_cannot_be_substituted():
    args = fixture()
    args["draft_receipt"]["accepted_tokens"] += 1
    args["draft_receipt_sha256"] = _digest(args["draft_receipt"])
    with pytest.raises(ValueError, match="differs from native"):
        qualify_preprocessing_candidate(**args)

    args = fixture()
    args["draft_report"]["dataset_sha256"] = "9" * 64
    with pytest.raises(ValueError, match="identity mismatch"):
        qualify_preprocessing_candidate(**args)


@pytest.mark.parametrize("change", ["missing_vram", "invalid_counts", "wrong_runtime", "missing_case"])
def test_native_measurements_fail_closed(change):
    args = fixture()
    report = deepcopy(args["draft_report"])
    if change == "missing_vram":
        report["rows"][0]["with_draft"]["peak_vram_bytes"] = None
    elif change == "invalid_counts":
        report["rows"][0]["with_draft"]["accepted_n"] = 100
    elif change == "wrong_runtime":
        report["identity"]["runtime_sha256"] = "9" * 64
    else:
        report["rows"].pop()
    args["draft_report"] = report
    with pytest.raises(ValueError):
        qualify_preprocessing_candidate(**args)


def test_draft_quality_regression_blocks_shadow():
    from tools.model_training.reviewed_qwen_speculation import derive_dflash_receipt

    args = fixture(evidence_class="operator-reviewed-local")
    args["draft_report"]["rows"][0]["with_draft"]["score"]["exact_match"] = False
    args["draft_receipt"] = derive_dflash_receipt(args["draft_report"],
        candidate_identity=args["identities"]["candidate"],
        metadata={"pipeline_manifest_sha256": args["pipeline_sha256"], "holdout_identity_sha256": "f" * 64,
                  "speculation_dataset_sha256": "1" * 64, "output_schema_sha256": args["schema_sha256"]},
        case_ids=["cs-cold", "cs-warm", "en-cold", "en-warm"])
    args["draft_receipt_sha256"] = _digest(args["draft_receipt"])
    result = qualify_preprocessing_candidate(**args)
    assert not result["checks"]["draft/cs/quality"]
    assert result["recommendation"] == "retain_baseline"


def test_owned_runner_checks_modes_and_cleanup(monkeypatch, tmp_path):
    from test_verify_preprocessing_export import make_export
    from test_preprocessing_holdout_adapter import fixture as holdout_fixture
    from tools.model_training.reviewed_qwen_speculation import run_owned_reviewed_qwen_speculation

    manifest, annotations, identities = holdout_fixture()
    export_args, exported, _, _ = make_export(tmp_path,
        ("qwen35_4b_q4_dflash2", "qwen_preprocessing_q4_export.v1", "Q4_K_M", 12))
    candidate = identities["candidate"]
    candidate["artifact_sha256"] = exported["gguf_sha256"]
    draft_identity = {"target_sha256": candidate["artifact_sha256"], "draft_sha256": "d" * 64,
                      **{key: candidate[key] for key in ("runtime_sha256", "hardware_sha256", "generation_sha256")}}

    class Owner:
        mode = None
        closed = False
        cleanup_ok = True

        def admit(self, identity, mode):
            assert identity == draft_identity
            self.mode = mode
            return True

        def current(self, identity, mode):
            return identity == draft_identity and self.mode == mode

        def prepare_phase(self, identity, mode, phase, case_id):
            assert self.current(identity, mode)
            assert phase in ("cold", "warm") and case_id
            return True

        def endpoint(self, identity, mode):
            assert self.current(identity, mode)
            return {"port": 1234, "model_alias": "fixture", "seed": 1, "max_tokens": 64,
                    "timeout_seconds": 5, "sample_memory": lambda: (100, 50)}

        def close(self):
            self.closed = True
            return self.cleanup_ok

    def measure(*, identity, mode, prompt, current, **endpoint):
        assert current() and "expected" not in prompt
        draft = mode == "with_draft"
        return {"identity": {**identity, "draft_sha256": identity["draft_sha256"] if draft else None},
                "input_sha256": _digest(prompt["messages"]), "elapsed_ms": 30, "peak_vram_bytes": 50,
                "response": {"choices": [{"message": {"content": '{"name":"card"}'}, "finish_reason": "stop"}],
                             "timings": {"draft_n": 4 if draft else 0, "draft_n_accepted": 3 if draft else 0,
                                         "predicted_n": 6 if draft else 5, "predicted_ms": 20, "prompt_ms": 5}}}

    monkeypatch.setattr("tools.model_training.reviewed_qwen_speculation.measure_owned_qwen_speculation", measure)
    kwargs = {"manifest": manifest, "annotations": annotations, "output_schema": {"type": "object"},
              "candidate_identity": candidate, "draft_identity": draft_identity, "evidence_class": "synthetic-fixture",
              "export_directory": export_args["directory"], "model_store": export_args["model_store"],
              "export_manifest_sha256": export_args["manifest_sha256"],
              "training_receipt_sha256": export_args["training_receipt_sha256"]}
    owner = Owner()
    result = run_owned_reviewed_qwen_speculation(owner=owner, **kwargs)
    assert owner.closed and result["receipt"]["accepted_tokens"] == 3
    assert result["report"]["phase_preparation"]["source"] == "runtime-owner"
    assert result["report"]["by_phase"]
    assert result["receipt"]["speculation_report_sha256"] == _digest(result["report"])
    from tools.model_training.reviewed_qwen_speculation import validate_phase_evidence
    validate_phase_evidence(result["report"])
    bad = deepcopy(result["report"])
    bad["phase_preparation"]["requests"].pop()
    with pytest.raises(ValueError, match="phase evidence mismatch"):
        validate_phase_evidence(bad)
    bad = deepcopy(result["report"])
    bad["evidence_class"] = "operator-reviewed-local"
    bad.pop("phase_preparation")
    with pytest.raises(ValueError, match="phase evidence required"):
        validate_phase_evidence(bad)
    owner = Owner()
    owner.prepare_phase = None
    with pytest.raises(RuntimeError, match="phase_unconfirmed"):
        run_owned_reviewed_qwen_speculation(owner=owner, **kwargs)
    assert owner.closed
    owner = Owner()
    owner.cleanup_ok = False
    with pytest.raises(RuntimeError, match="cleanup_unconfirmed"):
        run_owned_reviewed_qwen_speculation(owner=owner, **kwargs)
