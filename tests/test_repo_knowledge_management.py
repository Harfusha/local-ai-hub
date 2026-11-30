from __future__ import annotations

import json
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
import subprocess
import sys
>>>>>>> origin/feat/native-desktop-hub
from pathlib import Path
<<<<<<< HEAD
<<<<<<< HEAD
=======
from pathlib import Path
import subprocess
import sys
>>>>>>> codex/pr9-v4-snapshot
=======
from pathlib import Path
import subprocess
import sys
>>>>>>> codex/pr9-v4-clean-publish
=======
import subprocess
import sys
>>>>>>> codex/pr9-v4-completion
=======
import subprocess
import sys
>>>>>>> codex/pr9-v4-final-publish-20261130

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_management import manage_repository_knowledge
from local_ai_hub.agent_tasks import GoalContract


def _canonical_task_contract(goal: str, criterion: str, evidence_type: str = "source_review") -> dict:
    return GoalContract(
        goal=goal,
        acceptance_criteria=(criterion,),
        slo_profile={"verified_execution": {
            "version": 1,
            "units": {criterion: {"evidence_type": evidence_type}},
        }},
    ).to_dict()


<<<<<<< HEAD
def test_old_checkout_can_be_explicitly_bootstrapped_once(tmp_path):
    import shutil
    import subprocess

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    request = {
        "action": "bootstrap", "root": str(root), "project_id": project_id,
        "mode": "shared", "operation_id": "bootstrap-old-checkout", "apply": True,
    }

    result = manage_repository_knowledge({}, request, authorize_operator_write=lambda: True)

    assert result["success"] is True, result
    assert json.loads((local / "project.json").read_text(encoding="utf-8")) == {
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/project.json"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "project identity"],
                   check=True, timeout=15)
    from local_ai_hub.project_identity import project_scope_id

    clone = tmp_path / "relocated-clone"
    linked = tmp_path / "linked-worktree"
    subprocess.run(["git", "clone", "--quiet", str(root), str(clone)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "worktree", "add", "--quiet", "-b", "linked-agent",
                    str(linked)], check=True, timeout=15)
    assert project_scope_id(clone) == project_id
    assert project_scope_id(linked) == project_id
    retry = manage_repository_knowledge({}, request, authorize_operator_write=lambda: True)
    assert retry["success"] is True
    assert json.loads((local / "project.json").read_text(encoding="utf-8"))["project_id"] == project_id
    conflict = manage_repository_knowledge(
        {}, {**request, "project_id": "874b3b8d-2d4c-40d5-8d28-c6cf23a0f469",
             "operation_id": "bootstrap-competing-agent"},
        authorize_operator_write=lambda: True,
    )
    assert conflict["status_code"] == 409


def test_concurrent_bootstrap_agents_cannot_publish_different_project_ids(tmp_path):
    import shutil
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    barrier = Barrier(2)

    def bootstrap(project_id: str, operation_id: str) -> dict:
        barrier.wait(timeout=10)
        return manage_repository_knowledge(
            {}, {"action": "bootstrap", "root": str(root), "project_id": project_id,
                 "mode": "shared", "operation_id": operation_id, "apply": True},
            authorize_operator_write=lambda: True,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda args: bootstrap(*args), [
            ("41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "bootstrap-agent-a"),
            ("874b3b8d-2d4c-40d5-8d28-c6cf23a0f469", "bootstrap-agent-b"),
        ]))

    assert sum(result.get("success") is True for result in results) == 1
    assert sorted(result.get("status_code") for result in results if result.get("success") is False) == [409]
    manifest = json.loads((local / "project.json").read_text(encoding="utf-8"))
    assert manifest["project_id"] in {
        "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "874b3b8d-2d4c-40d5-8d28-c6cf23a0f469",
    }


def test_cli_initializes_an_existing_git_checkout(tmp_path):
    import shutil
    import subprocess
    import sys

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-cli-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    project_id = "8fc42db9-b988-4c52-8b27-0d285b3a2928"
    cli = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"

    result = subprocess.run(
        [sys.executable, str(cli), "knowledge", "init", "--root", str(root),
         "--project-id", project_id, "--operation-id", "cli-bootstrap", "--apply"],
        capture_output=True, text=True, timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads((local / "project.json").read_text(encoding="utf-8"))["project_id"] == project_id


def test_legacy_record_publish_is_not_a_runtime_knowledge_action(tmp_path):
    response = manage_repository_knowledge(
        {"server": {"state_dir": str(tmp_path / "state")}},
        {
            "action": "publish_legacy_record",
            "root": str(tmp_path),
            "kind": "task",
            "record_id": "old-task",
            "expected_snapshot": "0" * 64,
            "operation_id": "migration-op",
            "apply": True,
        },
        authorize_operator_write=lambda: True,
    )
    assert response["status_code"] == 400
    assert response["error"] == "Invalid knowledge management action or fields"


def test_manual_legacy_batch_commands_are_not_exposed(tmp_path):
    cli = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"
    for command in ("legacy-memory-batch", "legacy-incident-batch"):
        result = subprocess.run(
            [sys.executable, str(cli), "knowledge", command, "--root", str(tmp_path)],
            capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == 2
        assert "knowledge requires catalog" in result.stderr


def test_stale_store_rejects_write_gate_after_branch_switch(tmp_path):
    import shutil
    import subprocess

    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (root / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, timeout=15)

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-m", "base")
    store = RepoKnowledgeStore(root)
    git("switch", "-c", "other-branch")
    with pytest.raises(RepoPlanConflictError, match="checkout changed"):
        store._require_local_journal_ignored()
=======
def test_repository_knowledge_rejects_retired_legacy_record_publication(tmp_path):
    result = manage_repository_knowledge(
        {"server": {"state_dir": str(tmp_path / "state")}},
        {
            "root": str(tmp_path), "action": "publish_legacy_record", "kind": "task",
            "record_id": "old-task", "expected_snapshot": "a" * 64,
            "operation_id": "legacy-import", "apply": True,
        },
        authorize_operator_write=lambda: True,
    )

    assert result["success"] is False
    assert result["status_code"] == 400
    assert result["error"] == "Invalid knowledge management action or fields"
>>>>>>> origin/feat/git-change-intelligence


def test_old_checkout_can_be_explicitly_bootstrapped_once(tmp_path):
    import shutil
    import subprocess

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    request = {
        "action": "bootstrap", "root": str(root), "project_id": project_id,
        "mode": "shared", "operation_id": "bootstrap-old-checkout", "apply": True,
    }

    result = manage_repository_knowledge({}, request, authorize_operator_write=lambda: True)

    assert result["success"] is True, result
    assert json.loads((local / "project.json").read_text(encoding="utf-8")) == {
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/project.json"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "project identity"],
                   check=True, timeout=15)
    from local_ai_hub.project_identity import project_scope_id

    clone = tmp_path / "relocated-clone"
    linked = tmp_path / "linked-worktree"
    subprocess.run(["git", "clone", "--quiet", str(root), str(clone)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "worktree", "add", "--quiet", "-b", "linked-agent",
                    str(linked)], check=True, timeout=15)
    assert project_scope_id(clone) == project_id
    assert project_scope_id(linked) == project_id
    retry = manage_repository_knowledge({}, request, authorize_operator_write=lambda: True)
    assert retry["success"] is True
    assert json.loads((local / "project.json").read_text(encoding="utf-8"))["project_id"] == project_id
    conflict = manage_repository_knowledge(
        {}, {**request, "project_id": "874b3b8d-2d4c-40d5-8d28-c6cf23a0f469",
             "operation_id": "bootstrap-competing-agent"},
        authorize_operator_write=lambda: True,
    )
    assert conflict["status_code"] == 409


def test_concurrent_bootstrap_agents_cannot_publish_different_project_ids(tmp_path):
    import shutil
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    barrier = Barrier(2)

    def bootstrap(project_id: str, operation_id: str) -> dict:
        barrier.wait(timeout=10)
        return manage_repository_knowledge(
            {}, {"action": "bootstrap", "root": str(root), "project_id": project_id,
                 "mode": "shared", "operation_id": operation_id, "apply": True},
            authorize_operator_write=lambda: True,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda args: bootstrap(*args), [
            ("41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "bootstrap-agent-a"),
            ("874b3b8d-2d4c-40d5-8d28-c6cf23a0f469", "bootstrap-agent-b"),
        ]))

    assert sum(result.get("success") is True for result in results) == 1
    assert sorted(result.get("status_code") for result in results if result.get("success") is False) == [409]
    manifest = json.loads((local / "project.json").read_text(encoding="utf-8"))
    assert manifest["project_id"] in {
        "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "874b3b8d-2d4c-40d5-8d28-c6cf23a0f469",
    }


def test_cli_initializes_an_existing_git_checkout(tmp_path):
    import shutil
    import subprocess
    import sys

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-cli-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    project_id = "8fc42db9-b988-4c52-8b27-0d285b3a2928"
    cli = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"

    result = subprocess.run(
        [sys.executable, str(cli), "knowledge", "init", "--root", str(root),
         "--project-id", project_id, "--operation-id", "cli-bootstrap", "--apply"],
        capture_output=True, text=True, timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads((local / "project.json").read_text(encoding="utf-8"))["project_id"] == project_id


def test_legacy_record_publish_is_not_a_runtime_knowledge_action(tmp_path):
    response = manage_repository_knowledge(
        {"server": {"state_dir": str(tmp_path / "state")}},
        {
            "action": "publish_legacy_record",
            "root": str(tmp_path),
            "kind": "task",
            "record_id": "old-task",
            "expected_snapshot": "0" * 64,
            "operation_id": "migration-op",
            "apply": True,
        },
        authorize_operator_write=lambda: True,
    )
    assert response["status_code"] == 400
    assert response["error"] == "Invalid knowledge management action or fields"


def test_manual_legacy_batch_commands_are_not_exposed(tmp_path):
    cli = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"
    for command in ("legacy-memory-batch", "legacy-incident-batch"):
        result = subprocess.run(
            [sys.executable, str(cli), "knowledge", command, "--root", str(tmp_path)],
            capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == 2
        assert "knowledge requires catalog" in result.stderr


<<<<<<< HEAD
def test_stale_store_rejects_write_gate_after_branch_switch(tmp_path):
    import shutil
    import subprocess

    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (root / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, timeout=15)

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-m", "base")
    store = RepoKnowledgeStore(root)
    git("switch", "-c", "other-branch")
    with pytest.raises(RepoPlanConflictError, match="checkout changed"):
        store._require_local_journal_ignored()


def test_old_checkout_can_be_explicitly_bootstrapped_once(tmp_path):
    import shutil
    import subprocess

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    project_id = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    request = {
        "action": "bootstrap", "root": str(root), "project_id": project_id,
        "mode": "shared", "operation_id": "bootstrap-old-checkout", "apply": True,
    }

    result = manage_repository_knowledge({}, request, authorize_operator_write=lambda: True)

    assert result["success"] is True, result
    assert json.loads((local / "project.json").read_text(encoding="utf-8")) == {
        "schema_version": 1, "project_id": project_id, "mode": "shared",
    }
    subprocess.run(["git", "-C", str(root), "add", ".local-ai-hub/project.json"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "project identity"],
                   check=True, timeout=15)
    from local_ai_hub.project_identity import project_scope_id

    clone = tmp_path / "relocated-clone"
    linked = tmp_path / "linked-worktree"
    subprocess.run(["git", "clone", "--quiet", str(root), str(clone)], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "worktree", "add", "--quiet", "-b", "linked-agent",
                    str(linked)], check=True, timeout=15)
    assert project_scope_id(clone) == project_id
    assert project_scope_id(linked) == project_id
    retry = manage_repository_knowledge({}, request, authorize_operator_write=lambda: True)
    assert retry["success"] is True
    assert json.loads((local / "project.json").read_text(encoding="utf-8"))["project_id"] == project_id
    conflict = manage_repository_knowledge(
        {}, {**request, "project_id": "874b3b8d-2d4c-40d5-8d28-c6cf23a0f469",
             "operation_id": "bootstrap-competing-agent"},
        authorize_operator_write=lambda: True,
    )
    assert conflict["status_code"] == 409


def test_concurrent_bootstrap_agents_cannot_publish_different_project_ids(tmp_path):
    import shutil
    import subprocess
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    barrier = Barrier(2)

    def bootstrap(project_id: str, operation_id: str) -> dict:
        barrier.wait(timeout=10)
        return manage_repository_knowledge(
            {}, {"action": "bootstrap", "root": str(root), "project_id": project_id,
                 "mode": "shared", "operation_id": operation_id, "apply": True},
            authorize_operator_write=lambda: True,
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda args: bootstrap(*args), [
            ("41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "bootstrap-agent-a"),
            ("874b3b8d-2d4c-40d5-8d28-c6cf23a0f469", "bootstrap-agent-b"),
        ]))

    assert sum(result.get("success") is True for result in results) == 1
    assert sorted(result.get("status_code") for result in results if result.get("success") is False) == [409]
    manifest = json.loads((local / "project.json").read_text(encoding="utf-8"))
    assert manifest["project_id"] in {
        "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "874b3b8d-2d4c-40d5-8d28-c6cf23a0f469",
    }


def test_cli_initializes_an_existing_git_checkout(tmp_path):
    import shutil
    import subprocess
    import sys

    import pytest

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "old-cli-repo"
    local = root / ".local-ai-hub"
    local.mkdir(parents=True)
    (local / ".gitignore").write_text("local/\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "init", "--quiet"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "add", "."], check=True, timeout=15)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Fixture", "-c",
                    "user.email=fixture@example.invalid", "commit", "--quiet", "-m", "old checkout"],
                   check=True, timeout=15)
    project_id = "8fc42db9-b988-4c52-8b27-0d285b3a2928"
    cli = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"

    result = subprocess.run(
        [sys.executable, str(cli), "knowledge", "init", "--root", str(root),
         "--project-id", project_id, "--operation-id", "cli-bootstrap", "--apply"],
        capture_output=True, text=True, timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads((local / "project.json").read_text(encoding="utf-8"))["project_id"] == project_id


def test_legacy_record_publish_is_not_a_runtime_knowledge_action(tmp_path):
    response = manage_repository_knowledge(
        {"server": {"state_dir": str(tmp_path / "state")}},
        {
            "action": "publish_legacy_record",
            "root": str(tmp_path),
            "kind": "task",
            "record_id": "old-task",
            "expected_snapshot": "0" * 64,
            "operation_id": "migration-op",
            "apply": True,
        },
        authorize_operator_write=lambda: True,
    )
    assert response["status_code"] == 400
    assert response["error"] == "Invalid knowledge management action or fields"


def test_manual_legacy_batch_commands_are_not_exposed(tmp_path):
    cli = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"
    for command in ("legacy-memory-batch", "legacy-incident-batch"):
        result = subprocess.run(
            [sys.executable, str(cli), "knowledge", command, "--root", str(tmp_path)],
            capture_output=True, text=True, timeout=15,
        )
        assert result.returncode == 2
        assert "knowledge requires catalog" in result.stderr


=======
>>>>>>> codex/pr9-v4-final-publish-20261130
def test_stale_store_rejects_write_gate_after_branch_switch(tmp_path):
    import shutil
    import subprocess

    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (root / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, timeout=15)

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("add", ".")
    git("commit", "-m", "base")
    store = RepoKnowledgeStore(root)
    git("switch", "-c", "other-branch")
    with pytest.raises(RepoPlanConflictError, match="checkout changed"):
        store._require_local_journal_ignored()


def test_preview_requires_current_revision_and_explicit_authorized_save(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }))
    record = {"schema_version": 1, "project_id": project, "kind": "business_rule", "id": "rule",
              "payload": {"title": "Rule", "statement": "Current intent", "layer": "intended"},
              "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": []}
    request = {"root": str(root), "action": "preview_edit", "record": record, "expected_revision": ""}
    preview = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert preview["success"] and preview["before"] is None
    assert not (root / ".local-ai-hub/local").exists()
    apply = {**request, "action": "save_edit", "preview_digest": preview["preview_digest"],
             "operation_id": "op1", "apply": True}
    assert manage_repository_knowledge({}, apply, authorize_operator_write=lambda: False)["status_code"] == 403
    changed = {**record, "payload": {**record["payload"], "statement": "Changed after preview"}}
    assert manage_repository_knowledge({}, {**apply, "record": changed}, authorize_operator_write=lambda: True)["status_code"] == 409
    assert manage_repository_knowledge({}, apply, authorize_operator_write=lambda: True)["success"]
    assert RepoKnowledgeStore(root).get("business_rule", "rule")["record"] == record
    assert manage_repository_knowledge({}, request, authorize_operator_write=lambda: True)["status_code"] == 409
    report = manage_repository_knowledge({}, {"root": str(root), "action": "audit"}, authorize_operator_write=lambda: False)
    assert report["findings"][0]["type"] == "unverified_knowledge"
    assert report["resolutions"] == []
    finding = report["findings"][0]
    remediation = manage_repository_knowledge({}, {
        "root": str(root), "action": "preview_remediation",
        "finding_id": finding["id"], "subject_digest": finding["subject_digest"],
    }, authorize_operator_write=lambda: False)
    assert remediation["success"] and remediation["preview"]
    assert finding["id"] in remediation["contract"]["description"]
    assert finding["subject_digest"] in remediation["contract"]["description"]
    assert any("Revalidate" in item for item in remediation["contract"]["acceptance_criteria"])
    stale = manage_repository_knowledge({}, {
        "root": str(root), "action": "preview_remediation",
        "finding_id": finding["id"], "subject_digest": "0" * 64,
    }, authorize_operator_write=lambda: False)
    assert stale["success"] is False and stale["status_code"] == 400
    assert manage_repository_knowledge({"security": {"allowed_roots": []}}, request,
                                       authorize_operator_write=lambda: True)["status_code"] == 403


def test_manual_incident_preview_and_save_use_scoped_knowledge_contract(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }))
    incident = {
        "operation_class": "command",
        "error_class": "RuntimeError",
        "redacted_message": "Build failed because the configured path was missing",
        "root_cause": "The project path was not configured.",
        "verified_fix": "Set the project path and rerun the command.",
        "resolved": True,
        "confidence": 0.9,
    }
    preview_request = {"root": str(root), "action": "preview_incident", "incident": incident}
    preview = manage_repository_knowledge({}, preview_request, authorize_operator_write=lambda: False)
    assert preview["success"] is True
    record = preview["after"]
    assert record["kind"] == "incident"
    assert record["project_id"] == project
    assert record["payload"]["verified_fix"] == incident["verified_fix"]
    assert not (root / ".local-ai-hub/agent-os/incidents").exists()

    save_request = {
        **preview_request,
        "action": "save_incident",
        "expected_revision": preview["expected_revision"],
        "preview_digest": preview["preview_digest"],
        "operation_id": "op_incident_1",
        "apply": True,
    }
    assert manage_repository_knowledge({}, save_request, authorize_operator_write=lambda: False)["status_code"] == 403
    assert manage_repository_knowledge({}, save_request, authorize_operator_write=lambda: True)["success"] is True
    assert RepoKnowledgeStore(root).get("incident", record["id"])["record"] == record


def test_legacy_record_publication_is_not_a_runtime_knowledge_action(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    result = manage_repository_knowledge({}, {
        "action": "publish_legacy_record", "root": str(root), "kind": "task",
        "record_id": "task-1", "expected_snapshot": "a" * 64,
        "operation_id": "migration-1", "apply": True,
    }, authorize_operator_write=lambda: True)
    assert result["status_code"] == 400
    assert result["error"] == "Invalid knowledge management action or fields"


def test_legacy_migration_preview_commands_are_not_cli_actions(tmp_path):
    hubctl = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"
    for action in ("legacy-task-batch", "legacy-memory-batch", "legacy-incident-batch"):
        result = subprocess.run(
            [sys.executable, str(hubctl), "knowledge", action, "--root", str(tmp_path)],
            capture_output=True, text=True, check=False,
        )
        assert result.returncode == 2
        assert "knowledge requires" in result.stderr


def test_retired_dashboard_command_is_not_a_cli_alias():
    hubctl = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"
    result = subprocess.run(
        [sys.executable, str(hubctl), "dashboard"],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 2
    assert "invalid choice" in result.stderr


def test_handoff_inventory_includes_only_valid_project_records(tmp_path):
    import hashlib

    from local_ai_hub.repo_task_handoff import list_task_handoffs

    root = tmp_path / "repo"
    directory = root / ".local-ai-hub/agent-os/handoffs"
    directory.mkdir(parents=True)
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    origin = "task-original"
    handoff_id = "handoff-" + hashlib.sha256(origin.encode()).hexdigest()[:24]
    record = {
        "schema_version": 1, "project_id": project, "kind": "handoff", "id": handoff_id,
        "payload": {
            "origin_task_id": origin, "historical_status": "planned",
            "contract": {"goal": "Resume work", "description": "", "acceptance_criteria": [],
                         "non_goals": [], "constraints": [], "risk_profile": "normal"},
            "checkpoint": {"phase": "", "next_action": "", "blockers": [], "affected_paths": []},
        },
        "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": [],
    }
    (directory / (handoff_id + ".json")).write_text(json.dumps(record), encoding="utf-8")
    (directory / "invalid.json").write_text("not JSON", encoding="utf-8")
    result = list_task_handoffs(RepoKnowledgeStore(root))
    assert result["complete"] is False
    assert result["issues"] == ["invalid_or_unavailable_handoff"]
    assert len(result["handoffs"]) == 1
    item = result["handoffs"][0]
    assert item["id"] == handoff_id
    assert item["requires_revalidation"] is True
    assert item["revision"]
    request = {"root": str(root), "action": "handoff_list", "limit": 32}
    response = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert response["success"] is True
    assert response["handoffs"] == result["handoffs"]
    preview_request = {"root": str(root), "action": "preview_handoff_resume",
                       "handoff_id": handoff_id, "expected_revision": item["revision"]}
    preview = manage_repository_knowledge({}, preview_request, authorize_operator_write=lambda: False)
    assert preview["success"] is True
    assert preview["requires_revalidation"] is True
    assert preview["contract"]["goal"] == "Resume work"
    assert "verification_receipts" not in preview["contract"]
    assert preview["historical_verification"] == []
    assert preview["preview_digest"]
    assert manage_repository_knowledge(
        {}, {**preview_request, "expected_revision": "0" * 64}, authorize_operator_write=lambda: False
    )["status_code"] == 409
    assert manage_repository_knowledge(
        {"security": {"allowed_roots": []}}, preview_request, authorize_operator_write=lambda: False
    )["status_code"] == 403
    assert manage_repository_knowledge(
        {"security": {"allowed_roots": []}}, request, authorize_operator_write=lambda: False
    )["status_code"] == 403
    assert not (root / ".local-ai-hub/local").exists()


<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
<<<<<<< HEAD
=======
def test_handoff_preflight_is_scoped_read_only_and_never_imports_runtime_state(tmp_path):
=======
def test_handoff_preflight_rejects_vee_tasks_without_publishing(tmp_path):
    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
>>>>>>> origin/feat/verified-execution-engine
    from local_ai_hub.repo_task_handoff import build_task_handoff, preflight_task_handoffs

    root = tmp_path / "repo"
    directory = root / ".local-ai-hub/agent-os/handoffs"
    directory.mkdir(parents=True)
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)

    task = {
        "task_id": "task-vee", "status": "planned", "repo_root": str(root),
        "contract": _canonical_task_contract("Private task details", "review safe changes"),
        "checkpoint": {},
    }
    with pytest.raises(RepoPlanValidationError, match="custom SLO profile"):
        build_task_handoff(store, task)
    result = preflight_task_handoffs(store, [task], inventory_complete=False)
    assert not result["complete"]
    assert not result["runtime_state_imported"]
    assert len(result["records"]) == 1
    assert result["records"][0]["state"] == "blocked_invalid_or_out_of_scope"
    assert not list(directory.iterdir())
    assert not (root / ".local-ai-hub/local").exists()


<<<<<<< HEAD
def test_handoff_preflight_rejects_unbounded_inventory_and_unknown_completeness(tmp_path):
    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    from local_ai_hub.repo_task_handoff import preflight_task_handoffs

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    for tasks in (None, {}, (), [None] * 65):
        with pytest.raises(RepoPlanValidationError):
            preflight_task_handoffs(store, tasks)
    for complete in (None, 1, "true"):
        with pytest.raises(RepoPlanValidationError):
            preflight_task_handoffs(store, [], inventory_complete=complete)
    report = preflight_task_handoffs(store, [None] * 64)
    assert report["complete"] is True
    assert report["records"] == [{"state": "blocked_invalid_or_out_of_scope"}] * 64
    assert not (root / ".local-ai-hub/local").exists()


def test_handoff_preflight_blocks_changed_corrupt_and_read_only_targets(tmp_path):
    from local_ai_hub.repo_task_handoff import build_task_handoff, preflight_task_handoffs

    root = tmp_path / "repo"
    directory = root / ".local-ai-hub/agent-os/handoffs"
    directory.mkdir(parents=True)
    manifest_path = root / ".local-ai-hub/project.json"
    manifest = {
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    task = {"task_id": "task-review", "status": "planned", "repo_root": str(root),
            "contract": {"goal": "Current private intent"}, "checkpoint": {}}
    record = build_task_handoff(store, task)
    target = directory / (record["id"] + ".json")
    published = {**record, "payload": {**record["payload"], "contract": {
        **record["payload"]["contract"], "goal": "Previously reviewed intent",
    }}}
    target.write_text(json.dumps(published), encoding="utf-8")
    before = target.read_bytes()
    report = preflight_task_handoffs(store, [task])
    assert report["records"][0]["state"] == "blocked_existing_record_differs"
    assert target.read_bytes() == before
    assert "private intent" not in str(report)
    target.write_text("private malformed payload", encoding="utf-8")
    report = preflight_task_handoffs(store, [task])
    assert report["records"] == [{"state": "blocked_invalid_or_out_of_scope"}]
    assert "private malformed payload" not in str(report)
    target.unlink()
    manifest_path.write_text(json.dumps({**manifest, "mode": "read_only"}), encoding="utf-8")
    report = preflight_task_handoffs(store, [task])
    assert report["records"][0]["state"] == "blocked_read_only"
    assert list(directory.iterdir()) == []
    assert not (root / ".local-ai-hub/local").exists()


def test_handoff_preflight_rejects_a_changed_publication_epoch(tmp_path, monkeypatch):
    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanConflictError
    from local_ai_hub.repo_task_handoff import preflight_task_handoffs

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    epochs = iter(["before"])
    monkeypatch.setattr(store, "read_epoch", lambda: next(epochs, "changed"))
    with pytest.raises(RepoPlanConflictError, match="changed during read"):
        preflight_task_handoffs(store, [])
    assert not (root / ".local-ai-hub/local").exists()


>>>>>>> origin/feat/native-desktop-hub
=======
>>>>>>> codex/pr9-v4-snapshot
=======
>>>>>>> codex/pr9-v4-clean-publish
def test_portable_handoff_receipt_summary_never_grants_current_verification(tmp_path):
    from local_ai_hub.repo_task_handoff import (
        attach_historical_verification, build_task_handoff, handoff_resume_contract,
    )
=======
def test_vee_portable_handoff_rejects_before_receipt_projection(tmp_path):
    from local_ai_hub.repo_task_handoff import build_task_handoff
>>>>>>> origin/feat/verified-execution-engine
    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    import pytest

    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    store = RepoKnowledgeStore(root)
    task = {
        "task_id": "task-demo", "status": "completed", "repo_root": str(root),
        "contract": _canonical_task_contract("Review the order", "Run order tests", "test"),
        "checkpoint": {},
    }
    with pytest.raises(RepoPlanValidationError, match="custom SLO profile"):
        build_task_handoff(store, task)


def test_vee_handoff_rejects_without_changing_uncommitted_source(tmp_path):
    import shutil
    import subprocess
    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    from local_ai_hub.repo_task_handoff import build_task_handoff

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "repo"
    root.mkdir()

    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], check=True,
                              capture_output=True, timeout=15).stdout

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
<<<<<<< HEAD
    (origin / ".local-ai-hub/.gitignore").write_text("local/\n", encoding="utf-8")
    (origin / "order.py").write_bytes(b"paid = False\n")
    git(origin, "add", ".")
    git(origin, "commit", "-m", "base")
    (origin / "order.py").write_bytes(b"paid = True\n")
    before = git(origin, "status", "--porcelain")
    store = RepoKnowledgeStore(origin)
    task = {"task_id": "task-1", "repo_root": str(origin), "status": "blocked",
            "contract": {"goal": "Fix order", "acceptance_criteria": ["Correct order state"]},
            "checkpoint": {"affected_paths": ["order.py"]}}
    legacy = build_task_handoff(store, task)
    assert inspect_handoff_dependencies(store, legacy)["resume_allowed"] is False
    record = attach_source_dependencies(store, legacy)
    assert inspect_handoff_dependencies(store, record)["resume_allowed"] is True
    assert before == git(origin, "status", "--porcelain")
    store.save(record, expected_revision="", owner="operator",
               idempotency_key="handoff", authorize_write=lambda: True)
    git(origin, "add", ".local-ai-hub/agent-os/handoffs")
    git(origin, "commit", "-m", "handoff only")
    clone = tmp_path / "clone"
    git(tmp_path, "clone", str(origin), str(clone))
    copy = RepoKnowledgeStore(clone)
    item = copy.get("handoff", record["id"], verify_sources=False)
    request = {"root": str(clone), "action": "preview_handoff_resume",
               "handoff_id": record["id"], "expected_revision": item["revision"]}
    blocked = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert blocked["success"] is True
    assert blocked["resume_allowed"] is False
    assert blocked["dependencies"]["paths"][0]["status"] == "different"
    assert blocked["dependencies"]["runtime_verified"] is False
    (clone / "order.py").write_bytes(b"paid = True\n")
    allowed = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert allowed["resume_allowed"] is True
    assert allowed["preview_digest"] != blocked["preview_digest"]
    assert allowed["dependencies"]["coverage"] == "declared_affected_paths_only"
    from local_ai_hub.repo_task_handoff import validate_resume_creation

    creation = {
        "action": "create", "root": str(clone), "repo_root": str(clone),
        "task_id": "task-new", "contract": allowed["contract"],
        "handoff_resume": {"handoff_id": record["id"], "revision": allowed["revision"],
                           "preview_digest": allowed["preview_digest"]},
=======
    source = root / "order.py"
    source.write_bytes(b"paid = False\n")
    git("add", ".")
    git("commit", "-m", "base")
    source.write_bytes(b"paid = True\n")
    before = git("status", "--porcelain")
    task = {
        "task_id": "task-1", "repo_root": str(root), "status": "blocked",
        "contract": _canonical_task_contract("Fix order", "inspect order behavior"),
        "checkpoint": {"affected_paths": ["order.py"]},
>>>>>>> origin/feat/verified-execution-engine
    }

    with pytest.raises(RepoPlanValidationError, match="custom SLO profile"):
        build_task_handoff(RepoKnowledgeStore(root), task)
    assert git("status", "--porcelain") == before
    assert source.read_bytes() == b"paid = True\n"
    assert not (root / ".local-ai-hub/agent-os/handoffs").exists()

<<<<<<< HEAD
    created = []
    responses = []
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(
        agent_tasks=SimpleNamespace(state_store=SimpleNamespace(enabled=True),
                                    create=lambda *args, **kwargs: created.append((args, kwargs))),
    ))
    handler = SimpleNamespace(_agent=lambda: "agent", _authorization_root=str(clone),
                              _send=lambda status, body: responses.append((status, body)))
    handle_agent_state_tasks(handler, creation)
    assert responses[0][0] == 409
    assert responses[0][1]["operation_not_started"] is True
    assert not created
    assert not (clone / ".local-ai-hub/local").exists()

    (clone / "order.py").write_bytes(b"paid = True\n")
    reallowed = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert reallowed["resume_allowed"] is True
    creation["contract"] = reallowed["contract"]
    creation["handoff_resume"]["preview_digest"] = reallowed["preview_digest"]

    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_identity import ScopeContext
    from local_ai_hub.agent_task_models import GoalContract
    from local_ai_hub.agent_tasks import TaskStore

    resumed = TaskStore(AgentStateStore(tmp_path / "resume-state" / "agent_state.sqlite")).create(
        GoalContract.from_dict(allowed["contract"]),
        ScopeContext(repository_id=record["project_id"], task_id="task-new"),
        task_id="task-new", repo_root=str(clone),
        _handoff_resume=creation["handoff_resume"],
    )
    canonical_attempt = RepoKnowledgeStore(clone).get("task", "task-new", verify_sources=False)["record"]
    assert canonical_attempt["payload"]["previous_attempt"] == {
        "attempt_id": record["payload"]["origin_task_id"], "parent_revision": allowed["revision"],
    }
    assert "repo_root" not in json.dumps(canonical_attempt)
    assert resumed.task_id == "task-new"
    assert "paid = True" not in str(record)
    bad = {**record, "payload": {**record["payload"], "source_dependencies": []}}
    with pytest.raises(RepoPlanValidationError):
        inspect_handoff_dependencies(store, bad)


def test_handoff_untracked_private_and_unsafe_dependency_is_not_hashed(tmp_path):
=======
def test_vee_handoff_rejects_before_private_source_export(tmp_path):
>>>>>>> origin/feat/verified-execution-engine
    import shutil
    import subprocess
    import pytest

    from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError
    from local_ai_hub.repo_task_handoff import build_task_handoff

    if shutil.which("git") is None:
        pytest.skip("Git unavailable")
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init"], check=True, capture_output=True, timeout=15)
    (root / ".local-ai-hub").mkdir()
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (root / "untracked.py").write_bytes(b"data")
    (root / ".env").write_bytes(b"example")
    subprocess.run(["git", "-C", str(root), "add", ".env"], check=True, capture_output=True, timeout=15)
    task = {
        "task_id": "task-private", "repo_root": str(root), "status": "planned",
        "contract": _canonical_task_contract("Review source", "review untracked changes"),
        "checkpoint": {"affected_paths": ["untracked.py", ".env"]},
    }

    with pytest.raises(RepoPlanValidationError, match="custom SLO profile"):
        build_task_handoff(RepoKnowledgeStore(root), task)
    assert (root / ".env").read_bytes() == b"example"
    assert (root / "untracked.py").read_bytes() == b"data"
    assert not (root / ".local-ai-hub/agent-os/handoffs").exists()

def test_agent_state_inventory_reads_only_schema_and_rejects_unknown_fields(tmp_path):
    import sqlite3
    from contextlib import closing

    from local_ai_hub.agent_state_inventory import inspect_agent_state_inventory

    db = tmp_path / "agent_state.sqlite"
    assert inspect_agent_state_inventory(tmp_path)["reason"] == "database_unavailable"
    assert not db.exists()
    with closing(sqlite3.connect(db)) as con:
        con.execute("""CREATE TABLE agent_tasks_projection (
            task_id TEXT PRIMARY KEY, status TEXT NOT NULL, owner TEXT NOT NULL,
            lease_id TEXT NOT NULL, contract TEXT NOT NULL, context TEXT NOT NULL,
            checkpoint TEXT NOT NULL, receipts TEXT NOT NULL, heartbeat_expires_at REAL NOT NULL,
            created_at REAL NOT NULL, updated_at REAL NOT NULL)""")
        con.execute("INSERT INTO agent_tasks_projection VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    ("task-a", "planned", "private-owner", "private-lease", "private-contract",
                     "{}", "{}", "{}", 0, 0, 0))
        con.commit()
    before = db.read_bytes()
    report = inspect_agent_state_inventory(tmp_path)
    assert report["success"] and report["complete"]
    assert not report["canonical_cutover_supported"]
    assert not report["row_values_read"]
    assert not report["classification_is_export_authority"]
    fields = {row["field"]: row["classification"] for row in report["tables"][0]["fields"]}
    assert fields["contract"] == "G+L"
    assert fields["lease_id"] == "L"
    assert fields["receipts"] == "L"
    assert "private-contract" not in str(report) and "private-lease" not in str(report)
    assert db.read_bytes() == before
    assert sorted(p.name for p in tmp_path.iterdir()) == ["agent_state.sqlite"]
    with closing(sqlite3.connect(db)) as con:
        con.execute("ALTER TABLE agent_tasks_projection ADD COLUMN new_durable_field TEXT")
        con.execute("CREATE TABLE new_store (value TEXT)")
        con.commit()
    report = inspect_agent_state_inventory(tmp_path)
    assert report["success"] and not report["complete"]
    rows = {row["table"]: row for row in report["tables"]}
    assert rows["new_store"]["state"] == "unclassified"
    assert {"field": "new_durable_field", "classification": "unclassified"} in rows["agent_tasks_projection"]["fields"]
    sidecar = tmp_path / "agent_state.sqlite-wal"
    sidecar.write_bytes(b"pending")
    assert inspect_agent_state_inventory(tmp_path)["reason"] == "offline_snapshot_required"
    assert sidecar.read_bytes() == b"pending"


def test_batch_http_requires_exact_scope_authorization_and_reviewed_content(tmp_path):
    root = tmp_path / "repo"
    (root / ".local-ai-hub").mkdir(parents=True)
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    record = {"schema_version": 1, "project_id": project, "kind": "business_rule", "id": "rule",
              "payload": {"title": "Rule", "statement": "Current intent", "layer": "intended"},
              "provenance": {"origin_kind": "manual"}, "evidence": [], "relations": []}
    records = [{"record": record, "expected_revision": ""},
               {"record": {**record, "id": "other-rule"}, "expected_revision": ""}]
    request = {"root": str(root), "action": "preview_batch", "records": records}
    preview = manage_repository_knowledge({}, request, authorize_operator_write=lambda: False)
    assert preview["success"]
    assert not (root / ".local-ai-hub/local").exists()
    apply = {**request, "action": "save_batch", "preview_digest": preview["preview_digest"],
             "operation_id": "batch", "apply": True}
    assert manage_repository_knowledge({}, apply, authorize_operator_write=lambda: False)["status_code"] == 403
    assert manage_repository_knowledge(
        {"security": {"allowed_roots": []}}, apply, authorize_operator_write=lambda: True
    )["status_code"] == 403
    assert manage_repository_knowledge(
        {}, {**apply, "records": records[:1]}, authorize_operator_write=lambda: True
    )["status_code"] == 409
    result = manage_repository_knowledge({}, apply, authorize_operator_write=lambda: True)
    assert result["success"] and len(result["file_revisions"]) == 2
    assert not result["canonical_cutover_supported"]
    assert RepoKnowledgeStore(root).get("business_rule", "rule")["record"] == record
