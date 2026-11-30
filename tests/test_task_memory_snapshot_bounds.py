from __future__ import annotations

import contextvars
import hashlib
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from local_ai_hub import project_config, repo_project_incidents, trace_context
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import AgentScope, ScopeContext
from local_ai_hub.agent_memory import MemoryStatus
from local_ai_hub.agent_memory import MemoryStore
from local_ai_hub.agent_context import ContextCompiler
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
from local_ai_hub.agent_tasks import GoalContract, TaskStore
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_memory import build_project_memory_record, memory_file_path
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
from local_ai_hub.agent_tasks import GoalContract, TaskStatus, TaskStore
from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_incidents import build_project_incident_record
from local_ai_hub.repo_project_memory import build_project_memory_record
import local_ai_hub.repo_project_incidents as repo_project_incidents
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
from local_ai_hub.token_accounting import json_tokens


guard_state = contextvars.ContextVar("test_snapshot_guard", default=None)
PROJECT_ID = "00000000-0000-0000-0000-0000000000a1"


class Memory:
    def __init__(self, root):
        self.records = [SimpleNamespace(
            record_id="memory-1", status=MemoryStatus.CONFIRMED,
            scope=AgentScope.SESSION, scope_id="session-a", expires_at=None,
            sensitivity="normal", source="user", confidence=1.0,
            created_at=1.0, updated_at=2.0, evidence_ids=(),
            provenance={"root": str(root), "version": "v1"},
        )]
        self.observed = []

    @contextmanager
    def task_retrieval_scope(self, goal, *, root, task_id):
        assert guard_state.get() is None
        token = guard_state.set((goal, root, task_id))
        try:
            yield
        finally:
            guard_state.reset(token)

    def observe(self, stage):
        self.observed.append((stage, guard_state.get(), trace_context.current(), threading.current_thread()))

    def diagnostic_summary(self, **kwargs):
        self.observe("diagnostics")
        return {}

    def find(self, **kwargs):
        self.observe("find")
        return []

    def find_for_context(self, **kwargs):
        self.observe("second_find")
        return self.records

    def task_relevance_score(self, record, goal, *, task_id):
        self.observe("ranking")
        return 1


class Compiler:
    def __init__(self, memory, content="verified useful fact"):
        self.memory = memory
        self.content = content

    def compile(self, request):
        self.memory.observe("compile")
        return SimpleNamespace(elements=tuple(
            SimpleNamespace(source_kind="memory_record", element_id=record.record_id, content=self.content)
            for record in self.memory.records
        ), warnings=())


@pytest.fixture
def setup(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    project_dir = root / ".local-ai-hub"
    (project_dir / "agent-os" / "memory").mkdir(parents=True)
    (project_dir / "agent-os" / "incidents").mkdir(parents=True)
    (project_dir / "project.json").write_text(
        json.dumps({"schema_version": 1, "project_id": PROJECT_ID, "mode": "shared"}),
        encoding="utf-8",
    )
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    control = root / ".local-ai-hub"
    (control / "agent-os" / "incidents").mkdir(parents=True)
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    tasks = TaskStore(AgentStateStore(tmp_path / "state.sqlite3"))
    memory = Memory(root)
    compiler = Compiler(memory)
    incidents = SimpleNamespace()
    tasks.set_memory_adoption(memory_store=memory, context_compiler=compiler, incident_store=incidents)
    monkeypatch.setattr(project_config, "resolve_project_context", lambda *args: SimpleNamespace(coordination_id=PROJECT_ID))
    context = ScopeContext(repository_id=str(root), task_id="snapshot-task", session_id="session-a", branch="main")
    return tasks, memory, compiler, incidents, root, context


def lookup(setup, *, previous=None):
    tasks, _, _, _, root, context = setup
    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    try:
        return tasks._task_memory_context("snapshot-task", GoalContract(goal="use verified fact"), context, root_override=str(root), previous=previous)
    finally:
        trace_context.reset_context(token)


def lookup_after_bounded_deadline(setup, *, previous=None):
    tasks = setup[0]
    for _ in range(3):
        snapshot = lookup(setup, previous=previous)
        if snapshot is None or snapshot["warnings"] != [{"code": "memory_lookup_deadline_exceeded"}]:
            return snapshot
        assert tasks._memory_lookup_slots.acquire(timeout=3), "memory worker did not finish after deadline"
        tasks._memory_lookup_slots.release()
    return snapshot


def task_after_bounded_deadline(tasks, task):
    for attempt in range(3):
        snapshot = task.checkpoint.state_data.get("memory_context", {})
        if snapshot.get("items") or snapshot.get("warnings") != [{"code": "memory_lookup_deadline_exceeded"}]:
            return task
        assert tasks._memory_lookup_slots.acquire(timeout=3), "memory worker did not finish after deadline"
        tasks._memory_lookup_slots.release()
        if task.status is TaskStatus.DRAFT:
            tasks.transition(task.task_id, TaskStatus.PLANNED, actor="user", reason="resume scoped lookup")
        elif task.status is TaskStatus.ACTIVE:
            task = tasks.transition(
                task.task_id, TaskStatus.BLOCKED, actor="user", reason="retry bounded scoped lookup",
                idempotency_key=f"memory-retry-block-{task.task_id}-{attempt}",
            )
        task = tasks.resume(task.task_id, actor="user", idempotency_key=f"scoped-resume-{task.task_id}-{attempt}")
    return task


def publish_incident(root, payload):
    record = build_project_incident_record(RepoKnowledgeStore(root), payload)
    path = root / ".local-ai-hub" / "agent-os" / "incidents" / f"{record['id']}.json"
    path.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return record


@pytest.mark.parametrize("stage", ["resolve", "compile", "diagnostics", "find", "second_find", "ranking", "negative"])
def test_deadline_bounds_real_blocking_backend_at_every_lookup_stage(setup, monkeypatch, stage):
    tasks, memory, compiler, incidents, _, _ = setup
    entered, release = threading.Event(), threading.Event()
    if stage == "negative":
        memory.records = []
        monkeypatch.setattr(compiler, "compile", lambda request: SimpleNamespace(elements=(), warnings=()))
    targets = {
        "resolve": (project_config, "resolve_project_context"),
        "compile": (compiler, "compile"),
        "diagnostics": (memory, "diagnostic_summary"),
        "find": (memory, "find"),
        "second_find": (memory, "find_for_context"),
        "ranking": (memory, "task_relevance_score"),
        "negative": (repo_project_incidents, "list_project_incidents"),
    }
    target, name = targets[stage]
    original = getattr(target, name)

    def blocked(*args, **kwargs):
        entered.set()
        release.wait(3)  # Baseline remains bounded while proving its sync wait.
        return original(*args, **kwargs)

    monkeypatch.setattr(target, name, blocked)
    try:
        started = time.perf_counter()
        snapshot = lookup(setup)
        elapsed = time.perf_counter() - started
        assert entered.is_set()
        assert elapsed < 1.2  # 1s deadline plus scheduling tolerance.
        assert snapshot["items"] == []
        assert snapshot["warnings"] == [{"code": "memory_lookup_deadline_exceeded"}]
        assert json_tokens(snapshot) <= 512
        assert snapshot["estimated_tokens"] == json_tokens(snapshot)
    finally:
        release.set()


def test_concurrent_never_returning_backend_has_bounded_admission_and_daemon_worker(setup, monkeypatch):
    _, memory, compiler, _, _, _ = setup
    entered, release = threading.Event(), threading.Event()
    workers = []

    def blocked(request):
        workers.append(threading.current_thread())
        entered.set()
        release.wait()
        return SimpleNamespace(elements=(), warnings=())

    monkeypatch.setattr(compiler, "compile", blocked)
    pool = ThreadPoolExecutor(max_workers=8)
    try:
        first = pool.submit(lookup, setup)
        assert entered.wait(1)
        others = [pool.submit(lookup, setup) for _ in range(7)]
        first_snapshot = first.result(timeout=1.3)
        snapshots = [future.result(timeout=0.3) for future in others]
        assert len(workers) == 1
        assert workers[0].daemon
        assert first_snapshot["warnings"] == [{"code": "memory_lookup_deadline_exceeded"}]
        assert all(snapshot["warnings"] == [{"code": "memory_lookup_busy"}] for snapshot in snapshots)
        assert all(json_tokens(snapshot) <= 512 for snapshot in [first_snapshot, *snapshots])
        assert all(snapshot["estimated_tokens"] == json_tokens(snapshot) for snapshot in [first_snapshot, *snapshots])
    finally:
        release.set()
        pool.shutdown(wait=True)


def test_relevance_guard_and_trace_context_cover_all_steps_and_reset_between_requests(setup):
    _, memory, _, _, root, context = setup
    before = asdict(context)
    snapshots = [lookup_after_bounded_deadline(setup), lookup_after_bounded_deadline(setup)]
    assert all(snapshot["items"][0]["id"] == "memory-1" for snapshot in snapshots)
    expected = ("use verified fact", str(root), "snapshot-task")
    assert {entry[0] for entry in memory.observed} >= {"compile", "diagnostics", "find", "second_find"}
    assert all(entry[1] == expected for entry in memory.observed)
    assert all(entry[2]["request_id"] == "trace-request" for entry in memory.observed)
    assert all("tenant" not in entry[2] for entry in memory.observed)
    assert len({entry[3].ident for entry in memory.observed}) == 1
    assert all(entry[3].daemon for entry in memory.observed)
    assert guard_state.get() is None
    assert asdict(context) == before
    mismatch = lookup(setup, previous={"tenant_key": "other-tenant"})
    assert mismatch["items"] == []
    assert mismatch["warnings"] == [{"code": "memory_snapshot_requires_offline_conversion"}]


def test_metadata_heavy_snapshot_budget_counts_entire_serialized_envelope(setup):
    _, memory, compiler, _, _, _ = setup
    record = memory.records[0]
    record.record_id = "mem-" + "a" * 24
    record.evidence_ids = tuple("ev_" + hashlib.sha256(str(index).encode()).hexdigest()[:24] for index in range(4))
    record.provenance["version"] = "version-" + "b" * 32
    record.provenance["repository_revision"] = "c" * 32
    compiler.content = "verified useful fact " * 500
    snapshot = lookup_after_bounded_deadline(setup)
    assert json_tokens(snapshot) <= 512
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    assert snapshot["items"], repr(snapshot)
=======
    assert snapshot["items"], snapshot.get("warnings")
>>>>>>> codex/pr9-v4-snapshot
=======
    assert snapshot["items"], snapshot.get("warnings")
>>>>>>> codex/pr9-v4-completion
=======
    assert snapshot["items"], snapshot.get("warnings")
>>>>>>> codex/pr9-v4-final-publish-20261130
    item = snapshot["items"][0]
    assert item["id"] == record.record_id
    assert item["scope_id"] == record.scope_id
    assert item["version"] == record.provenance["version"]
    assert item["provenance"]["evidence_ids"] == list(record.evidence_ids)
    assert item["provenance"]["repository_revision"] == "c" * 32
    assert item["validity"]["expires_at"] is None
    assert snapshot["estimated_tokens"] == json_tokens(snapshot)


<<<<<<< HEAD
def test_negative_knowledge_uses_canonical_project_incident_revision(setup, monkeypatch):
    _, memory, _, _, _, _ = setup
    memory.records = []
    payload = {"verified_fix": "verified reusable recovery", "error_class": "failure", "updated_at": 2.0, "confidence": 1.0}
    monkeypatch.setattr(repo_project_incidents, "list_project_incidents", lambda *_args, **_kwargs: [
        {"id": "fresh", "project_id": PROJECT_ID, "payload": payload,
         "provenance": {"repository_revision": "rev-7"}},
    ])
    snapshot = lookup(setup)
=======
def test_negative_knowledge_preserves_version_expiry_and_skips_invalid_expired(setup):
    _, memory, _, _, root, _ = setup
    memory.records = []
    expiry = time.time() + 600
    base = {
        "operation_class": "verification", "error_class": "verified_failure",
        "signature_hash": "a1b2c3d4e5f607182930", "resolved": True,
        "verified_fix": "confirmed reusable recovery", "state_revision": "rev-7",
        "updated_at": 2.0, "confidence": 1.0,
    }
    publish_incident(root, {"incident_id": "fresh", **base, "expires_at": expiry})
    publish_incident(root, {"incident_id": "expired", **base, "expires_at": time.time() - 1})
    snapshot = lookup_after_bounded_deadline(setup)
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    assert [item["id"] for item in snapshot["items"]] == ["fresh"]
    assert snapshot["items"][0]["version"] == "rev-7"
    assert json_tokens(snapshot) <= 512


def test_empty_relevant_snapshot_is_silent(setup):
    setup[1].records = []
    assert lookup(setup) is None
    retired = lookup(setup, previous={"tenant_key": ""})
    assert retired["warnings"] == [{"code": "memory_snapshot_requires_offline_conversion"}]


def test_unavailable_snapshot_accounts_for_entire_warning_envelope(setup, monkeypatch):
    def unavailable(request):
        raise RuntimeError("private backend error detail")

    monkeypatch.setattr(setup[2], "compile", unavailable)
    snapshot = lookup_after_bounded_deadline(setup)
    assert snapshot["warnings"] == [{"code": "memory_context_unavailable"}]
    assert snapshot["estimated_tokens"] == json_tokens(snapshot)
    assert 0 < snapshot["estimated_tokens"] <= 512
    assert snapshot["instruction"] == ""
    assert "private backend error detail" not in repr(snapshot)


def test_invalid_canonical_incident_fails_closed_with_warning(setup):
    _, memory, _, _, root, _ = setup
    memory.records = []
    record = publish_incident(root, {
        "incident_id": "invalid", "operation_class": "verification",
        "error_class": "verified_failure", "signature_hash": "a1b2c3d4e5f607182932",
        "resolved": True, "verified_fix": "verified recovery",
    })
    path = root / ".local-ai-hub" / "agent-os" / "incidents" / f"{record['id']}.json"
    record["payload"]["expires_at"] = "broken"
    path.write_text(json.dumps(record), encoding="utf-8")
    snapshot = lookup_after_bounded_deadline(setup)
    assert snapshot["items"] == []
    assert snapshot["warnings"] == [{"code": "negative_knowledge_unavailable"}]


@pytest.mark.parametrize("durable_commit_delay_seconds", [0.0, 0.35], ids=["normal-commit", "slow-commit"])
def test_task_creation_continues_when_real_backend_is_blocked(setup, monkeypatch, durable_commit_delay_seconds):
    tasks, _, compiler, _, root, context = setup
    release = threading.Event()
    entered, finished = threading.Event(), threading.Event()
    timings = {}
    original_lookup = tasks._task_memory_context
    original_commit = tasks._commit_create

    def blocked_compile(request):
        entered.set()
        try:
            return release.wait(30)
        finally:
            finished.set()

    def measured_lookup(*args, **kwargs):
        started = time.perf_counter()
        try:
            return original_lookup(*args, **kwargs)
        finally:
            timings["memory_lookup_seconds"] = time.perf_counter() - started
            timings["backend_entered_before_lookup_return"] = entered.is_set()
            timings["backend_finished_before_lookup_return"] = finished.is_set()

    def delayed_commit(*args, **kwargs):
        started = time.perf_counter()
        try:
            time.sleep(durable_commit_delay_seconds)
            return original_commit(*args, **kwargs)
        finally:
            timings["durable_commit_seconds"] = time.perf_counter() - started

    monkeypatch.setattr(compiler, "compile", blocked_compile)
    monkeypatch.setattr(tasks, "_task_memory_context", measured_lookup)
    monkeypatch.setattr(tasks, "_commit_create", delayed_commit)
    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    try:
        task = tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
            GoalContract(goal="use verified fact", acceptance_criteria=("verified memory context",)),
            context, task_id="snapshot-task", repo_root=str(root),
=======
            GoalContract(
                goal="use verified fact",
                acceptance_criteria=("memory snapshot",),
                slo_profile={"verified_execution": {"version": 1, "units": {
                    "memory snapshot": {"evidence_type": "test"},
                }}},
            ),
            context,
            task_id="snapshot-task",
            repo_root=str(root),
>>>>>>> origin/feat/verified-execution-engine
        )
        # The lookup owns the one-second deadline. Durable SQLite commits run
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
            GoalContract(goal="use verified fact", acceptance_criteria=("tests",)),
            context, task_id="snapshot-task", repo_root=str(root),
        )
        # The lookup owns the bounded deadline. Durable SQLite commits run
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
        # afterwards and must not be mistaken for a blocked memory backend.
        assert timings["memory_lookup_seconds"] < 1.2, timings
        assert timings["backend_entered_before_lookup_return"], timings
        assert not timings["backend_finished_before_lookup_return"], timings
        assert timings["durable_commit_seconds"] >= durable_commit_delay_seconds, timings
        assert task.task_id == "snapshot-task"
        assert task.checkpoint.state_data["memory_context"]["warnings"] == [{"code": "memory_lookup_deadline_exceeded"}]
        stored = tasks.get(task.task_id)
        assert stored is not None
        assert stored.checkpoint.state_data["memory_context"] == task.checkpoint.state_data["memory_context"]
    finally:
        release.set()
        trace_context.reset_context(token)
        assert finished.wait(3)


def test_deadline_covers_relevance_guard_entry_without_late_compile(setup, monkeypatch):
    _, memory, compiler, _, _, _ = setup
    entered, release, exited = threading.Event(), threading.Event(), threading.Event()
    calls = []

    @contextmanager
    def blocked_guard(*args, **kwargs):
        entered.set()
        release.wait(3)
        try:
            yield
        finally:
            exited.set()

    monkeypatch.setattr(memory, "task_retrieval_scope", blocked_guard)
    monkeypatch.setattr(compiler, "compile", lambda request: calls.append(request))
    try:
        started = time.perf_counter()
        snapshot = lookup(setup)
        assert time.perf_counter() - started < 1.2
        assert entered.is_set()
        assert snapshot["warnings"] == [{"code": "memory_lookup_deadline_exceeded"}]
    finally:
        release.set()
    assert exited.wait(1)
    assert calls == []


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
def test_negative_snapshot_uses_full_canonical_incident_record(setup, monkeypatch):
    _, memory, _, _, _, _ = setup
    memory.records = []
    monkeypatch.setattr(repo_project_incidents, "list_project_incidents", lambda *_args, **_kwargs: [{
        "id": "full-incident", "project_id": PROJECT_ID,
        "payload": {"verified_fix": "verified fix", "error_class": "RuntimeError", "updated_at": 2.0},
        "provenance": {"repository_revision": "rev-9"},
    }])
    snapshot = lookup(setup)
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
def test_negative_incident_context_preserves_canonical_revision_and_expiry(setup):
    _, memory, _, _, root, _ = setup
    memory.records = []
    expiry = time.time() + 600
    publish_incident(root, {
        "incident_id": "full-incident", "operation_class": "verification",
        "error_class": "verified_failure", "signature_hash": "a1b2c3d4e5f607182931",
        "resolved": True, "verified_fix": "verified fix", "state_revision": "rev-9",
        "expires_at": expiry,
    })
    snapshot = lookup_after_bounded_deadline(setup)
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    assert snapshot["items"][0]["version"] == "rev-9"


def test_real_create_and_resume_keep_older_goal_fact_ahead_of_general_conventions(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    project_dir = root / ".local-ai-hub"
    (project_dir / "agent-os" / "memory").mkdir(parents=True)
    (project_dir / "project.json").write_text(
        json.dumps({"schema_version": 1, "project_id": PROJECT_ID, "mode": "shared"}),
        encoding="utf-8",
    )
=======
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    control = root / ".local-ai-hub"
    (control / "agent-os" / "memory").mkdir(parents=True)
    (control / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
<<<<<<< HEAD
<<<<<<< HEAD
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-completion
=======
>>>>>>> codex/pr9-v4-final-publish-20261130
    state = AgentStateStore(tmp_path / "ranked-state.sqlite3")
    tasks = TaskStore(state)
    memory = MemoryStore(state)
    compiler = ContextCompiler(state, task_store=tasks, memory_store=memory)
    tasks.set_memory_adoption(memory_store=memory, context_compiler=compiler)
    repository_id = project_config.resolve_project_context(root, tmp_path).coordination_id
    assert repository_id
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
    wanted = build_project_memory_record(RepoKnowledgeStore(root), {
        "record_id": "mem-renderer-theme", "kind": "fact", "scope": "project",
        "key": "renderer theme cache invalidation",
        "value": "Renderer theme cache invalidation uses the theme revision",
    })
    memory_file_path(root, wanted["id"]).write_text(json.dumps(wanted), encoding="utf-8")
    for index in range(25):
        convention = build_project_memory_record(RepoKnowledgeStore(root), {
            "record_id": f"mem-rule-{index}", "kind": "rule", "scope": "project",
            "key": f"rule{index}", "value": "Keep files immutable",
        })
        memory_file_path(root, convention["id"]).write_text(json.dumps(convention), encoding="utf-8")
=======
    store = RepoKnowledgeStore(root)

    def publish_memory(record_id, kind, key, value):
        record = build_project_memory_record(store, {
            "record_id": record_id, "kind": kind, "scope": "project", "key": key,
            "value": value, "confidence": 1.0, "source": "user",
        })
        (control / "agent-os" / "memory" / f"{record_id}.json").write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8",
        )
        return record_id

    wanted_id = publish_memory(
        "mem-renderer-theme-cache", "fact", "renderer theme cache invalidation",
        "Renderer theme cache invalidation uses the theme revision",
    )
    for index in range(25):
        publish_memory(f"mem-rule-{index:02d}", "rule", f"rule{index}", "Keep files immutable")
>>>>>>> codex/pr9-v4-snapshot
=======
    store = RepoKnowledgeStore(root)

    def publish_memory(record_id, kind, key, value):
        record = build_project_memory_record(store, {
            "record_id": record_id, "kind": kind, "scope": "project", "key": key,
            "value": value, "confidence": 1.0, "source": "user",
        })
        (control / "agent-os" / "memory" / f"{record_id}.json").write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8",
        )
        return record_id

    wanted_id = publish_memory(
        "mem-renderer-theme-cache", "fact", "renderer theme cache invalidation",
        "Renderer theme cache invalidation uses the theme revision",
    )
    for index in range(25):
        publish_memory(f"mem-rule-{index:02d}", "rule", f"rule{index}", "Keep files immutable")
>>>>>>> codex/pr9-v4-completion
=======
    store = RepoKnowledgeStore(root)

    def publish_memory(record_id, kind, key, value):
        record = build_project_memory_record(store, {
            "record_id": record_id, "kind": kind, "scope": "project", "key": key,
            "value": value, "confidence": 1.0, "source": "user",
        })
        (control / "agent-os" / "memory" / f"{record_id}.json").write_text(
            json.dumps(record, ensure_ascii=False), encoding="utf-8",
        )
        return record_id

    wanted_id = publish_memory(
        "mem-renderer-theme-cache", "fact", "renderer theme cache invalidation",
        "Renderer theme cache invalidation uses the theme revision",
    )
    for index in range(25):
        publish_memory(f"mem-rule-{index:02d}", "rule", f"rule{index}", "Keep files immutable")
>>>>>>> codex/pr9-v4-final-publish-20261130
    compiled_ids = []
    compile_context = compiler.compile

    def observed_compile(request):
        result = compile_context(request)
        compiled_ids.append({element.element_id for element in result.elements if element.source_kind == "memory_record"})
        return result

    compiler.compile = observed_compile
    token = trace_context.set_context(agent="trace-agent", request_id="trace-request")
    try:
        task = tasks.create(
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
            GoalContract(
                goal="Fix renderer theme cache invalidation",
<<<<<<< HEAD
                acceptance_criteria=("renderer theme invalidation is verified",),
=======
                acceptance_criteria=("memory snapshot",),
                slo_profile={"verified_execution": {"version": 1, "units": {
                    "memory snapshot": {"evidence_type": "test"},
                }}},
>>>>>>> origin/feat/verified-execution-engine
            ),
            ScopeContext(repository_id=repository_id, task_id="ranked-snapshot"),
            task_id="ranked-snapshot", repo_root=str(root),
        )
        assert wanted["id"] in compiled_ids[-1]
        created_snapshot = task.checkpoint.state_data["memory_context"]
        assert created_snapshot["items"][0]["id"] == wanted["id"]
        assert json_tokens(created_snapshot) <= 512
        resumed = tasks.resume(task.task_id, actor="user", idempotency_key="ranked-resume")
        assert wanted["id"] in compiled_ids[-1]
        snapshot = resumed.checkpoint.state_data["memory_context"]
        assert snapshot["items"][0]["id"] == wanted["id"]
=======
            GoalContract(goal="Fix renderer theme cache invalidation", acceptance_criteria=("Keep ranking stable",)),
            ScopeContext(repository_id=repository_id, task_id="ranked-snapshot"),
            task_id="ranked-snapshot", repo_root=str(root),
        )
        task = task_after_bounded_deadline(tasks, task)
        assert wanted_id in compiled_ids[-1]
        created_snapshot = task.checkpoint.state_data["memory_context"]
        assert created_snapshot["items"][0]["id"] == wanted_id
        assert json_tokens(created_snapshot) <= 512
        resumed = tasks.resume(task.task_id, actor="user", idempotency_key="ranked-resume")
        resumed = task_after_bounded_deadline(tasks, resumed)
        assert wanted_id in compiled_ids[-1]
        snapshot = resumed.checkpoint.state_data["memory_context"]
        assert snapshot["items"][0]["id"] == wanted_id
>>>>>>> codex/pr9-v4-snapshot
=======
            GoalContract(goal="Fix renderer theme cache invalidation", acceptance_criteria=("Keep ranking stable",)),
            ScopeContext(repository_id=repository_id, task_id="ranked-snapshot"),
            task_id="ranked-snapshot", repo_root=str(root),
        )
        task = task_after_bounded_deadline(tasks, task)
        assert wanted_id in compiled_ids[-1]
        created_snapshot = task.checkpoint.state_data["memory_context"]
        assert created_snapshot["items"][0]["id"] == wanted_id
        assert json_tokens(created_snapshot) <= 512
        resumed = tasks.resume(task.task_id, actor="user", idempotency_key="ranked-resume")
        resumed = task_after_bounded_deadline(tasks, resumed)
        assert wanted_id in compiled_ids[-1]
        snapshot = resumed.checkpoint.state_data["memory_context"]
        assert snapshot["items"][0]["id"] == wanted_id
>>>>>>> codex/pr9-v4-completion
=======
            GoalContract(goal="Fix renderer theme cache invalidation", acceptance_criteria=("Keep ranking stable",)),
            ScopeContext(repository_id=repository_id, task_id="ranked-snapshot"),
            task_id="ranked-snapshot", repo_root=str(root),
        )
        task = task_after_bounded_deadline(tasks, task)
        assert wanted_id in compiled_ids[-1]
        created_snapshot = task.checkpoint.state_data["memory_context"]
        assert created_snapshot["items"][0]["id"] == wanted_id
        assert json_tokens(created_snapshot) <= 512
        resumed = tasks.resume(task.task_id, actor="user", idempotency_key="ranked-resume")
        resumed = task_after_bounded_deadline(tasks, resumed)
        assert wanted_id in compiled_ids[-1]
        snapshot = resumed.checkpoint.state_data["memory_context"]
        assert snapshot["items"][0]["id"] == wanted_id
>>>>>>> codex/pr9-v4-final-publish-20261130
        assert json_tokens(snapshot) <= 512
    finally:
        trace_context.reset_context(token)


def test_scorer_only_receives_scope_validated_compiled_records(setup, monkeypatch):
    _, memory, compiler, _, root, _ = setup
    valid = memory.records[0]
    foreign = SimpleNamespace(**{**vars(valid), "record_id": "foreign", "scope_id": str(root.parent / "foreign"), "provenance": {"root": str(root.parent / "foreign")}})
    uncompiled = SimpleNamespace(**{**vars(valid), "record_id": "uncompiled"})
    memory.records = [valid, foreign, uncompiled]
    monkeypatch.setattr(compiler, "compile", lambda request: SimpleNamespace(elements=tuple(
        SimpleNamespace(source_kind="memory_record", element_id=record.record_id, content="verified useful fact")
        for record in (valid, foreign)
    ), warnings=()))
    scored = []

    def score(record, goal, *, task_id):
        scored.append(record.record_id)
        return 100

    monkeypatch.setattr(memory, "task_relevance_score", score)
    snapshot = lookup(setup)
    assert scored == [valid.record_id]
    assert [item["id"] for item in snapshot["items"]] == [valid.record_id]
