"""Acceptance tests for consolidation: single source of truth for planning and Kanban.

Confirms that:
1. No two independent writable planners exist.
2. A single task change propagates across:
   - Plan file (.local-ai-hub/plans/<plan-id>.plan.json)
   - Board view / Kanban (plan_board_view)
   - Session briefing (session_briefing)
   - Context compilation (ContextCompiler / context_compile)
3. Legacy SQLite board state is read only by the update-time archive migration.
4. Agent OS task checkpoints immediately synchronize to the bound plan task.
"""

from pathlib import Path
import json
import sqlite3
import time
from contextlib import closing
import pytest

from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace
from local_ai_hub.repo_plan.storage import RepoPlanStorage
from local_ai_hub.repo_plan.agent_bridge import (
    TaskBindingManager,
    reconcile_contract_revision,
)
from tools.legacy_board_archive import migrate_legacy_board_database
from local_ai_hub.agent_context import ContextCompiler, ContextRequest
from local_ai_hub.services import LocalAIServices, AgentStateStore
from local_ai_hub.agent_tasks import (
    TaskStore,
    GoalContract,
    ScopeContext,
    TaskCheckpoint,
)


@pytest.fixture
def repo_env(tmp_path: Path):
    """Setup a temporary repo root with state and db."""
    root = tmp_path / "test_repo"
    root.mkdir()
    project_dir = root / ".local-ai-hub"
    project_dir.mkdir()
    (project_dir / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    db_path = state_dir / "agent_board.db"
    task_db_path = state_dir / "agent_tasks.db"
    return root, state_dir, db_path, task_db_path


from unittest.mock import MagicMock


def make_services(state_dir: Path):
    config = {
        "server": {"state_dir": str(state_dir)},
        "cache": {},
        "models": {"fast_code": "test-fast", "heavy_code": "test-heavy"},
    }
    return LocalAIServices(
        config=config,
        runtime=MagicMock(),
        scheduler=MagicMock(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=MagicMock(),
    )


def test_single_source_of_truth_propagation(repo_env):
    """Verify that updating a task updates plan file, board, briefing, and context without divergence."""
    root, state_dir, db_path, task_db_path = repo_env
    services = make_services(state_dir)
    ws = RepoPlanWorkspace(str(root))
    ws.init_workspace()

    # Create plan with one task
    create_res = ws.create_plan(
        plan_id="plan_alpha",
        title="Project Alpha",
        description="Deliver Alpha Feature",
        tasks={
            "task_1": {
                "title": "Implement core parser",
                "acceptance_criteria": ["All tests pass"],
                "verified_execution": {"version": 1, "profile": "custom", "required_dimensions": [], "units": {
                    "All tests pass": {"dimension": "general", "depends_on": [], "priority": 0, "evidence_type": "test"},
                }},
                "work_status": "planned",
                "work_phase": "discovery",
            }
        },
    )
    assert create_res["success"] is True

    # 1. Check initial board view & summary
    board = services.plan_board_view(root=str(root))
    assert len(board["columns"]["planned"]) == 1
    assert len(board["columns"]["in_progress"]) == 0
    assert board["columns"]["planned"][0]["title"] == "Implement core parser"

    # 2. Check session briefing initial state
    briefing = services.session_briefing(include=["board", "plans"], root=str(root))
    assert briefing["success"] is True
    assert len(briefing["plans"]) == 1
    assert briefing["board_summary"]["planned"] == 1
    assert briefing["board_summary"]["in_progress"] == 0

    # 3. Setup Agent OS task binding
    state_store = AgentStateStore(task_db_path)
    task_store = TaskStore(state_store)
    services.set_task_store(task_store)

    actual_tid = "agent_task_100"
    contract = GoalContract(
        goal="Implement core parser",
        acceptance_criteria=["All tests pass"],
        slo_profile={"verified_execution": {"version": 1, "units": {
            "All tests pass": {"evidence_type": "test"},
        }}},
    )
    context = ScopeContext(
        repository_id=str(root),
        task_id=actual_tid,
    )
    created_task = task_store.create(contract=contract, context=context, actor="agent", repo_root=str(root), task_id="agent_task_100")
    assert create_res["plan"]["tasks"]["task_1"]["verified_execution"] == task_store.get(
        created_task.task_id
    ).contract.slo_profile["verified_execution"]

    actual_tid = created_task.task_id
    binding_mgr = TaskBindingManager(str(root))
    binding = binding_mgr.bind_task(
        task_id=actual_tid,
        plan_id="plan_alpha",
        plan_task_id="task_1",
        plan_rel_path=".local-ai-hub/plans/plan_alpha.plan.json",
    )
    assert ws.get_plan("plan_alpha")["plan"]["tasks"]["task_1"]["verified_execution"] == task_store.get(
        actual_tid
    ).contract.slo_profile["verified_execution"]
    assert binding.task_id == actual_tid

    # 4. Checkpoint the Agent OS task -> progress to in_progress
    cp = TaskCheckpoint(
        phase="implementing",
        next_action="write test cases",
        affected_paths=["src/parser.py"],
        evidence_ids=[],
        blockers=[],
        state_data={"memory_audit": {"not_used_reason": "none", "used_ids": []}},
    )
    updated_task = task_store.checkpoint(actual_tid, cp, actor="agent")
    assert updated_task.checkpoint.phase == "implementing"

    # 5. Verify the plan file was automatically synchronized
    plan_data = ws.get_plan("plan_alpha")["plan"]
    task_in_plan = plan_data["tasks"]["task_1"]
    assert task_in_plan["work_status"] == "in_progress"
    assert task_in_plan["next_action"] == "write test cases"
    assert task_in_plan["work_phase"] == "implementation"

    # 6. Verify board summary and list reflect the exact same in_progress status
    board_after = services.plan_board_view(root=str(root))
    assert len(board_after["columns"]["planned"]) == 0
    assert len(board_after["columns"]["in_progress"]) == 1
    assert board_after["columns"]["in_progress"][0]["next_action"] == "write test cases"

    # 7. Verify session briefing reflects the exact same synchronized state
    briefing_after = services.session_briefing(include=["board", "plans"], root=str(root))
    assert briefing_after["board_summary"]["in_progress"] == 1
    assert briefing_after["board_summary"]["planned"] == 0
    assert len(briefing_after["plan_board"]["in_progress"]) == 1
    assert briefing_after["plan_board"]["in_progress"][0]["task_id"] == "task_1"

    # 8. Verify context compiler incorporates the authoritative plan task
    compiler = ContextCompiler(state_store, task_store=task_store)
    ctx_req = ContextRequest(
        task_id=actual_tid,
        root=str(root), token_budget=4000,
    )
    compiled = compiler.compile(ctx_req)
    assert compiled is not None
    # The compiled elements should contain the checkpoint and repo plan task
    element_kinds = [e.source_kind for e in compiled.elements]
    assert "task_checkpoint" in element_kinds
    assert "repo_plan_task" in element_kinds
    # Check that text mentions next action
    plan_elem = next(e for e in compiled.elements if e.source_kind == "repo_plan_task")
    assert "write test cases" in plan_elem.content
    assert "in_progress" in plan_elem.content


def test_contract_reconciliation_single_source_of_truth(repo_env):
    """Verify that clarifying requirements updates spec, plan, and contract revision atomically."""
    root, state_dir, db_path, task_db_path = repo_env
    ws = RepoPlanWorkspace(str(root))
    ws.init_workspace()

    ws.create_plan(
        plan_id="plan_beta",
        title="Project Beta",
        description="Feature Beta",
        tasks={
            "task_b1": {
                "title": "Build storage layer",
                "acceptance_criteria": ["Supports save and read"],
                "verified_execution": {"version": 1, "profile": "custom", "required_dimensions": [], "units": {
                    "Supports save and read": {"dimension": "general", "depends_on": [], "priority": 0, "evidence_type": "test"},
                }},
                "work_status": "in_progress",
            }
        },
    )

    binding_mgr = TaskBindingManager(str(root))
    state_store = AgentStateStore(state_dir / "agent_tasks.db")
    task_store = TaskStore(state_store)
    task = task_store.create(
        GoalContract(
            goal="Build storage",
            acceptance_criteria=("Supports save and read",),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "Supports save and read": {"evidence_type": "test"},
            }}},
        ),
        ScopeContext(repository_id=str(root)),
        actor="agent",
        repo_root=str(root), task_id="agent_task_200",
    )
    binding = binding_mgr.bind_task(
        task_id=task.task_id,
        plan_id="plan_beta",
        plan_task_id="task_b1",
        plan_rel_path=".local-ai-hub/plans/plan_beta.plan.json",
        contract_revision=1,
    )

    storage = RepoPlanStorage(str(root))

    # Perform in-flight clarification
    save_res, new_rev = reconcile_contract_revision(
        storage=storage,
        binding=binding,
        new_acceptance_criteria=["Supports save and read", "Supports crash recovery"],
        reason="Operator clarified need for crash recovery durability",
        task_store=task_store,
        owner="agent",
        spec_rel_path=".local-ai-hub/specs/storage_spec.md",
        spec_content="# Storage Spec\n\nMust support atomic write and crash recovery.",
        execution_patch={
            "add_criteria": ["Supports crash recovery"],
            "units": {"Supports crash recovery": {"evidence_type": "test"}},
        },
    )

    assert save_res["success"] is True
    assert new_rev == 2
    assert binding.contract_revision == 2

    # Verify plan file has updated criteria and clarification history
    plan_obj = ws.get_plan("plan_beta")["plan"]
    task_obj = plan_obj["tasks"]["task_b1"]
    assert len(task_obj["acceptance_criteria"]) == 2
    assert "Supports crash recovery" in task_obj["acceptance_criteria"]
    assert len(task_obj["clarifications"]) == 1
    assert task_obj["clarifications"][0]["summary"] == "Operator clarified need for crash recovery durability"

    # Verify spec file was created/updated
    spec_path = root / ".local-ai-hub" / "specs" / "storage_spec.md"
    assert spec_path.exists()
    assert "crash recovery" in spec_path.read_text(encoding="utf-8")


def test_update_migrates_legacy_board_to_archive_without_runtime_import(repo_env):
    """Update preserves old rows for recovery without exposing an importer."""
    root, state_dir, db_path, task_db_path = repo_env
    db_path = state_dir / "agent_board.sqlite"
    now = time.time()
    with closing(sqlite3.connect(db_path)) as con, con:
        con.executescript("""
            CREATE TABLE agent_board_items (
                item_id TEXT PRIMARY KEY, title TEXT NOT NULL, status TEXT NOT NULL,
                priority TEXT NOT NULL DEFAULT 'medium', labels_json TEXT NOT NULL DEFAULT '[]',
                assignee TEXT NOT NULL DEFAULT '', milestone TEXT NOT NULL DEFAULT '',
                linked_task_id TEXT NOT NULL DEFAULT '', details_json TEXT NOT NULL DEFAULT '{}',
                created_at REAL NOT NULL, updated_at REAL NOT NULL
            );
            CREATE TABLE agent_milestones (
                name TEXT PRIMARY KEY, target_date TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL
            );
        """)
        con.executemany(
            """INSERT INTO agent_board_items
               (item_id, title, status, priority, labels_json, assignee, milestone,
                linked_task_id, details_json, created_at, updated_at)
               VALUES (?, ?, ?, 'medium', '[]', '', '', '', '{}', ?, ?)""",
            [
                ("legacy-1", "Legacy task 1", "planned", now, now),
                ("legacy-2", "Legacy task 2", "in_progress", now, now),
            ],
        )

    # The update migration preserves every row in an archive and removes SQLite.
    migrate_legacy_board_database(state_dir)
    services = make_services(state_dir)
    assert not hasattr(services, "plan_adopt_legacy_board")
    assert not hasattr(RepoPlanWorkspace(str(root)), "adopt_legacy_board_items")
    from tools.legacy_board_archive import ARCHIVE_NAME, read_legacy_board_archive
    from local_ai_hub.client import HubClient
    assert not db_path.exists()
    assert not hasattr(HubClient, "adopt_legacy_board")
    assert [item["item_id"] for item in read_legacy_board_archive(state_dir)] == ["legacy-1", "legacy-2"]
    assert (state_dir / ARCHIVE_NAME).is_file()
    assert not (root / ".local-ai-hub" / "plans" / "plan_migrated.plan.json").exists()
    from local_ai_hub.http_route_registry import select_http_routes
    assert select_http_routes("POST", "/api/coord/plan_adopt_legacy_board") == ()


def test_all_public_plan_http_paths_are_registered():
    from local_ai_hub.http_route_registry import select_http_routes

    actions = (
        "plan_init", "plan_list", "plan_get", "plan_create", "plan_update",
        "plan_task_edit", "plan_task_delete", "plan_validate", "plan_archive",
        "plan_board_view", "plan_bind_task",
        "plan_reconcile_steering",
    )
    for action in actions:
        assert select_http_routes("POST", f"/api/coord/{action}")
    assert select_http_routes("POST", "/api/coord/plan_adopt_legacy_board") == ()


def test_legacy_board_archive_reader_is_reachable_only_from_state_migrations():
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    allowed = root / "tools" / "state_migrations.py"
    archive = root / "tools" / "legacy_board_archive.py"
    violations = []
    for base in (root / "src", root / "tools"):
        for path in base.rglob("*.py"):
            if path in {allowed, archive}:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            importlib_names = set()
            import_module_names = set()
            for node in tree.body:
                if isinstance(node, ast.Import):
                    importlib_names.update(
                        item.asname or item.name.split(".")[0]
                        for item in node.names if item.name == "importlib"
                    )
                elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
                    import_module_names.update(
                        item.asname or item.name for item in node.names if item.name == "import_module"
                    )
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "tools.legacy_board_archive":
                    violations.append(f"{path.relative_to(root)}:{node.lineno}")
                elif isinstance(node, ast.Import):
                    violations.extend(
                        f"{path.relative_to(root)}:{node.lineno}"
                        for item in node.names if item.name == "tools.legacy_board_archive"
                    )
                elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                      and node.func.id == "__import__" and node.args
                      and isinstance(node.args[0], ast.Constant)
                      and node.args[0].value == "tools.legacy_board_archive"):
                    violations.append(f"{path.relative_to(root)}:{node.lineno}")
                elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                      and isinstance(node.func.value, ast.Name)
                      and node.func.value.id in importlib_names and node.func.attr == "import_module"
                      and node.args and isinstance(node.args[0], ast.Constant)
                      and node.args[0].value == "tools.legacy_board_archive"):
                    violations.append(f"{path.relative_to(root)}:{node.lineno}")
                elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                      and node.func.id in import_module_names and node.args
                      and isinstance(node.args[0], ast.Constant)
                      and node.args[0].value == "tools.legacy_board_archive"):
                    violations.append(f"{path.relative_to(root)}:{node.lineno}")
    assert not violations, f"legacy board reader imported outside one-time migration: {violations}"
