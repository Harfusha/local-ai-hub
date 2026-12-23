from __future__ import annotations

from types import SimpleNamespace

from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract, TaskCheckpoint, TaskStore
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.artifacts import ArtifactStore
from local_ai_hub.change_task_context import attach_task_context, task_verification_candidates
from local_ai_hub.command_broker import CommandBroker


def _project_task_receipt_after_restart(state_path, artifact_path, task_id, revision, result_queue):
    from pathlib import Path

    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_tasks import TaskStore
    from local_ai_hub.agent_verification import VerificationStore
    from local_ai_hub.artifacts import ArtifactStore
    from local_ai_hub.change_task_context import attach_task_context

    state = AgentStateStore(Path(state_path))
    tasks = TaskStore(state)
    artifacts = ArtifactStore(Path(artifact_path))
    store = VerificationStore(state, task_store=tasks, artifact_store=artifacts)
    broker = CommandBroker({
        "server": {"state_dir": str(Path(state_path).parent / "commands")},
        "commands": {"enabled": True},
    }, artifacts=artifacts)
    broker.set_task_store(tasks)
    broker.set_verification_store(store)
    store.set_command_execution_record_lookup(broker.get_command_execution_record)
    task = SimpleNamespace(
        task_id=task_id,
        checkpoint=SimpleNamespace(affected_paths=("src/a.py",)),
        contract=SimpleNamespace(goal="change a"),
    )
    plan = {"success": True, "clusters": [{"group_key": "group-a", "files": ["src/a.py"]}]}
    service = SimpleNamespace(
        repo_state=SimpleNamespace(fingerprint=lambda root, force: {"fingerprint": revision}),
        verification_store=store,
    )
    attach_task_context(service, plan, [task], str(Path(state_path).parent),
                        revision_before=revision, truncated=False)
    result_queue.put(plan)


def test_task_receipts_are_current_candidates_not_commit_proof(tmp_path):
    task = SimpleNamespace(
        task_id="task-1", checkpoint=SimpleNamespace(affected_paths=("src/a.py",)),
        contract=SimpleNamespace(goal="change a"),
    )
    receipt = SimpleNamespace(passed=True, repository_revision="r1", criterion="test", receipt_id="receipt-current")
    stale = SimpleNamespace(passed=True, repository_revision="r0", criterion="test", receipt_id="receipt-stale")
    verification = SimpleNamespace(completion=lambda task_id, current_revision: SimpleNamespace(
        complete=True, satisfied_criteria=("test",), unsatisfied_criteria=(), stale_criteria=(),
        receipts=(receipt, stale),
    ))
    service = SimpleNamespace(
        repo_state=SimpleNamespace(fingerprint=lambda root, force: {"fingerprint": "r1"}),
        verification_store=verification,
    )
    result = {"success": True, "clusters": [{"files": ["src/a.py"]}, {"files": ["src/b.py"]}]}
    attach_task_context(service, result, [task], str(tmp_path), revision_before="r1", truncated=False)
    match = result["clusters"][0]["task_candidates"][0]
    assert match["verification"]["receipt_ids"] == ["receipt-current"]
    assert match["verification"]["commit_verified"] is False
    assert not result["clusters"][1]["task_candidates"]
    assert result["task_context"]["commit_receipt_reuse_authorized"] is False
    assert task_verification_candidates(service, task, "")["status"] == "unknown"


def test_shared_task_association_projects_uncertain_group_relation(tmp_path):
    task = SimpleNamespace(
        task_id="task-shared", checkpoint=SimpleNamespace(affected_paths=("src/a.py", "src/b.py")),
        contract=SimpleNamespace(goal="change both modules"),
    )
    service = SimpleNamespace(repo_state=SimpleNamespace(fingerprint=lambda root, force: {"fingerprint": "r1"}))
    result = {
        "success": True,
        "clusters": [
            {"group_key": "group-a", "files": ["src/a.py"]},
            {"group_key": "group-b", "files": ["src/b.py"]},
        ],
        "dependency_plan": {"dependencies_verified": False, "coverage": {
            "complete": False, "unmodeled_edge_classes": ["task_associations"],
        }},
    }

    attach_task_context(service, result, [task], str(tmp_path), revision_before="r1", truncated=False)

    assert result["dependency_plan"]["uncertain_relations"] == [{
        "source_group_key": "group-a",
        "target_group_key": "group-b",
        "kind": "shared_task_association_candidate",
        "certainty": "uncertain_candidate",
        "ordering_applied": False,
        "evidence": [{"task_id": "task-shared", "association": "checkpoint_path_overlap"}],
    }]
    assert result["dependency_plan"]["dependencies_verified"] is False
    assert result["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["task_associations"]
    assert result["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == []


def test_shared_task_relation_candidates_are_bounded_and_count_omissions(tmp_path):
    paths = tuple(f"src/{index}.py" for index in range(12))
    task = SimpleNamespace(
        task_id="task-many", checkpoint=SimpleNamespace(affected_paths=paths),
        contract=SimpleNamespace(goal="change related modules"),
    )
    service = SimpleNamespace(repo_state=SimpleNamespace(fingerprint=lambda root, force: {"fingerprint": "r1"}))
    result = {
        "success": True,
        "clusters": [{"group_key": f"group-{index:02}", "files": [path]} for index, path in enumerate(paths)],
        "dependency_plan": {"dependencies_verified": False},
    }

    attach_task_context(service, result, [task], str(tmp_path), revision_before="r1", truncated=False)

    assert len(result["dependency_plan"]["uncertain_relations"]) == 16
    assert result["dependency_plan"]["uncertain_relations_omitted"] == 50


def test_task_acceptance_criteria_expose_verified_failed_and_stale_states(tmp_path):
    task = SimpleNamespace(task_id="task-1")
    receipts = (
        SimpleNamespace(passed=True, repository_revision="r1", criterion="tests", receipt_id="receipt-pass"),
        SimpleNamespace(passed=False, repository_revision="r1", criterion="lint", receipt_id="receipt-fail"),
        SimpleNamespace(passed=True, repository_revision="r0", criterion="security", receipt_id="receipt-stale"),
    )
    verification = SimpleNamespace(completion=lambda task_id, current_revision: SimpleNamespace(
        complete=False, satisfied_criteria=("tests",), unsatisfied_criteria=("lint",),
        stale_criteria=("security",), receipts=receipts,
    ))
    service = SimpleNamespace(verification_store=verification)

    result = task_verification_candidates(service, task, "r1")

    assert result["acceptance_criteria"] == [
        {"criterion": "lint", "status": "failed", "receipt_ids": ["receipt-fail"]},
        {"criterion": "security", "status": "stale", "receipt_ids": ["receipt-stale"]},
        {"criterion": "tests", "status": "verified", "receipt_ids": ["receipt-pass"]},
    ]
    assert result["commit_verified"] is False


def test_task_acceptance_criteria_projection_is_bounded():
    task = SimpleNamespace(task_id="task-1")
    criteria = tuple(f"criterion-{index:02d}" for index in range(10))
    verification = SimpleNamespace(completion=lambda task_id, current_revision: SimpleNamespace(
        complete=False, satisfied_criteria=(), unsatisfied_criteria=criteria,
        stale_criteria=(), receipts=(),
    ))

    result = task_verification_candidates(SimpleNamespace(verification_store=verification), task, "r1")

    assert len(result["acceptance_criteria"]) == 8
    assert result["acceptance_criteria_omitted"] == 2
    assert all(item["status"] == "needs_review" for item in result["acceptance_criteria"])


def test_task_verification_projection_reads_persisted_agent_os_receipt(tmp_path):
    import subprocess
    import sys
    from test_agent_tasks import make_trusted_repository

    root, revision = make_trusted_repository(tmp_path)
    state = AgentStateStore(tmp_path / "agent_state.sqlite3")
    tasks = TaskStore(state)
    task = tasks.create(
        GoalContract(
            goal="change a", acceptance_criteria=("tests",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "tests": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(task_id="task-persisted"),
        task_id="task-persisted",
        repo_root=str(root), repository_revision=revision,
    )
    if task.checkpoint.state_data.get("memory_audit_pending"):
        tasks.checkpoint(task.task_id, TaskCheckpoint(
            phase="verification", next_action="Run the persistence test command",
            state_data={"memory_audit": {"used_ids": [],
                "not_used_reason": "The fixture has no applicable memory records."}},
        ), actor="agent", idempotency_key="receipt-fixture-audit")
    artifacts = ArtifactStore(tmp_path / "artifacts")
    verification = VerificationStore(state, task_store=tasks, artifact_store=artifacts)
    broker = CommandBroker({
        "server": {"state_dir": str(tmp_path / "commands")}, "commands": {"enabled": True},
    }, artifacts=artifacts)
    broker.set_task_store(tasks)
    broker.set_verification_store(verification)
    verification.set_command_execution_record_lookup(broker.get_command_execution_record)
    executed = broker.run(
        subprocess.list2cmdline([sys.executable, "-B", "-m", "pytest", "-q",
                                "-p", "no:cacheprovider", "test_smoke.py"]),
        str(root), task_id=task.task_id, criterion="tests", timeout=30, bypass_cache=True,
    )
    assert executed.get("success") is True, executed
    receipt = executed.get("verification_receipt")
    assert isinstance(receipt, dict), executed
    current_revision = receipt["repository_revision"]

    result = task_verification_candidates(
        SimpleNamespace(verification_store=verification),
        SimpleNamespace(task_id="task-persisted"),
        current_revision,
    )

    assert result["acceptance_criteria"] == [{
        "criterion": "tests", "status": "verified", "receipt_ids": result["receipt_ids"],
    }]
    assert result["current_receipt_count"] == 1
    assert result["commit_verified"] is False

    stale = task_verification_candidates(
        SimpleNamespace(verification_store=verification),
        SimpleNamespace(task_id="task-persisted"),
        "revision-next",
    )
    assert stale["acceptance_criteria"][0]["status"] == "stale"
    assert stale["current_receipt_count"] == 0
    assert stale["commit_verified"] is False

    import multiprocessing

    queue = multiprocessing.get_context("spawn").Queue()
    worker = multiprocessing.get_context("spawn").Process(
        target=_project_task_receipt_after_restart,
        args=(str(tmp_path / "agent_state.sqlite3"), str(tmp_path / "artifacts"),
              "task-persisted", current_revision, queue),
    )
    worker.start()
    worker.join(timeout=60)
    if worker.is_alive():
        worker.terminate()
        worker.join()
    assert worker.exitcode == 0
    reopened = queue.get(timeout=5)
    candidate = reopened["clusters"][0]["task_candidates"][0]
    assert candidate["verification"]["acceptance_criteria"][0]["status"] == "verified"
    assert candidate["verification"]["receipt_ids"] == result["receipt_ids"]
    assert candidate["verification"]["commit_verified"] is False
    assert reopened["task_context"]["commit_receipt_reuse_authorized"] is False


def test_index_impact_hints_remain_bounded_and_non_authoritative():
    from types import SimpleNamespace
    from unittest.mock import MagicMock
    from local_ai_hub.change_task_context import attach_index_impact

    index = MagicMock()
    index.impact.return_value = {
        "success": True, "root": "/repo", "indexed_changed_files": 1, "truncated": False,
        "likely_dependents": [{"path": "consumer.py"}, {"path": "source.py"}, {"path": "../outside.py"}],
        "suggested_tests": [{"path": "tests/test_source.py"}, {"path": "/outside.py"}],
    }
    plan = {"success": True, "clusters": [{"group_key": "group-source", "files": ["source.py"]}],
            "dependency_plan": {"coverage": {"complete": False}}}
    attach_index_impact(SimpleNamespace(code_index=index), plan, "/repo")
    hints = plan["indexed_impact"]
    assert hints["dependent_paths"] == ["consumer.py"]
    assert hints["test_paths"] == ["tests/test_source.py"]
    assert hints["freshness"] == "not_checked"
    assert not hints["complete"] and not hints["dependencies_verified"]
    assert not hints["verification_reuse_authorized"]
    index.impact.assert_called_once_with("/repo", ["source.py"], max_symbols=48, max_dependents=24, verify_freshness=True)
    index.impact.return_value["freshness"] = {"status": "stale_candidates", "stale_paths": ["consumer.py", "../outside.py"],
                                              "unknown_paths": ["source.py"], "omitted_path_count": 0}
    attach_index_impact(SimpleNamespace(code_index=index), plan, "/repo")
    assert plan["indexed_impact"]["freshness"] == "stale_candidates"
    assert plan["indexed_impact"]["stale_candidate_paths"] == ["consumer.py"]
    assert plan["indexed_impact"]["unknown_candidate_paths"] == ["source.py"]
    assert plan["dependency_plan"]["unchanged_consumer_candidates"]["candidates"][0]["freshness"] == "stale_candidate"
    index.impact.return_value["root"] = "/other"
    attach_index_impact(SimpleNamespace(code_index=index), plan, "/repo")
    assert plan["indexed_impact"]["status"] == "unavailable"


def test_index_impact_adds_unchanged_consumers_as_uncertain_dependency_evidence():
    from unittest.mock import MagicMock
    from local_ai_hub.change_task_context import attach_index_impact

    index = MagicMock()
    index.impact.return_value = {
        "success": True, "root": "/repo", "indexed_changed_files": 1, "truncated": False,
        "changed_symbols": [{"name": "parse_item", "path": "src/parser.py"}],
        "likely_dependents": [{"path": "src/consumer.py", "symbols": ["parse_item"], "edge_kinds": ["calls"]}],
        "suggested_tests": [],
        "freshness": {"status": "verified_current_candidates", "stale_paths": [], "unknown_paths": []},
    }
    plan = {
        "success": True,
        "clusters": [{"group_key": "group-parser", "files": ["src/parser.py"]}],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["unchanged_consumers", "symbol_and_call_graph"],
        }},
    }

    attach_index_impact(SimpleNamespace(code_index=index), plan, "/repo")

    evidence = plan["dependency_plan"]["unchanged_consumer_candidates"]
    assert evidence["complete"] is False
    assert evidence["candidates"] == [{
        "path": "src/consumer.py", "symbols": ["parse_item"],
        "source_group_keys": ["group-parser"], "freshness": "verified_current_candidate",
        "relation_kinds": ["calls"],
        "certainty": "uncertain_candidate",
    }]
    assert plan["dependency_plan"]["coverage"]["complete"] is False
    assert plan["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == [
        "symbol_and_call_graph", "unchanged_consumers",
    ]
    assert plan["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == []


def test_index_impact_links_changed_consumers_as_uncertain_group_relations():
    from unittest.mock import MagicMock
    from local_ai_hub.change_task_context import attach_index_impact

    index = MagicMock()
    index.impact.return_value = {
        "success": True, "root": "/repo", "indexed_changed_files": 2, "truncated": True,
        "changed_symbols": [{"name": "parse_item", "path": "src/parser.py"}],
        "likely_dependents": [{"path": "src/consumer.py", "symbols": ["parse_item"],
                               "edge_kinds": ["calls", "imports"]}],
        "suggested_tests": [],
        "freshness": {"status": "verified_current_candidates", "stale_paths": ["src/parser.py"], "unknown_paths": []},
    }
    plan = {
        "success": True,
        "clusters": [
            {"group_key": "group-parser", "files": ["src/parser.py"]},
            {"group_key": "group-consumer", "files": ["src/consumer.py"]},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["symbol_and_call_graph"],
        }},
    }

    attach_index_impact(SimpleNamespace(code_index=index), plan, "/repo")

    assert plan["dependency_plan"]["changed_consumer_candidates"] == {
        "status": "advisory_index_candidates",
        "complete": False,
        "index_scan_truncated": True,
        "candidates": [{
            "source_group_key": "group-parser",
            "target_group_key": "group-consumer",
            "target_path": "src/consumer.py",
            "symbols": ["parse_item"],
            "relation_kinds": ["calls", "imports"],
            "certainty": "uncertain_candidate",
            "freshness": "stale_candidate",
            "ordering_applied": False,
        }],
        "omitted": 0,
    }
    assert plan["dependency_plan"]["coverage"]["complete"] is False
    assert plan["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["symbol_and_call_graph"]
    assert "candidate_order" not in plan["dependency_plan"]


def test_package_manifest_and_lockfile_are_exposed_as_non_ordering_candidates():
    from local_ai_hub.change_task_context import attach_index_impact

    plan = {
        "success": True,
        "clusters": [
            {"group_key": "group-manifest", "files": ["packages/app/package.json"]},
            {"group_key": "group-lock", "files": ["packages/app/package-lock.json"]},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["build_and_package"],
        }},
    }

    attach_index_impact(SimpleNamespace(), plan, "/repo")

    assert plan["dependency_plan"]["manifest_lockfile_candidates"] == {
        "status": "observed_changed_paths",
        "complete": False,
        "candidates": [{
            "group_keys": ["group-lock", "group-manifest"],
            "paths": ["packages/app/package-lock.json", "packages/app/package.json"],
            "kind": "manifest_lockfile_pair_candidate",
            "certainty": "uncertain_candidate",
            "ordering_applied": False,
        }],
        "omitted": 0,
    }
    assert plan["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["build_and_package"]
    assert plan["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == []
    assert "candidate_order" not in plan["dependency_plan"]


def test_package_root_conventions_are_exposed_as_non_ordering_candidates():
    from local_ai_hub.change_task_context import attach_index_impact

    plan = {
        "success": True,
        "clusters": [
            {"group_key": "package", "files": ["packages/app/package.json"]},
            {"group_key": "code", "files": ["packages/app/src/main.ts"]},
            {"group_key": "other", "files": ["packages/other/src/main.ts"]},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["project_conventions"],
        }},
    }

    attach_index_impact(SimpleNamespace(), plan, "/repo")

    assert plan["dependency_plan"]["project_convention_candidates"] == {
        "status": "observed_changed_paths",
        "complete": False,
        "candidates": [{
            "source_group_key": "package",
            "target_group_key": "code",
            "project_root": "packages/app",
            "marker_path": "packages/app/package.json",
            "related_path": "packages/app/src/main.ts",
            "kind": "package_root_convention_candidate",
            "certainty": "uncertain_candidate",
            "ordering_applied": False,
        }],
        "omitted": 0,
        "scan_truncated": False,
    }
    assert plan["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["project_conventions"]
    assert plan["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == []


def test_build_root_conventions_are_exposed_as_non_ordering_candidates():
    from local_ai_hub.change_task_context import attach_index_impact

    plan = {
        "success": True,
        "clusters": [
            {"group_key": "build", "files": ["services/api/CMakeLists.txt"]},
            {"group_key": "code", "files": ["services/api/src/main.cpp"]},
            {"group_key": "other", "files": ["services/web/src/main.cpp"]},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["build_and_package"],
        }},
    }

    attach_index_impact(SimpleNamespace(), plan, "/repo")

    assert plan["dependency_plan"]["project_convention_candidates"] == {
        "status": "observed_changed_paths",
        "complete": False,
        "candidates": [{
            "source_group_key": "build",
            "target_group_key": "code",
            "project_root": "services/api",
            "marker_path": "services/api/CMakeLists.txt",
            "related_path": "services/api/src/main.cpp",
            "kind": "build_root_convention_candidate",
            "certainty": "uncertain_candidate",
            "ordering_applied": False,
        }],
        "omitted": 0,
        "scan_truncated": False,
    }
    assert plan["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["project_conventions"]
    assert plan["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == ["build_and_package"]


def test_versioned_migrations_are_reported_as_uncertain_sequence_candidates():
    from local_ai_hub.change_task_context import attach_index_impact

    plan = {
        "success": True,
        "clusters": [
            {"group_key": "migration-1", "files": ["db/migrations/001_create.py"]},
            {"group_key": "migration-2", "files": ["db/migrations/002_index.py"]},
            {"group_key": "unrelated", "files": ["db/other/003_helper.py"]},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["database_migrations"],
        }},
    }

    attach_index_impact(SimpleNamespace(), plan, "/repo")

    assert plan["dependency_plan"]["database_migration_candidates"] == {
        "status": "observed_changed_paths",
        "complete": False,
        "candidates": [{
            "source_group_key": "migration-1",
            "target_group_key": "migration-2",
            "source_path": "db/migrations/001_create.py",
            "target_path": "db/migrations/002_index.py",
            "kind": "migration_sequence_candidate",
            "certainty": "uncertain_candidate",
            "ordering_applied": False,
        }],
        "omitted": 0,
    }
    assert plan["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["database_migrations"]
    assert plan["dependency_plan"]["coverage"]["complete"] is False
    assert "candidate_order" not in plan["dependency_plan"]


def test_duplicate_migration_versions_remain_unmodeled():
    from local_ai_hub.change_task_context import attach_index_impact

    plan = {
        "success": True,
        "clusters": [
            {"group_key": "migration-a", "files": ["db/migrations/001_create.py"]},
            {"group_key": "migration-b", "files": ["db/migrations/001_seed.py"]},
            {"group_key": "migration-c", "files": ["db/migrations/002_index.py"]},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["database_migrations"],
        }},
    }

    attach_index_impact(SimpleNamespace(), plan, "/repo")

    assert plan["dependency_plan"]["database_migration_candidates"]["candidates"] == []
    assert plan["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == ["database_migrations"]
    assert plan["dependency_plan"]["coverage"].get("candidate_only_edge_classes", []) == []


def test_changed_markdown_link_to_changed_source_is_non_ordering_candidate():
    from local_ai_hub.change_task_context import attach_index_impact

    plan = {
        "success": True,
        "clusters": [
            {"group_key": "group-docs", "files": ["docs/api.md"], "changes": [{
                "path": "docs/api.md", "atoms": [{
                    "documentation_references": {
                        "added": ["src/api.py"], "removed": [],
                        "added_omitted": 0, "removed_omitted": 0,
                    },
                }],
            }]},
            {"group_key": "group-api", "files": ["src/api.py"], "changes": []},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["implementation_documentation"],
        }},
    }

    attach_index_impact(SimpleNamespace(), plan, "/repo")

    assert plan["dependency_plan"]["documentation_candidates"] == {
        "status": "observed_patch_references",
        "complete": False,
        "candidates": [{
            "source_group_key": "group-docs",
            "target_group_key": "group-api",
            "source_path": "docs/api.md",
            "target_path": "src/api.py",
            "reference_state": "added",
            "kind": "documentation_link_candidate",
            "certainty": "uncertain_candidate",
            "ordering_applied": False,
        }],
        "omitted": 0,
        "reference_paths_omitted": 0,
    }
    assert plan["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["implementation_documentation"]
    assert plan["dependency_plan"]["coverage"]["complete"] is False
    assert "candidate_order" not in plan["dependency_plan"]


def test_unique_config_definition_and_code_reference_create_soft_dependency():
    from local_ai_hub.change_task_context import attach_index_impact

    plan = {
        "success": True,
        "clusters": [
            {"group_key": "group-config", "files": ["config/settings.json"], "changes": [{
                "path": "config/settings.json", "atoms": [{"semantic": {"symbols": [
                    {"fact_kind": "config_key_definition", "symbol": "SERVICE_URL"},
                ]}}],
            }]},
            {"group_key": "group-app", "files": ["src/app.ts"], "changes": [{
                "path": "src/app.ts", "atoms": [{"semantic": {"symbols": [
                    {"fact_kind": "config_key_reference", "symbol": "SERVICE_URL"},
                ]}}],
            }]},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["configuration"],
        }, "soft_dependencies": [], "soft_dependencies_omitted": 0},
    }

    attach_index_impact(SimpleNamespace(), plan, "/repo")

    assert plan["dependency_plan"]["configuration_candidates"] == {
        "status": "observed_source_facts",
        "complete": False,
        "candidates": [],
        "omitted": 0,
        "scan_truncated": False,
        "soft_dependency_count": 1,
        "soft_dependencies_omitted": 0,
    }
    assert plan["dependency_plan"]["soft_dependencies"] == [{
        "source_group_key": "group-config", "target_group_key": "group-app",
        "kind": "configuration_key_reference",
        "evidence": [{"source": "config/settings.json", "target": "src/app.ts", "kind": "configuration_key_reference"}],
        "evidence_omitted": 0,
    }]
    coverage = plan["dependency_plan"]["coverage"]
    assert coverage["observed_edge_classes"] == ["configuration_key_reference"]
    assert coverage["unmodeled_edge_classes"] == []
    assert coverage["complete"] is False
    assert "candidate_order" not in plan["dependency_plan"]


def test_ambiguous_configuration_definitions_remain_bounded_candidates():
    from local_ai_hub.change_task_context import _configuration_relations

    clusters = [{"group_key": f"config-{index:02}", "files": [f"config/{index}.json"], "changes": [{
        "path": f"config/{index}.json", "atoms": [{"semantic": {"symbols": [
            {"fact_kind": "config_key_definition", "symbol": "SHARED_SETTING"},
        ]}}],
    }]} for index in range(20)]
    clusters.append({"group_key": "group-app", "files": ["src/app.ts"], "changes": [{
        "path": "src/app.ts", "atoms": [{"semantic": {"symbols": [
            {"fact_kind": "config_key_reference", "symbol": "SHARED_SETTING"},
        ]}}],
    }]})

    relations = _configuration_relations({"clusters": clusters})

    assert len(relations["candidates"]) == 16
    assert relations["candidates_omitted"] == 4
    assert relations["soft_dependencies"] == []
    assert relations["scan_truncated"] is False


def test_configuration_fact_scan_reports_truncation():
    from local_ai_hub.change_task_context import _configuration_relations

    facts = [{"fact_kind": "other", "symbol": f"symbol_{index}"} for index in range(2049)]

    relations = _configuration_relations({
        "clusters": [{"group_key": "group-one", "files": ["src/app.ts"], "changes": [{
            "path": "src/app.ts", "atoms": [{"semantic": {"symbols": facts}}],
        }]}],
    })

    assert relations["candidates"] == []
    assert relations["soft_dependencies"] == []
    assert relations["scan_truncated"] is True


def test_changed_test_naming_convention_links_groups_without_index():
    from local_ai_hub.change_task_context import attach_index_impact

    plan = {
        "success": True,
        "clusters": [
            {"group_key": "group-source", "files": ["src/parse_item.py"], "changes": []},
            {"group_key": "group-test", "files": ["tests/test_parse_item.py"], "changes": []},
        ],
        "dependency_plan": {"coverage": {
            "complete": False, "unmodeled_edge_classes": ["test_mappings"],
        }},
    }

    attach_index_impact(SimpleNamespace(), plan, "/repo")

    assert plan["dependency_plan"]["changed_test_candidates"] == {
        "status": "observed_changed_paths",
        "complete": False,
        "candidates": [{
            "source_group_key": "group-source", "target_group_key": "group-test",
            "source_path": "src/parse_item.py", "target_path": "tests/test_parse_item.py",
            "kind": "changed_test_name_candidate", "certainty": "uncertain_candidate",
            "ordering_applied": False,
        }],
        "omitted": 0,
        "scope": "changed_path_test_name_conventions",
        "scan_truncated": False,
    }
    coverage = plan["dependency_plan"]["coverage"]
    assert coverage["candidate_only_edge_classes"] == ["test_mappings"]
    assert coverage["complete"] is False


def test_changed_test_candidates_are_bounded_with_exact_omissions():
    from local_ai_hub.change_task_context import _changed_test_candidates

    clusters = [{"group_key": "group-test", "files": ["tests/test_shared.py"]}]
    clusters.extend({"group_key": f"group-{index:02}", "files": [f"src/pkg_{index}/shared.py"]}
                    for index in range(20))

    candidates, omitted, scan_truncated = _changed_test_candidates({"clusters": clusters})

    assert len(candidates) == 16
    assert omitted == 4
    assert scan_truncated is False


def test_index_test_candidates_link_to_matching_changed_group_as_uncertain(tmp_path):
    from unittest.mock import MagicMock
    from local_ai_hub.change_task_context import attach_index_impact

    index = MagicMock()
    index.impact.return_value = {
        "success": True, "root": "/repo", "indexed_changed_files": 1, "truncated": False,
        "changed_symbols": [{"name": "parse_item", "path": "src/parser.py"}],
        "likely_dependents": [],
        "suggested_tests": [{"path": "tests/test_parse_item.py", "score": 1}],
        "freshness": {"status": "verified_current_candidates", "stale_paths": [], "unknown_paths": []},
    }
    plan = {
        "success": True,
        "clusters": [{"group_key": "group-parser", "files": ["src/parser.py"]}],
        "dependency_plan": {"coverage": {"complete": False, "unmodeled_edge_classes": ["test_mappings"]}},
    }

    attach_index_impact(SimpleNamespace(code_index=index), plan, "/repo")

    assert plan["dependency_plan"]["test_mapping_candidates"] == {
        "status": "advisory_index_candidates",
        "complete": False,
        "candidates": [{
            "source_group_key": "group-parser",
            "target_path": "tests/test_parse_item.py",
            "kind": "test_mapping_candidate",
            "certainty": "uncertain_candidate",
            "freshness": "verified_current_candidate",
            "ordering_applied": False,
            "evidence": {"matched_changed_paths": ["src/parser.py"], "matched_symbols": ["parse_item"]},
        }],
        "omitted": 0,
    }
    assert plan["dependency_plan"]["coverage"]["candidate_only_edge_classes"] == ["test_mappings"]
    assert plan["dependency_plan"]["coverage"]["unmodeled_edge_classes"] == []


def test_index_test_candidates_include_explicit_imported_calls(tmp_path):
    from unittest.mock import MagicMock
    from local_ai_hub.change_task_context import attach_index_impact
    from local_ai_hub.source_test_references import find_test_source_references

    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "tests/test_behavior.py").write_text(
        "from pkg.rules import validate as check\n"
        "def test_valid():\n    assert check(1)\n"
        "def test_shadow(check):\n    check(2)\n", encoding="utf-8",
    )
    symbols = [{"name": "validate", "path": "src/pkg/rules.py"}]
    refs = find_test_source_references(str(root), "tests/test_behavior.py", symbols)
    assert len(refs) == 1
    assert refs[0]["test_symbol"] == "test_valid"
    assert refs[0]["runtime_verified"] is False
    assert find_test_source_references(str(root), "../outside.py", symbols) == []
    index = MagicMock()
    index.impact.return_value = {
        "success": True, "root": str(root), "indexed_changed_files": 1, "truncated": False,
        "changed_symbols": symbols, "likely_dependents": [],
        "suggested_tests": [{"path": "tests/test_behavior.py"}],
        "freshness": {"status": "verified_current_candidates", "stale_paths": [], "unknown_paths": []},
    }
    plan = {"success": True, "clusters": [{"group_key": "group-rules", "files": ["src/pkg/rules.py"]}],
            "dependency_plan": {"coverage": {"complete": False, "unmodeled_edge_classes": []}}}
    attach_index_impact(SimpleNamespace(code_index=index), plan, str(root))
    candidate = plan["dependency_plan"]["test_mapping_candidates"]["candidates"][0]
    assert candidate["evidence"]["static_calls"] == refs
    assert candidate["certainty"] == "uncertain_candidate"


def test_static_test_references_support_class_methods_and_aliases(tmp_path):
    from local_ai_hub.source_test_references import find_test_source_references

    (tmp_path / "test_rules.py").write_text(
        "import pkg.rules as rules\nfrom pkg.rules import Policy as P\n"
        "class TestPolicy:\n"
        "    def test_allowed(self):\n        assert P.allowed()\n"
        "    def test_other(self):\n        assert rules.Policy.allowed()\n", encoding="utf-8",
    )
    refs = find_test_source_references(str(tmp_path), "test_rules.py", [
        {"path": "src/pkg/rules.py", "name": "Policy.allowed"},
    ])
    assert [ref["test_symbol"] for ref in refs] == ["TestPolicy.test_allowed", "TestPolicy.test_other"]
    assert all(ref["source_symbol"] == "Policy.allowed" and not ref["runtime_verified"] for ref in refs)


def test_static_test_references_resolve_explicit_relative_packages(tmp_path):
    from local_ai_hub.source_test_references import find_test_source_references

    package = tmp_path / "src" / "shop"
    tests = package / "tests"
    tests.mkdir(parents=True)
    (package / "__init__.py").write_bytes(b"")
    (tests / "__init__.py").write_bytes(b"")
    (tests / "test_rules.py").write_text(
        "from ..rules import validate as check\n"
        "from .. import rules\n"
        "def test_rule():\n    assert check()\n    assert rules.validate()\n"
        "def test_shadow(check):\n    check()\n", encoding="utf-8")
    symbols = [{"path": "src/shop/rules.py", "name": "validate"}]
    refs = find_test_source_references(str(tmp_path), "src/shop/tests/test_rules.py", symbols)
    assert len(refs) == 2
    assert all(ref["source_symbol"] == "validate" and ref["test_symbol"] == "test_rule" for ref in refs)
    (tests / "__init__.py").unlink()
    assert find_test_source_references(str(tmp_path), "src/shop/tests/test_rules.py", symbols) == []


def test_index_test_mapping_candidates_are_bounded_and_report_omissions():
    from unittest.mock import MagicMock
    from local_ai_hub.change_task_context import attach_index_impact

    changed_paths = [f"src/module_{index}.py" for index in range(8)]
    index = MagicMock()
    index.impact.return_value = {
        "success": True, "root": "/repo", "indexed_changed_files": len(changed_paths), "truncated": False,
        "changed_symbols": [{"name": "shared_symbol", "path": path} for path in changed_paths],
        "likely_dependents": [],
        "suggested_tests": [{"path": f"tests/test_shared_symbol_{index}.py", "score": 1} for index in range(3)],
        "freshness": {"status": "verified_current_candidates", "stale_paths": [], "unknown_paths": []},
    }
    plan = {
        "success": True,
        "clusters": [{"group_key": f"group-{index}", "files": [path]} for index, path in enumerate(changed_paths)],
        "dependency_plan": {"coverage": {"complete": False}},
    }

    attach_index_impact(SimpleNamespace(code_index=index), plan, "/repo")

    candidates = plan["dependency_plan"]["test_mapping_candidates"]
    assert len(candidates["candidates"]) == 16
    assert candidates["omitted"] == 8


def test_index_impact_freshness_checks_content_and_generation_without_claiming_closure():
    from unittest.mock import MagicMock

    from local_ai_hub.code_index_impact import CodeIndexImpactMixin

    index = MagicMock()
    index._candidate_freshness.return_value = {"status": "verified_current_candidates"}
    index._cache_generation.return_value = 9
    result = {"root": "/repo", "likely_dependents": [{"path": "consumer.py"}],
              "suggested_tests": [{"path": "tests/test_source.py"}]}
    observed = CodeIndexImpactMixin._verify_impact_candidates(index, result, ["source.py"], 9)
    assert observed["freshness"]["status"] == "verified_current_candidates"
    assert observed["freshness"]["complete"] is False
    index._candidate_freshness.assert_called_once_with("/repo", ["source.py", "consumer.py", "tests/test_source.py"], content_hash=True)
    index._candidate_freshness.return_value = {"status": "verified_current_candidates"}
    index._cache_generation.return_value = 10
    assert CodeIndexImpactMixin._verify_impact_candidates(index, result, ["source.py"], 9)["freshness"]["status"] == "index_changed_during_verification"
    index._candidate_freshness.return_value = {"status": "verified_current_candidates"}
    index._cache_generation.return_value = 9
    changed = [f"src/{i}.py" for i in range(64)]
    freshness = CodeIndexImpactMixin._verify_impact_candidates(index, result, changed, 9)["freshness"]
    assert freshness["status"] == "verification_incomplete"
    assert freshness["omitted_path_count"] == 16


def test_index_impact_freshness_counts_candidates_beyond_initial_eight():
    from unittest.mock import MagicMock

    from local_ai_hub.code_index_impact import CodeIndexImpactMixin

    index = MagicMock()
    index._candidate_freshness.return_value = {"status": "verified_current_candidates"}
    index._cache_generation.return_value = 9
    candidates = [{"path": f"consumer_{number}.py"} for number in range(70)]
    result = {"root": "/repo", "likely_dependents": candidates, "suggested_tests": []}

    observed = CodeIndexImpactMixin._verify_impact_candidates(index, result, ["source.py"], 9)

    assert observed["freshness"]["requested_path_count"] == 71
    assert observed["freshness"]["omitted_path_count"] == 7
    assert observed["freshness"]["status"] == "verification_incomplete"
