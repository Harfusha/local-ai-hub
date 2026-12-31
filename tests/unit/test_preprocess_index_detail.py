from __future__ import annotations

import pytest

from local_ai_hub.preprocess_status import _observed_file_progress, format_status_details


def _detail(phase, *, observed, legacy=0, total=10, count=0, status="running", paused=False,
            external=None, allowed=True, retry_after=0):
    measured = _observed_file_progress(
        phase, total, hashed=count, code_indexed=count if observed else None,
        deterministic=count if observed else None, lexical=count, rag_synced=count,
        usable_cards=count,
    ) if observed is not None else None
    return format_status_details(
        row={"last_error": "", "retry_after": retry_after, "paused": paused},
        status_str=status, phase_str=phase, phase_pct=round((count / total) * 100, 1) if total else 0.0,
        overall_progress=20, total_files=total, effective_file_cards=count, pending_stub_cards=0,
        rag_files=count, hashed_files=count, ci_count=legacy, det_count=legacy, source_count=count,
        module_count=1, external_indexes=external or {}, background_gpu=None, bg_allowed=allowed, project_limit=2,
        phase_progress_counts=measured,
    )[2]


@pytest.mark.parametrize("phase,label", [("code_index", "AST symbol extraction"), ("deterministic", "Facts & routes extraction")])
def test_external_index_detail_unknown_not_numeric_zero(phase, label):
    assert _detail(phase, observed=False) == f"{label} · progress unavailable"
    assert _detail(phase, observed=False, legacy=7) == f"{label} · progress unavailable"
    assert _detail(phase, observed=True) == f"{label}: 0/10 files (0.0%)"
    assert _detail(phase, observed=True, legacy=2, count=2) == f"{label}: 2/10 files (20.0%)"
    assert _detail(phase, observed=True, total=0) == f"{label} · no registered files"
    assert _detail(phase, observed=False, status="paused", paused=True) == "Project is paused"


@pytest.mark.parametrize("phase", ["serena_optional", "serena", "hash", "code_index", "lexical", "diagnostics"])
def test_queued_detail_describes_wait_instead_of_running_phase(phase):
    assert _detail(phase, observed=True, status="queued") == "Queued for worker execution"
    assert _detail(phase, observed=True, status="queued", allowed=False) == "Waiting for scheduler background capacity"
    assert _detail(phase, observed=True, status="queued", paused=True) == "Project is paused"


def test_queued_external_status_and_cooldown_do_not_claim_worker_activity(monkeypatch):
    monkeypatch.setattr("local_ai_hub.preprocess_status.time.time", lambda: 1000)
    external = {"serena": {"status": "ready"}}
    assert _detail("serena_optional", observed=True, status="queued",
                   external=external, retry_after=1060) == "Cooldown (60s remaining)"
    assert _detail("serena_optional", observed=True, status="queued", external=external) == "Queued for worker execution"


@pytest.mark.parametrize("observation", [None, {}, {"status": None}, {"status": ""}, {"status": True}])
def test_serena_status_requires_a_reported_value(observation):
    assert _detail("serena_optional", observed=True, external={"serena": observation}) == (
        "Serena LSP project indexing (unknown)"
    )
    assert _detail("serena_optional", observed=True, external={"serena": {"status": "running"}}) == (
        "Serena LSP project indexing (running)"
    )


def test_unrelated_phase_detail_keeps_existing_counts():
    assert _detail("hash", observed=True, count=2) == "Hashing content: 2/10 files (20.0%)"
    assert _detail("lexical", observed=True, count=2) == "FTS5 full-text indexing: 2/10 files (20.0%)"
