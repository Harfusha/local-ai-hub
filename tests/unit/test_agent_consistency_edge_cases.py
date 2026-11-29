from __future__ import annotations

from pathlib import Path
import pytest

from local_ai_hub.agent_consistency import (
    AdaptiveContextPack,
    AgentConsistencyGuard,
    ConsistencyRequest,
    ContractMapping,
    GuardWarning,
    ReuseCandidate,
    _bounded_sequence,
    _memory_value,
    _safe_float,
    _safe_int,
    _text,
)


def test_text_null_bytes_and_negative_limit() -> None:
    assert _text("hello\x00world", 20) == "helloworld"
    assert _text("hello", 0) == ""
    assert _text("hello", -5) == ""


def test_safe_int_and_safe_float_reject_booleans_and_non_finite() -> None:
    assert _safe_int(True, 42) == 42
    assert _safe_int(False, 42) == 42
    assert _safe_int(float("inf"), 10) == 10
    assert _safe_int(float("nan"), 10) == 10

    assert _safe_float(True, 1.5) == 1.5
    assert _safe_float(False, 1.5) == 1.5
    assert _safe_float(float("nan"), 2.5) == 2.5
    assert _safe_float(float("-inf"), 2.5) == 2.5


def test_bounded_sequence_rejects_strings_bytes_and_mappings() -> None:
    assert _bounded_sequence("string_input") == ()
    assert _bounded_sequence(b"bytes_input") == ()
    assert _bounded_sequence({"a": 1, "b": 2}) == ()
    assert _bounded_sequence([1, 2, 3], -1) == ()
    assert _bounded_sequence([1, 2, 3], 2) == (1, 2)


def test_memory_value_sanitizes_nan_inf_and_cycles() -> None:
    cyclic: dict[str, object] = {"score": float("nan"), "inf_val": float("inf"), "ok": 1.5}
    cyclic["self"] = cyclic

    result = _memory_value(cyclic)
    cyclic.clear()
    assert result["score"] == 0.0
    assert result["inf_val"] == 0.0
    assert result["ok"] == 1.5
    assert result["self"] == "<cycle>"


def test_record_finding_and_metadata_preserve_single_string_paths_and_evidence(tmp_path: Path, monkeypatch) -> None:
    from dataclasses import replace
    from types import SimpleNamespace
    from local_ai_hub import project_config

    monkeypatch.setattr(project_config, "resolve_project_context", lambda *args: SimpleNamespace(coordination_id="project-test"))
    recorded = []

    class FakeMemoryStore:
        enabled = True

        def record(self, rec, **kwargs):
            recorded.append(rec)
            return rec

    guard = AgentConsistencyGuard(
        memory_store=FakeMemoryStore(),
        repository_tools=SimpleNamespace(config={"server": {"state_dir": str(tmp_path / "state")}}),
    )
    req = guard._request_from_metadata(None, root=str(tmp_path), changed_paths="src/app.py")
    assert req is not None
    assert req.changed_paths == ("src/app.py",)
    req = replace(req, session_id="chat-test")

    rec = guard.record_finding(
        req,
        finding={"code": "test_finding"},
        evidence_ids="ev-single-1",
        path_refs="src/app.py",
        symbol_refs="my_func",
        confidence=float("nan"),
        retention_seconds=float("nan"),
    )
    assert rec is not None
    assert rec.evidence_ids == ("ev-single-1",)
    assert rec.path_refs == ("src/app.py",)
    assert rec.symbol_refs == ("my_func",)
    assert rec.confidence == 1.0


def test_record_metric_overflow_bool_and_reset() -> None:
    guard = AgentConsistencyGuard()
    assert guard.record_metric("reuse_candidates", float("inf")) == 0  # type: ignore[arg-type]
    assert guard.record_metric("reuse_candidates", True) == 0  # type: ignore[arg-type]
    assert guard.record_metric("reuse_candidates", 5) == 5
    guard.reset_metrics()
    assert guard.metrics_snapshot()["reuse_candidates"] == 0


def test_consistency_contract_rejects_retired_phase_and_metric_aliases(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="phase must be one of"):
        ConsistencyRequest(root=str(tmp_path), phase="verification")

    guard = AgentConsistencyGuard()
    assert guard.record_metric("unknown") == 0
    assert guard.record_metric("unknown_claim") == 0
    assert guard.record_metric("contract_mismatch") == 0
    assert guard.record_metric("degraded_fallback") == 0
    assert guard.record_metric("unknown_claims") == 1
    assert guard.record_metric("warning", severity="high-risk") == 1
    assert guard.metrics_snapshot()["warning_high"] == 1


def test_consistency_dataclasses_inspection_helpers(tmp_path: Path) -> None:
    req = ConsistencyRequest(
        root=str(tmp_path),
        changed_paths=("src/a.py",),
        override_reason="needed for migration",
        approval=True,
    )
    assert req.has_changed_paths() is True
    assert req.has_override() is True
    assert req.is_approved() is True

    empty_req = ConsistencyRequest(root=str(tmp_path))
    assert empty_req.has_changed_paths() is False
    assert empty_req.has_override() is False
    assert empty_req.is_approved() is False

    cand = ReuseCandidate("c1", "backend", "src/a.py", evidence_ids=("ev1",))
    assert cand.has_evidence() is True
    assert ReuseCandidate("c2", "backend", "src/b.py").has_evidence() is False

    mapping_ok = ContractMapping("endpoint", status="matched")
    assert mapping_ok.is_matched() is True
    assert mapping_ok.has_mismatches() is False

    mapping_bad = ContractMapping("response", status="mismatch", mismatches=("field_x",))
    assert mapping_bad.is_matched() is False
    assert mapping_bad.has_mismatches() is True

    warn_info = GuardWarning("info", "note", "info message")
    assert warn_info.is_blocking() is False
    assert warn_info.has_evidence() is False

    warn_bound = GuardWarning("boundary", "new_sym", "boundary message", evidence_ids=("ev1",), requires_approval=True)
    assert warn_bound.is_blocking() is True
    assert warn_bound.has_evidence() is True

    pack = AdaptiveContextPack(
        reuse_candidates=(cand,),
        warnings=(warn_info,),
        model_warnings=(warn_bound,),
    )
    assert pack.has_reuse_candidates() is True
    assert pack.has_warnings() is True
    assert pack.warning_count() == 2


def test_diff_analysis_status_distinguishes_unavailable_from_partial() -> None:
    assert AgentConsistencyGuard.diff_analysis_status(None) == "unavailable"
    assert AgentConsistencyGuard.diff_analysis_status("partial raw diff") == "unavailable"
    assert AgentConsistencyGuard.diff_analysis_status({"success": False, "error": "diff failed"}) == "unavailable"
    assert AgentConsistencyGuard.diff_analysis_status(
        {"success": False, "diff": "partial", "truncated": True},
    ) == "partial"
