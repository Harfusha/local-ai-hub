from __future__ import annotations

import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import preprocess_status
from local_ai_hub.app_status import _preprocessing_live_counters
from local_ai_hub.preprocess_storage import PreprocessStorageMixin


class _SyntheticOwner(PreprocessStorageMixin):
    PHASES = ("inventory", "hash", "files", "file_card_enrichment", "rag", "complete")
    CPU_INDEX_PHASES = ("hash",)
    CPU_INDEX_MEMORY_BYTES = 1

    def __init__(self, phase="files", *, accepted=True, error=False):
        self._step_locks_guard = threading.Lock()
        self._step_locks = {}
        self._active_step_status = {}
        self._stats_lock = threading.Lock()
        self._stats = {"project_step_contention": 0}
        self._paused = threading.Event()
        self._cpu_index_step = threading.local()
        self.cfg = {}
        self.phase = phase
        self.accepted = accepted
        self.error = error
        self.root = "synthetic-root"
        self.observed = {}
        self.scheduler = SimpleNamespace(
            acquire_background_cpu=self._admit,
            release_background_cpu=self._release,
        )

    def _background_work_allowed(self):
        return True

    def _exclusive_mode_active(self):
        return True

    def _warm_file_card_ready(self):
        return True

    def _warm_file_cards_due(self, root, **_kwargs):
        return True

    def _cpu_index_allow_foreground(self):
        return True

    def _observe(self, label):
        self.observed[label] = self.project_step_activity([self.root])["projects"].get(self.root)

    def _project_row(self, root):
        self._observe("claim")
        return {"root": root, "status": "running", "phase": self.phase, "paused": 0, "retry_after": 0}

    def _admit(self, *_args, **_kwargs):
        self._observe("admission")
        return {"state": "accepted", "lease_id": "synthetic"} if self.accepted else {"state": "capacity"}

    def _release(self, *_args):
        self._observe("release")

    def _step(self, _fresh):
        self._observe("executing")
        if self.error:
            raise ValueError("synthetic")
        return True

    def _mark_step_recovered(self, root):
        self._observe("cleanup")

    def _record_project_step_failure(self, root, *_args):
        self._observe("failure")

    def run(self, **kwargs):
        return self._run_project_step({"root": self.root, "status": "running", "phase": self.phase}, **kwargs)


@pytest.mark.parametrize(("phase", "options", "lane"), [
    ("files", {}, "ordinary"),
    ("hash", {"cpu_index_only": True}, "cpu_index"),
    ("file_card_enrichment", {"warm_cards_only": True}, "warm_cards_only"),
])
def test_actual_admitted_project_step_has_own_activity_not_just_slot(phase, options, lane):
    owner = _SyntheticOwner(phase)
    assert owner.run(**options) is True
    assert owner.observed["claim"]["state"] == "reserved"
    step = owner.observed["executing"]
    assert (step["state"], step["phase"], step["admission_lane"]) == ("executing", phase, lane)
    assert step["started_at"] > 0 and step["age_seconds"] >= 0
    assert owner.observed["cleanup"]["state"] == "reserved"
    assert owner.project_step_activity([owner.root])["projects"] == {}
    assert owner._active_step_status == {} and not owner.has_active_project_step()


def test_rejected_and_failed_steps_do_not_leave_executing_receipts():
    rejected = _SyntheticOwner("hash", accepted=False)
    assert rejected.run(cpu_index_only=True) is None
    assert "executing" not in rejected.observed and rejected._active_step_status == {}
    failed = _SyntheticOwner(error=True)
    assert failed.run() is None
    assert failed.observed["failure"]["state"] == "reserved"
    assert failed._active_step_status == {} and not failed.has_active_project_step()
    with failed._step_locks_guard:
        assert failed.project_step_activity([failed.root]) is None


def test_index_file_counts_known_zero_distinct_from_unavailable():
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE files(root TEXT)")
    assert preprocess_status._index_file_count_snapshot(SimpleNamespace(_connect=lambda: con), "synthetic", ["root"]) == ({}, True)
    assert preprocess_status._index_file_count_snapshot(None, "synthetic", ["root"]) == ({}, False)
    bad = sqlite3.connect(":memory:")
    assert preprocess_status._index_file_count_snapshot(SimpleNamespace(_connect=lambda: bad), "synthetic", ["root"]) == ({}, False)


def test_progress_does_not_invent_external_or_project_denominator():
    values = {"hashed": 0, "code_indexed": None, "deterministic": None, "lexical": 11,
              "rag_synced": 2, "usable_cards": 5}
    assert preprocess_status._observed_file_progress("code_index", 10, **values) is None
    assert preprocess_status._observed_file_progress("modules", 10, **values) is None
    assert preprocess_status._observed_file_progress("lexical", 10, **values) is None
    assert preprocess_status._observed_file_progress("files", 10, **values) == {
        "completed": 5, "total": 10, "unit": "files", "scope": "registered_files", "basis": "file_cards_usable",
    }


def test_storage_maintenance_projections_do_not_count_deferred_work_or_copy_detail():
    now = time.time()
    value = {"scope": "process_local_bounded_slices", "slices": {"orphan_content_cards": {
        "latest": {"state": "deferred", "attempted_at": now, "finished_at": now, "reason": "foreground_or_mode_busy",
                   "committed_removed_rows": 99, "more_in_this_pass": True, "private_path": "synthetic"},
        "last_committed": {"state": "committed", "attempted_at": now - 2, "finished_at": now - 1,
                           "committed_removed_rows": 0, "more_in_this_pass": False},
    }}}
    record = preprocess_status._storage_maintenance_projection(value)["slices"]["orphan_content_cards"]
    assert record["latest"]["committed_removed_rows"] is None and record["latest"]["more_in_this_pass"] is None
    assert record["last_committed"]["committed_removed_rows"] == 0
    assert record["last_committed"]["more_in_this_pass"] is False
    assert "private_path" not in str(record)


def test_live_counter_receipt_scope_and_known_values_only():
    value = {"scope": "process_local_since_hub_start", "sampled_at": time.time(),
             "counters": {"steps": 0, "gpu_card_steps": 1, "errors": False, "private_path": 3}}
    assert _preprocessing_live_counters(value)["counters"] == {"steps": 0, "gpu_card_steps": 1}
    assert _preprocessing_live_counters({**value, "sampled_at": None})["counters"] == {}
    assert _preprocessing_live_counters({**value, "scope": "unknown"}) is None


def test_status_snapshot_reuses_ready_probe_and_actual_owner_once(monkeypatch):
    from local_ai_hub import preprocess_rag_routes

    now = time.time()
    roots = [f"synthetic-{i}" for i in range(3)]
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE projects(root TEXT,workspace TEXT,status TEXT,phase TEXT,paused INT,retry_after REAL,updated_at REAL,last_complete_at REAL,next_check_at REAL,stats_json TEXT,last_error TEXT)")
    con.executemany("INSERT INTO projects VALUES(?,?,?,?,?,?,?,?,?,?,?)", [
        (r, "workspace", "running", "files", 0, 0, now, 0, 0, "{}", None) for r in roots
    ])
    counts = {"ready": 0, "activity": 0}
    monkeypatch.setattr(preprocess_status, "fetch_rag_workspace_stats", lambda *_args: None)
    monkeypatch.setattr(preprocess_status, "fetch_file_and_external_counts", lambda **_kwargs: (
        {r: (10, 8, 7, 6) for r in roots}, {r: {} for r in roots}, {r: 2 for r in roots}, {}, {}, {},
    ))
    monkeypatch.setattr(preprocess_status, "fetch_derived_index_counts", lambda *_args: ({}, {}, {}))
    monkeypatch.setattr(preprocess_status, "_project_git_identity", lambda _root: ("", False))
    monkeypatch.setattr(preprocess_status, "project_directory_available", lambda _root: True)
    monkeypatch.setattr(preprocess_status, "_metadata_only_worktree_alias", lambda _root: False)
    monkeypatch.setattr(preprocess_status, "calculate_speed_and_eta", lambda **_kw: ("idle", "—", 1.0))
    monkeypatch.setattr(preprocess_rag_routes, "structural_rag_request_status", lambda *_args: None)

    def ready():
        counts["ready"] += 1
        return False

    def activity(_roots):
        counts["activity"] += 1
        return {"sampled_at": now, "projects": {}}

    pre = SimpleNamespace(
        _connect=lambda: con, _background_work_allowed=lambda: True, _scheduler_background_allowed=lambda: True,
        _project_limit=lambda: 2, _file_card_enrichment_enabled=lambda: True,
        _configured_preprocessing_model=lambda: "synthetic", _file_card_pipeline_version=lambda: "synthetic",
        _status_cache={}, PHASES=_SyntheticOwner.PHASES, enabled=True, _paused=threading.Event(), cfg={},
        background_gpu=SimpleNamespace(enabled=True, cpu_fallback_enabled=False, ready=ready),
        code_index=None, deterministic=None, project_step_activity=activity,
    )
    status = preprocess_status.derive_preprocess_status(pre)
    assert counts == {"ready": 1, "activity": 1}
    assert status["activity_snapshot"]["executing_projects"] == 0
    assert status["queue_summary"]["running_slots"] == 3
    assert all(p["step_activity"]["state"] == "idle" for p in status["projects"])
    assert all(p["phase_progress_counts"]["completed"] == 6 for p in status["projects"])
    assert preprocess_status.derive_preprocess_status(pre)["snapshot_at"] == status["snapshot_at"]
    assert counts == {"ready": 1, "activity": 1}



def test_git_status_pointer_read_is_bounded_and_refuses_malformed():
    import io

    class Stream(io.BytesIO):
        def read(self, size=-1):
            observed.append(size)
            return super().read(size)

    for raw, expected in [(b"gitdir: ../main/.git\n", "gitdir: ../main/.git"),
                          (b"gitdir: " + b"x" * 10000, None),
                          (b"gitdir: x\nforeign", None), (b"\xff", None), (b"x\x00y", None)]:
        observed = []
        path = SimpleNamespace(open=lambda mode: Stream(raw))
        assert preprocess_status._read_git_status_pointer(path) == expected
        assert observed == [1025]


def test_git_status_identity_valid_link_and_oversize_fallback(tmp_path):
    root = tmp_path / "work"
    gitdir = tmp_path / "main" / ".git" / "worktrees" / "work"
    root.mkdir()
    gitdir.mkdir(parents=True)
    (root / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
    (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    assert preprocess_status._project_git_identity(str(root)) == (str(gitdir.parent.parent.resolve()), True)
    (gitdir / "commondir").write_bytes(b"/synthetic/foreign/" + b"x" * 10000)
    assert preprocess_status._project_git_identity(str(root)) == (str(root.resolve()), False)
    (root / ".git").write_bytes(b"gitdir: /synthetic/foreign/" + b"x" * 10000)
    assert preprocess_status._project_git_identity(str(root)) == (str(root.resolve()), False)


def test_configured_phase_complete_copy_uses_known_enrichment_not_100_percent():
    projects = [{"status": "complete", "project": "synthetic",
                 "pending_file_card_enrichment": 2, "unknown_file_card_enrichment": 1,
                 "terminal_file_card_enrichment": 0},
                {"status": "complete", "project": "synthetic2",
                 "pending_file_card_enrichment": 3, "unknown_file_card_enrichment": 0,
                 "terminal_file_card_enrichment": 4}]
    result = preprocess_status.format_global_diagnostic(enabled=True, is_paused=False, projects=projects, bg_allowed=True)
    assert "Configured preprocessing phases complete" in result
    assert "5 pending" in result and "1 outcome unknown" in result and "4 terminal failures" in result
    assert "100%" not in result and "up to date" not in result
    paused = preprocess_status.format_global_diagnostic(enabled=True, is_paused=True, projects=projects, bg_allowed=True)
    assert "GLOBALLY PAUSED" in paused
    missing = [{"status": "complete", "project": "synthetic", "pending_file_card_enrichment": True}]
    assert "pending" not in preprocess_status.format_global_diagnostic(
        enabled=True, is_paused=False, projects=missing, bg_allowed=True,
    )
