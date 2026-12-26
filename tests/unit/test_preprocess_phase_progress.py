from __future__ import annotations

import threading
from types import SimpleNamespace

from local_ai_hub import preprocess
from local_ai_hub import preprocess_status
from local_ai_hub.preprocess_storage import PreprocessStorageMixin


class _Clock:
    def __init__(self):
        self.now = 100.0

    def time(self):
        return self.now

    def monotonic(self):
        return self.now


class _Owner(PreprocessStorageMixin):
    PHASES = ("inventory", "hash", "code_index", "deterministic", "lexical", "rag", "files",
              "file_card_enrichment", "modules", "project", "serena_optional", "complete")
    CPU_INDEX_PHASES = ("hash", "code_index", "deterministic", "lexical")
    cfg = {}

    def __init__(self):
        self._paused = threading.Event()
        self._step_locks_guard = threading.Lock()
        self._step_locks = {}
        self._active_step_status = {}
        self._stats_lock = threading.Lock()
        self._stats = {"project_step_contention": 0}
        self._speed_tracker = {}
        self.phase = "inventory"
        self.count = 0
        self.row_reads = 0

    def _project_row(self, root):
        self.row_reads += 1
        return {"root": root, "phase": self.phase, "status": "running", "paused": 0, "retry_after": 0}

    def _background_work_allowed(self):
        return True

    def _warm_file_card_ready(self):
        return False

    def _step(self, row):
        self._record_progress(row["root"], self.count)
        return True

    def _mark_step_recovered(self, root):
        pass

    def _record_project_step_failure(self, *args):
        raise AssertionError(args)

    def _defer_project_step(self, *args):
        raise AssertionError(args)

    def admitted(self, root, phase, count):
        self.phase = phase
        self.count = count
        assert self._run_project_step({"root": root, "phase": phase, "status": "running"}) is True


def _sample(owner, root, phase, heartbeat, *, measured=True, completed=2, status="running"):
    observed = preprocess_status._observed_file_progress(
        phase, 10, hashed=completed, code_indexed=completed, deterministic=completed,
        lexical=completed, rag_synced=completed, usable_cards=completed,
    ) if measured else None
    return preprocess_status.calculate_speed_and_eta(
        root=root, status_str=status, phase_str=phase, phase_pct=20, total_files=10,
        effective_file_cards=completed, rag_files=completed, hashed_files=completed, ci_count=completed,
        det_count=completed, source_count=completed, external_indexes={}, speed_tracker=owner._speed_tracker,
        stats_lock=owner._stats_lock, row_updated_at=heartbeat, phase_progress_counts=observed,
    )


def test_current_phase_only_progress_and_heartbeat(monkeypatch, tmp_path):
    clock = _Clock()
    monkeypatch.setattr(preprocess, "time", clock)
    monkeypatch.setattr(preprocess_status, "time", clock)
    root = str(tmp_path)
    owner = _Owner()
    owner.admitted(root, "code_index", 100)
    clock.now = 101
    owner.admitted(root, "code_index", 100)
    assert _sample(owner, root, "code_index", 101) == ("100.0 files/s", "~1s", 0.0)

    clock.now = 102
    owner.admitted(root, "rag", 0)
    assert _sample(owner, root, "rag", 102) == ("batch in progress", "measuring…", None)
    clock.now = 105
    assert _sample(owner, root, "rag", 105) == ("batch in progress", "measuring…", None)

    clock.now = 106
    owner.admitted(root, "rag", 1)
    assert _sample(owner, root, "rag", 106) == ("batch in progress", "measuring…", 0.0)
    clock.now = 111
    owner.admitted(root, "rag", 2)
    assert _sample(owner, root, "rag", 111) == ("0.4 files/s", "~20s", 0.0)
    assert owner.row_reads == 5

    clock.now = 151
    assert _sample(owner, root, "rag", 151) == ("batch in progress", "measuring…", 40.0)
    assert len(owner._speed_tracker[root][1]) == 1
    assert owner.row_reads == 5


def test_phase_cycle_and_no_unsupported_eta(monkeypatch, tmp_path):
    clock = _Clock()
    monkeypatch.setattr(preprocess, "time", clock)
    monkeypatch.setattr(preprocess_status, "time", clock)
    root = str(tmp_path)
    owner = _Owner()
    owner.admitted(root, "hash", 2)
    clock.now = 101
    owner.admitted(root, "hash", 2)
    clock.now = 102
    owner.admitted(root, "inventory", 0)
    clock.now = 103
    owner.admitted(root, "hash", 0)
    assert _sample(owner, root, "hash", 103) == ("batch in progress", "measuring…", None)
    assert _sample(owner, root, "modules", 103, completed=10) == ("batch in progress", "—", None)
    assert _sample(owner, root, "project", 103, completed=10) == ("batch in progress", "—", None)

    owner.admitted(root, "serena_optional", 1)
    assert _sample(owner, root, "serena_optional", 103) == ("batch in progress", "—", None)
    owner._record_progress(root, 1)
    assert root not in owner._speed_tracker

    clock.now = 104
    owner.admitted(root, "file_card_enrichment", 1)
    clock.now = 109
    owner.admitted(root, "file_card_enrichment", 2)
    assert _sample(owner, root, "file_card_enrichment", 109) == ("0.4 cards/s", "—", 0.0)
    assert _sample(owner, root, "complete", 109, status="complete") == ("ready", "0s", None)


def test_unknown_denominator_never_invents_eta(monkeypatch, tmp_path):
    clock = _Clock()
    monkeypatch.setattr(preprocess, "time", clock)
    monkeypatch.setattr(preprocess_status, "time", clock)
    root = str(tmp_path)
    owner = _Owner()
    owner.admitted(root, "code_index", 3)
    clock.now = 103
    owner.admitted(root, "code_index", 3)
    assert _sample(owner, root, "code_index", 103, measured=False) == ("1.0 files/s", "—", 0.0)
    clock.now = 106
    assert _sample(owner, root, "code_index", 106, status="waiting") == ("idle", "—", 3.0)
