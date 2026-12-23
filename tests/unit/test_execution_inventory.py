import base64
from pathlib import Path

import pytest

from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.agent_events import AgentStateStore
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import TaskStore
from local_ai_hub.agent_verification import VerificationStore
from local_ai_hub.execution_inventory import (
    check_repository_scope, compile_repository_contract, execution_exclusion_signing_payload,
    repository_resources,
)
from local_ai_hub.verified_execution import expand_declared_inventory


def _contract():
    return {"goal": "review", "slo_profile": {"verified_execution": {
        "version": 1, "inventory": {"scope": "repository", "checks": [{
            "name": "review", "evidence_type": "source_review",
        }]},
    }}}


def _exclusion_signature(root: Path, private_key, *, reviewer_id: str, path: str, reason: str) -> str:
    payload = execution_exclusion_signing_payload(
        str(root), reviewer_id=reviewer_id, path=path, reason=reason,
    )
    return base64.b64encode(private_key.sign(payload)).decode("ascii")


def test_server_compiles_all_in_scope_resources_and_detects_drift(tmp_path: Path):
    (tmp_path / "a.py").write_text("x = 1", encoding="utf-8")
    (tmp_path / "b.py").write_text("y = 2", encoding="utf-8")
    contract = GoalContract.from_dict(compile_repository_contract(_contract(), str(tmp_path)))
    assert contract.acceptance_criteria == ("review: a.py", "review: b.py")
    config = contract.slo_profile["verified_execution"]
    assert check_repository_scope(config, str(tmp_path))["complete"]
    (tmp_path / "c.py").write_text("z = 3", encoding="utf-8")
    result = check_repository_scope(config, str(tmp_path))
    assert not result["complete"]
    assert result["added_preview"] == ["c.py"]
    (tmp_path / "b.py").unlink()
    assert check_repository_scope(config, str(tmp_path))["removed_preview"] == ["b.py"]


def test_reject_incomplete_declared_repository_scope(tmp_path: Path):
    (tmp_path / "a.py").write_text("a", encoding="utf-8")
    (tmp_path / "b.py").write_text("b", encoding="utf-8")
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"]["resources"] = ["a.py"]
    with pytest.raises(ValueError, match="differ"):
        compile_repository_contract(contract, str(tmp_path))


def test_repository_inventory_refuses_incomplete_inventory(tmp_path: Path):
    (tmp_path / "large.txt").write_bytes(b"x" * 2_000_001)
    with pytest.raises(ValueError, match="incomplete"):
        repository_resources(str(tmp_path))


def test_partition_manifest_is_disjoint_complete_and_detects_outside_changes(tmp_path: Path):
    for name in ("a.py", "b.py", "c.py", "d.py", "e.py"):
        (tmp_path / name).write_text("pass", encoding="utf-8")
    resources = []
    configurations = []
    for index in range(3):
        contract = _contract()
        contract["slo_profile"]["verified_execution"]["inventory"]["partition"] = {"index": index, "size": 2}
        created = GoalContract.from_dict(compile_repository_contract(contract, str(tmp_path)))
        config = created.slo_profile["verified_execution"]
        inventory = config["inventory"]
        assert inventory["partition"]["total"] == 3
        assert inventory["partition"]["resource_count"] == 5
        assert check_repository_scope(config, str(tmp_path))["complete"]
        resources.extend(inventory["resources"])
        configurations.append(config)
    assert resources == ["a.py", "b.py", "c.py", "d.py", "e.py"]
    assert len({config["inventory"]["partition"]["manifest_sha256"] for config in configurations}) == 1
    (tmp_path / "z.py").write_text("pass", encoding="utf-8")
    assert check_repository_scope(configurations[0], str(tmp_path))["status"] == "partition_manifest_changed"


def test_partition_rejects_forged_manifest(tmp_path: Path):
    (tmp_path / "a.py").write_text("pass", encoding="utf-8")
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"]["partition"] = {
        "index": 0, "size": 1, "total": 3,
    }
    with pytest.raises(ValueError, match="manifest changed"):
        compile_repository_contract(contract, str(tmp_path))


def test_change_inventory_includes_deleted_staged_and_untracked(tmp_path: Path):
    import subprocess

    from local_ai_hub.execution_inventory import change_resources

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Fixture")
    (tmp_path / "deleted.py").write_text("pass", encoding="utf-8")
    (tmp_path / "unchanged.py").write_text("pass", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "fixture")
    base = git("rev-parse", "HEAD")
    (tmp_path / "deleted.py").unlink()
    (tmp_path / "staged.py").write_text("pass", encoding="utf-8")
    git("add", "staged.py")
    (tmp_path / "untracked.py").write_text("pass", encoding="utf-8")
    assert change_resources(str(tmp_path), base) == ["deleted.py", "staged.py", "untracked.py"]
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(scope="changes", base_revision=base)
    created = GoalContract.from_dict(compile_repository_contract(contract, str(tmp_path)))
    config = created.slo_profile["verified_execution"]
    assert check_repository_scope(config, str(tmp_path))["complete"]
    (tmp_path / "extra.py").write_text("pass", encoding="utf-8")
    assert check_repository_scope(config, str(tmp_path))["added_preview"] == ["extra.py"]
    with pytest.raises(ValueError, match="full lowercase"):
        change_resources(str(tmp_path), "HEAD")


def test_change_inventory_refuses_truncated_git_output(monkeypatch, tmp_path: Path):
    from types import SimpleNamespace

    from local_ai_hub import process_utils
    from local_ai_hub.execution_inventory import change_resources

    calls = []

    def truncated_git(argv, **kwargs):
        calls.append((argv, kwargs["max_output_bytes"]))
        return SimpleNamespace(
            returncode=0, stdout=b"C:\\partial", stderr=b"", stdout_truncated=True, stderr_truncated=False,
        )

    monkeypatch.setattr(process_utils, "run_hidden", truncated_git)
    with pytest.raises(ValueError, match="unavailable or exceeds byte limit"):
        change_resources(str(tmp_path))
    assert len(calls) == 1
    assert calls[0][1] == 8_000_000


def test_change_inventory_includes_project_mapped_tests_and_binds_policy(tmp_path: Path):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Fixture")
    (tmp_path / "src.py").write_text("pass", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_src.py").write_text("pass", encoding="utf-8")
    policy = tmp_path / ".local-ai.toml"
    policy.write_text('[affected_tests_mapping]\n"src.py" = ["tests/test_src.py"]\n', encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "fixture")
    (tmp_path / "src.py").write_text("x = 1", encoding="utf-8")
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(scope="changes", include_mapped_tests=True)
    created = GoalContract.from_dict(compile_repository_contract(contract, str(tmp_path)))
    config = created.slo_profile["verified_execution"]
    assert config["inventory"]["resources"] == ["src.py", "tests/test_src.py"]
    assert len(config["inventory"]["policy_sha256"]) == 64
    assert check_repository_scope(config, str(tmp_path))["complete"]
    policy.write_text('[affected_tests_mapping]\n"src.py" = ["tests/missing.py"]\n', encoding="utf-8")
    assert not check_repository_scope(config, str(tmp_path))["complete"]
    with pytest.raises(ValueError, match="no allowed inventory match"):
        compile_repository_contract(contract, str(tmp_path))


def test_explicit_exclusions_are_exact_persisted_and_rechecked(tmp_path: Path):
    import base64
    import json
    import subprocess
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    for name in ("a.py", "b.py", "c.py"):
        (tmp_path / name).write_text("pass", encoding="utf-8")
    (tmp_path / ".local-ai-hub").mkdir()
    (tmp_path / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    (tmp_path / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin",
                    "https://github.com/example/vee-fixture.git"], check=True)
    reviewer = Ed25519PrivateKey.generate()
    public_key = base64.b64encode(reviewer.public_key().public_bytes_raw()).decode("ascii")
    signature = _exclusion_signature(
        tmp_path, reviewer, reviewer_id="reviewer", path="b.py", reason="generated fixture",
    )
    policy_text = (
        '[[verified_execution_exclusions]]\npath = "b.py"\nreason = "generated fixture"\n'
        f'approved_by = "reviewer"\nsignature = "{signature}"\n'
    )
    policy_path = tmp_path / ".local-ai.toml"
    policy_path.write_text(policy_text, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "approved exclusion policy"], check=True, capture_output=True)
    contract = _contract()
    inventory = contract["slo_profile"]["verified_execution"]["inventory"]
    inventory["exclusions"] = [{"path": "b.py", "reason": "generated fixture"}]
    reviewer_keys = {"reviewer": public_key}
    created = GoalContract.from_dict(compile_repository_contract(
        contract, str(tmp_path), reviewer_public_keys=reviewer_keys, requester_id="agent",
    ))
    state_dir = tmp_path.parent / f"{tmp_path.name}-state"
    state_dir.mkdir()
    task_store = TaskStore(AgentStateStore(state_dir / "agent_state.sqlite"))
    task_store.problem_reviewer_public_keys = reviewer_keys
    task = task_store.create(
        created, ScopeContext(repository_id="repo_fixture", task_id="exclusion-task"),
        task_id="exclusion-task", actor="agent", repo_root=str(tmp_path),
    )
    assert task.owner == "agent"
    completion = VerificationStore(task_store.state_store, task_store=task_store).completion(task.task_id)
    assert completion.execution["scope_check"]["complete"] is True
    config = created.slo_profile["verified_execution"]
    assert created.acceptance_criteria == (
        "review: .gitignore", "review: .local-ai.toml", "review: a.py", "review: c.py",
    )
    assert config["inventory"]["exclusions"] == inventory["exclusions"]
    assert check_repository_scope(
        config, str(tmp_path), reviewer_public_keys=reviewer_keys, requester_id="agent",
    )["complete"]
    invalid_signature = base64.b64encode(b"x" * 64).decode("ascii")
    policy_path.write_text(policy_text.replace(signature, invalid_signature), encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", ".local-ai.toml"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "invalid reviewer signature"], check=True, capture_output=True)
    assert not check_repository_scope(
        config, str(tmp_path), reviewer_public_keys=reviewer_keys, requester_id="agent",
    )["complete"]
    policy_path.write_text(policy_text, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", ".local-ai.toml"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "restore reviewer signature"], check=True, capture_output=True)
    assert check_repository_scope(
        config, str(tmp_path), reviewer_public_keys=reviewer_keys, requester_id="agent",
    )["complete"]
    policy_path.write_text(policy_text.replace("generated fixture", "changed approval"), encoding="utf-8")
    assert not check_repository_scope(
        config, str(tmp_path), reviewer_public_keys=reviewer_keys, requester_id="agent",
    )["complete"]
    policy_path.write_text(policy_text, encoding="utf-8")
    assert check_repository_scope(
        config, str(tmp_path), reviewer_public_keys=reviewer_keys, requester_id="agent",
    )["complete"]
    (tmp_path / "d.py").write_text("pass", encoding="utf-8")
    assert check_repository_scope(
        config, str(tmp_path), reviewer_public_keys=reviewer_keys, requester_id="agent",
    )["added_preview"] == ["d.py"]
    (tmp_path / "b.py").unlink()
    assert not check_repository_scope(
        config, str(tmp_path), reviewer_public_keys=reviewer_keys, requester_id="agent",
    )["complete"]


def test_committed_exclusion_policy_without_independent_signature_is_rejected(tmp_path: Path):
    import subprocess

    for name in ("a.py", "b.py"):
        (tmp_path / name).write_text("pass", encoding="utf-8")
    (tmp_path / ".local-ai.toml").write_text(
        '[[verified_execution_exclusions]]\npath = "b.py"\nreason = "generated fixture"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "unsigned exclusion policy"], check=True, capture_output=True)
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"]["exclusions"] = [
        {"path": "b.py", "reason": "generated fixture"}
    ]

    with pytest.raises(ValueError, match="signed reviewer approval"):
        compile_repository_contract(contract, str(tmp_path))


def test_agent_cannot_self_approve_inventory_exclusion(tmp_path: Path):
    import base64
    import subprocess
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    for name in ("a.py", "b.py"):
        (tmp_path / name).write_text("pass", encoding="utf-8")
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.email", "test@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "config", "user.name", "Test"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "remote", "add", "origin",
                    "https://github.com/example/vee-fixture.git"], check=True)
    reviewer = Ed25519PrivateKey.generate()
    public_key = base64.b64encode(reviewer.public_key().public_bytes_raw()).decode("ascii")
    signature = _exclusion_signature(
        tmp_path, reviewer, reviewer_id="reviewer", path="b.py", reason="problem area",
    )
    (tmp_path / ".local-ai.toml").write_text(
        '[[verified_execution_exclusions]]\npath = "b.py"\nreason = "problem area"\n'
        f'approved_by = "reviewer"\nsignature = "{signature}"\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-m", "project baseline"], check=True, capture_output=True)
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"]["exclusions"] = [
        {"path": "b.py", "reason": "problem area"}
    ]
    with pytest.raises(ValueError, match="reviewer must differ"):
        compile_repository_contract(
            contract, str(tmp_path), reviewer_public_keys={"reviewer": public_key},
            requester_id="reviewer",
        )


@pytest.mark.parametrize("exclusions", [
    [{"path": "*.py", "reason": "wildcard"}],
    [{"path": "../a.py", "reason": "escape"}],
    [{"path": "missing.py", "reason": "typo"}],
    [{"path": "a.py", "reason": ""}],
    [{"path": "a.py", "reason": "one"}, {"path": "a.py", "reason": "two"}],
    [{"path": "a.py", "reason": "all resources"}],
])
def test_invalid_exclusions_fail_closed(tmp_path: Path, exclusions):
    (tmp_path / "a.py").write_text("pass", encoding="utf-8")
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"]["exclusions"] = exclusions
    with pytest.raises(ValueError, match="exclusion"):
        compile_repository_contract(contract, str(tmp_path))


def test_exclusions_not_supported_for_declared_inventory():
    contract = _contract()
    inventory = contract["slo_profile"]["verified_execution"]["inventory"]
    inventory.update(scope="declared", resources=["a.py"],
                     exclusions=[{"path": "b.py", "reason": "not in scope"}])
    with pytest.raises(ValueError, match="exclusions require"):
        GoalContract.from_dict(contract)


def test_transitive_mapped_impact_cycles_and_missing_targets(tmp_path: Path):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Fixture")
    for name in ("src.py", "test_consumer.py", "test_downstream.py"):
        (tmp_path / name).write_text("pass", encoding="utf-8")
    policy = tmp_path / ".local-ai.toml"
    policy.write_text(
        '[affected_tests_mapping]\n'
        '"src.py" = ["test_consumer.py"]\n'
        '"test_consumer.py" = ["test_downstream.py"]\n'
        '"test_downstream.py" = ["test_consumer.py"]\n', encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "fixture")
    (tmp_path / "src.py").write_text("x = 1", encoding="utf-8")
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(
        scope="changes", include_mapped_tests=True,
    )
    created = GoalContract.from_dict(compile_repository_contract(contract, str(tmp_path)))
    config = created.slo_profile["verified_execution"]
    assert config["inventory"]["resources"] == ["src.py", "test_consumer.py", "test_downstream.py"]
    assert check_repository_scope(config, str(tmp_path))["complete"]
    (tmp_path / "test_downstream.py").unlink()
    assert not check_repository_scope(config, str(tmp_path))["complete"]
    with pytest.raises(ValueError, match="no allowed inventory match"):
        compile_repository_contract(contract, str(tmp_path))


def test_static_python_import_impact_includes_transitive_and_deleted_modules(tmp_path: Path):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Fixture")
    package = tmp_path / "src" / "demo"
    package.mkdir(parents=True)
    for name, source in {
        "__init__.py": "",
        "api.py": "def api(): return 1\n",
        "consumer.py": "from .api import api\n",
        "downstream.py": "from demo.consumer import api\n",
        "unrelated.py": "import os\n",
    }.items():
        (package / name).write_text(source, encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "fixture")
    (package / "api.py").unlink()
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(
        scope="changes", include_python_imports=True,
    )
    created = GoalContract.from_dict(compile_repository_contract(contract, str(tmp_path)))
    config = created.slo_profile["verified_execution"]
    assert config["inventory"]["resources"] == [
        "src/demo/api.py", "src/demo/consumer.py", "src/demo/downstream.py",
    ]
    assert config["inventory"]["include_python_imports"] is True
    assert check_repository_scope(config, str(tmp_path))["complete"]
    (package / "unrelated.py").write_text("from demo.consumer import api\n", encoding="utf-8")
    assert check_repository_scope(config, str(tmp_path))["added_preview"] == ["src/demo/unrelated.py"]


def test_static_python_import_impact_falls_back_for_invalid_source(tmp_path: Path):
    import subprocess

    subprocess.check_call(["git", "-C", str(tmp_path), "init"])
    (tmp_path / "bad.py").write_text("def broken(", encoding="utf-8")
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(
        scope="changes", include_python_imports=True,
    )
    created = GoalContract.from_dict(compile_repository_contract(contract, str(tmp_path)))
    inventory = created.slo_profile["verified_execution"]["inventory"]
    assert inventory["resources"] == ["bad.py"]
    assert inventory["python_import_impact"] == {"status": "conservative_full_repository"}


def test_code_index_impact_expands_cross_language_candidates_and_rechecks(tmp_path: Path):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Fixture")
    for path, contents in {
        "api.ts": "export type User = string;\n",
        "consumer.php": "<?php function useUser(User $user) {}\n",
        "tests/consumer.test.php": "<?php // user contract test\n",
        "README.md": "API documentation\n",
    }.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents, encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "fixture")
    (tmp_path / "api.ts").write_text("export type User = { id: string };\n", encoding="utf-8")

    class CodeIndex:
        candidates = ["consumer.php", "tests/consumer.test.php", "../outside.php"]

        def impact(self, root, changed_paths, *, max_dependents):
            return {
                "success": True, "root": str(tmp_path.resolve()),
                "confidence": 0.97, "indexed_changed_files": len(changed_paths),
                "changed_files_count": len(changed_paths), "truncated": False,
                "coverage": {"complete": True},
                "likely_dependents": [{
                    "path": path, "symbols": ["User"], "mentions": 2,
                    "edge_kinds": ["inherits"],
                    "edge_evidence": [{
                        "kind": "inherits", "source": "UserConsumer", "target": "User", "line": 8,
                    }],
                }
                                      for path in self.candidates],
                "suggested_tests": [],
            }

        def verify_impact_freshness(self, root, changed_paths, impact):
            return {
                "status": "verified_current", "checked_paths": 3,
                "verified_count": 3, "stale_count": 0, "unknown_count": 0,
            }

    index = CodeIndex()
    contract = _contract()
    inventory = contract["slo_profile"]["verified_execution"]["inventory"]
    inventory.update(scope="changes", include_semantic_impact=True)
    created = GoalContract.from_dict(
        compile_repository_contract(contract, str(tmp_path), code_index=index)
    )
    config = created.slo_profile["verified_execution"]
    assert config["inventory"]["resources"] == [
        "README.md", "api.ts", "consumer.php", "tests/consumer.test.php",
    ]
    assert config["inventory"]["semantic_impact"]["status"] == "conservative_full_repository"
    assert config["inventory"]["semantic_impact"]["candidate_paths"] == [
        "consumer.php", "tests/consumer.test.php",
    ]
    assert config["inventory"]["semantic_impact"]["candidate_links"] == [
        {"path": "consumer.php", "relation": "likely_dependent", "symbols": ["User"], "count": 2,
         "edge_kinds": ["inherits"], "edge_evidence": [
             {"kind": "inherits", "source": "UserConsumer", "target": "User", "line": 8},
         ]},
        {"path": "tests/consumer.test.php", "relation": "likely_dependent", "symbols": ["User"], "count": 2,
         "edge_kinds": ["inherits"], "edge_evidence": [
             {"kind": "inherits", "source": "UserConsumer", "target": "User", "line": 8},
         ]},
    ]
    assert config["inventory"]["semantic_impact"]["analysis"] == {
        "status": "candidate_scan", "coverage_complete": True,
        "dependency_graph_complete": False, "truncated": False, "confidence": 0.97,
        "freshness": {
            "status": "verified_current", "checked_paths": 3,
            "verified_count": 3, "stale_count": 0, "unknown_count": 0,
        },
    }
    assert check_repository_scope(config, str(tmp_path), code_index=index)["complete"]

    class InconsistentFreshnessCodeIndex(CodeIndex):
        def verify_impact_freshness(self, root, changed_paths, impact):
            return {
                "status": "verified_current", "checked_paths": 3,
                "verified_count": 2, "stale_count": 1, "unknown_count": 0,
            }

    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(
        scope="changes", include_semantic_impact=True,
    )
    inconsistent = GoalContract.from_dict(compile_repository_contract(
        contract, str(tmp_path), code_index=InconsistentFreshnessCodeIndex(),
    )).slo_profile["verified_execution"]["inventory"]["semantic_impact"]["analysis"]["freshness"]
    assert inconsistent == {
        "status": "verification_incomplete", "checked_paths": 0,
        "verified_count": 0, "stale_count": 0, "unknown_count": 1,
    }

    index.candidates.append("README.md")
    result = check_repository_scope(config, str(tmp_path), code_index=index)
    assert result["complete"] is False
    assert result["status"] == "semantic_impact_changed"

    class ForeignCodeIndex(CodeIndex):
        def impact(self, root, changed_paths, *, max_dependents):
            result = super().impact(root, changed_paths, max_dependents=max_dependents)
            result["root"] = str(tmp_path.parent)
            return result

    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(
        scope="changes", include_semantic_impact=True,
    )
    foreign = GoalContract.from_dict(
        compile_repository_contract(contract, str(tmp_path), code_index=ForeignCodeIndex())
    ).slo_profile["verified_execution"]["inventory"]["semantic_impact"]
    assert foreign["candidate_paths"] == []
    assert foreign["analysis"]["status"] == "unavailable"


def test_current_typescript_code_index_edge_adds_candidate_without_narrowing_inventory(tmp_path: Path):
    import subprocess

    from local_ai_hub.code_index import CodeIndex
    from local_ai_hub.repo_tools import RepositoryTools

    root = tmp_path / "repo"
    root.mkdir()
    for path, contents in {
        "api.ts": "export function readUser(): string { return ''; }\n",
        "consumer.ts": "import { readUser } from './api'; export const view = () => readUser();\n",
        "unrelated.ts": "export const untouched = 1;\n",
    }.items():
        (root / path).write_text(contents, encoding="utf-8")
    subprocess.check_call(["git", "-C", str(root), "init"], stdout=subprocess.DEVNULL)
    subprocess.check_call(["git", "-C", str(root), "add", "."])
    subprocess.check_call(["git", "-C", str(root), "-c", "user.email=fixture@example.invalid",
                           "-c", "user.name=Fixture", "commit", "-m", "initial"],
                          stdout=subprocess.DEVNULL)
    (root / "api.ts").write_text("export function readUser(): string { return 'updated'; }\n", encoding="utf-8")

    config = {"server": {"state_dir": str(tmp_path / "state")}, "rag": {"extensions": [".ts"]}}
    index = CodeIndex(config, RepositoryTools(config))
    try:
        for path in ("api.ts", "consumer.ts", "unrelated.ts"):
            assert index.update_file(str(root), path)["success"]
        impact = index.impact(str(root), ["api.ts"], max_dependents=64)
        assert any(item["path"] == "consumer.ts" for item in impact["likely_dependents"])

        contract = _contract()
        contract["slo_profile"]["verified_execution"]["inventory"].update(
            scope="changes", include_semantic_impact=True,
        )
        created = GoalContract.from_dict(compile_repository_contract(
            contract, str(root), code_index=index,
        ))
        inventory = created.slo_profile["verified_execution"]["inventory"]
        assert inventory["resources"] == ["api.ts", "consumer.ts", "unrelated.ts"]
        assert "consumer.ts" in inventory["semantic_impact"]["candidate_paths"]
        assert inventory["semantic_impact"]["analysis"]["freshness"]["status"] == "verified_current"
        assert inventory["semantic_impact"]["analysis"]["dependency_graph_complete"] is False
    finally:
        index.close()


@pytest.mark.parametrize(
    ("freshness", "expected_status"),
    [
        pytest.param({
            "status": "stale", "checked_paths": 2,
            "verified_count": 1, "stale_count": 1, "unknown_count": 0,
        }, "stale", id="stale-edge-endpoint"),
        pytest.param({
            "status": "verified_current", "checked_paths": 1,
            "verified_count": 1, "stale_count": 0, "unknown_count": 0,
        }, "verification_incomplete", id="underreported-endpoint-count"),
    ],
)
def test_unverified_code_index_candidates_are_not_added_to_inventory(
    tmp_path: Path, freshness: dict, expected_status: str,
):
    import subprocess

    for path in ("api.py", "consumer.py", "unrelated.py"):
        (tmp_path / path).write_text("pass\n", encoding="utf-8")
    subprocess.check_call(["git", "-C", str(tmp_path), "init"], stdout=subprocess.DEVNULL)
    subprocess.check_call(["git", "-C", str(tmp_path), "add", "."])
    subprocess.check_call(["git", "-C", str(tmp_path), "-c", "user.email=fixture@example.invalid",
                           "-c", "user.name=Fixture", "commit", "-m", "initial"],
                          stdout=subprocess.DEVNULL)
    (tmp_path / "api.py").write_text("updated\n", encoding="utf-8")

    class StaleCodeIndex:
        def impact(self, root, changed_paths, *, max_dependents):
            return {
                "success": True, "root": str(tmp_path.resolve()), "confidence": 0.8,
                "coverage": {"complete": True}, "dependency_graph_complete": False,
                "truncated": False, "likely_dependents": [{
                    "path": "consumer.py", "symbols": ["consumer"], "mentions": 1,
                    "edge_kinds": ["imports"], "edge_evidence": [],
                }], "suggested_tests": [],
            }

        def verify_impact_freshness(self, root, changed_paths, impact):
            return freshness

    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(
        scope="changes", include_semantic_impact=True,
    )
    created = GoalContract.from_dict(
        compile_repository_contract(contract, str(tmp_path), code_index=StaleCodeIndex())
    )
    inventory = created.slo_profile["verified_execution"]["inventory"]
    assert inventory["resources"] == ["api.py", "consumer.py", "unrelated.py"]
    assert inventory["semantic_impact"]["candidate_paths"] == []
    assert inventory["semantic_impact"]["analysis"]["freshness"]["status"] == expected_status


def test_code_index_impact_falls_back_to_full_repository_when_incomplete(tmp_path: Path):
    import subprocess

    subprocess.check_call(["git", "-C", str(tmp_path), "init"])
    for path, contents in {
        "api.rs": "pub fn api() {}\n",
        "consumer.js": "import { api } from './api';\n",
        "docs/example.md": "api()\n",
    }.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents, encoding="utf-8")

    class IncompleteCodeIndex:
        def impact(self, root, changed_paths, *, max_dependents):
            return {
                "success": True, "root": str(Path(root).resolve()),
                "confidence": 0.5, "indexed_changed_files": 0,
                "changed_files_count": len(changed_paths), "truncated": True,
                "coverage": {"complete": False},
                "likely_dependents": [], "suggested_tests": [],
            }

    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"].update(
        scope="changes", include_semantic_impact=True,
    )
    created = GoalContract.from_dict(
        compile_repository_contract(contract, str(tmp_path), code_index=IncompleteCodeIndex())
    )
    inventory = created.slo_profile["verified_execution"]["inventory"]
    assert inventory["resources"] == ["api.rs", "consumer.js", "docs/example.md"]
    assert inventory["semantic_impact"]["status"] == "conservative_full_repository"
    assert inventory["semantic_impact"]["candidate_paths"] == []
    assert inventory["semantic_impact"]["analysis"]["coverage_complete"] is False
    assert inventory["semantic_impact"]["analysis"]["truncated"] is True


@pytest.mark.parametrize("link,path", [
    ({"path": "a.py", "relation": "completion_proof", "symbols": [], "count": 1}, "a.py"),
    ({"path": "../outside.py", "relation": "likely_dependent", "symbols": [], "count": 1}, "../outside.py"),
])
def test_semantic_impact_candidate_links_are_typed_and_inventory_scoped(link, path):
    manifest = {
        "status": "conservative_full_repository", "candidate_paths": [path],
        "candidate_links": [link],
        "analysis": {"status": "candidate_scan", "coverage_complete": True,
                     "dependency_graph_complete": False, "truncated": False, "confidence": 0.8,
                     "freshness": {"status": "not_checked", "checked_paths": 0,
                         "verified_count": 0, "stale_count": 0, "unknown_count": 0}},
    }
    inventory = {"resources": ["a.py"], "checks": [{"name": "review", "evidence_type": "source_review"}],
                 "scope": "changes", "include_semantic_impact": True,
                 "semantic_impact": manifest}
    with pytest.raises(ValueError, match="semantic impact"):
        expand_declared_inventory([], {"inventory": inventory})


def test_python_import_policy_is_supported_for_repository_freshness(tmp_path: Path):
    (tmp_path / "a.py").write_text("pass", encoding="utf-8")
    contract = _contract()
    contract["slo_profile"]["verified_execution"]["inventory"]["include_python_imports"] = True
    compiled = compile_repository_contract(contract, str(tmp_path))
    inventory = compiled["slo_profile"]["verified_execution"]["inventory"]
    assert inventory["scope"] == "repository"
    assert inventory["include_python_imports"] is True
    assert inventory["resources"] == ["a.py"]


def test_next_obligation_source_preview_is_exact_bounded_and_scope_fenced(tmp_path: Path):
    import hashlib

    from local_ai_hub.execution_source_context import obligation_source_context

    source = tmp_path / "module.py"
    source.write_text("x = 1\n" * 60, encoding="utf-8")
    config = {"inventory": {"scope": "repository", "resources": ["module.py"]}}
    execution = {"scope_check": {"complete": True}, "next_obligation": {
        "resource": "module.py", "evidence_type": "source_review",
    }}
    kwargs = {"requested_root": str(tmp_path), "trusted_root": str(tmp_path)}
    result = obligation_source_context(config, execution, **kwargs)
    assert result is not None
    assert result["text"].replace("\r\n", "\n") == "x = 1\n" * 40
    assert result["total_lines"] == 60
    assert result["file_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert obligation_source_context(config, execution, **{**kwargs, "requested_root": str(tmp_path.parent)}) is None
    assert obligation_source_context(config, {**execution, "scope_check": {"complete": False}}, **kwargs) is None
    changed_config = {"inventory": {"scope": "changes", "resources": ["module.py"]}}
    changed_result = obligation_source_context(changed_config, execution, **kwargs)
    assert changed_result is not None and changed_result["file_sha256"] == result["file_sha256"]
    assert obligation_source_context({"inventory": {"scope": "declared", "resources": ["module.py"]}}, execution, **kwargs) is None
    assert obligation_source_context(config, {**execution, "next_obligation": {
        "resource": "module.py", "evidence_type": "unsupported"}}, **kwargs) is None
    (tmp_path / ".local-ai.toml").write_text('exclude_paths = ["module.py"]\n', encoding="utf-8")
    assert obligation_source_context(config, execution, **kwargs) is None


@pytest.mark.parametrize("filename", ["app.mjs", "app.kts", "app.cxx"])
def test_next_obligation_source_preview_accepts_language_import_suffixes(
    tmp_path: Path, filename: str,
):
    from local_ai_hub.execution_source_context import obligation_source_context

    (tmp_path / filename).write_text("source\n", encoding="utf-8")
    config = {"inventory": {"scope": "repository", "resources": [filename]}}
    execution = {
        "scope_check": {"complete": True},
        "next_obligation": {"resource": filename, "evidence_type": "source_review"},
    }

    assert obligation_source_context(
        config, execution, requested_root=str(tmp_path), trusted_root=str(tmp_path),
    ) is not None


@pytest.mark.parametrize(("filename", "content"), [
    ("openapi.json", '{"openapi":"3.1.0"}\n'),
    ("schema.sql", "CREATE TABLE items (id INTEGER);\n"),
    ("service.toml", 'name = "service"\n'),
    ("guide.rst", "Guide text\n"),
])
def test_next_obligation_source_preview_accepts_api_schema_and_config_resources(
    tmp_path: Path, filename: str, content: str,
):
    from local_ai_hub.execution_source_context import obligation_source_context

    (tmp_path / filename).write_text(content, encoding="utf-8")
    config = {"inventory": {"scope": "repository", "resources": [filename]}}
    execution = {
        "scope_check": {"complete": True},
        "next_obligation": {"resource": filename, "evidence_type": "source_review"},
    }

    result = obligation_source_context(
        config, execution, requested_root=str(tmp_path), trusted_root=str(tmp_path),
    )

    assert result is not None
    assert result["relative_path"] == filename
    assert result["text"].replace("\r\n", "\n") == content


@pytest.mark.parametrize("evidence_type", ["source_review", "test", "benchmark"])
def test_next_obligation_source_preview_supports_every_receipt_kind(tmp_path: Path, evidence_type: str):
    from local_ai_hub.execution_source_context import obligation_source_context

    (tmp_path / "check.py").write_text("def check():\n    return True\n", encoding="utf-8")
    config = {"inventory": {"scope": "repository", "resources": ["check.py"]}}
    execution = {
        "scope_check": {"complete": True},
        "next_obligation": {"resource": "check.py", "evidence_type": evidence_type},
    }

    result = obligation_source_context(
        config, execution, requested_root=str(tmp_path), trusted_root=str(tmp_path),
    )

    assert result is not None
    assert result["relative_path"] == "check.py"
    assert result["text"].startswith("def check():")


def test_related_obligation_context_includes_indexed_consumers_and_tests_with_bounds(tmp_path: Path, monkeypatch):
    from local_ai_hub import execution_source_context

    class RepositoryTools:
        def context_pack_paths(self, root, query, paths, **kwargs):
            self.request = (root, query, paths, kwargs)
            return {
                "success": True, "root": root, "context": "module, consumer, and test snippets",
                "evidence": [{"path": path, "start_line": 1, "end_line": 4,
                              "file_sha256": str(index) * 64}
                             for index, path in enumerate(paths)],
                "estimated_tokens": 50, "scanned_files": len(paths),
            }

    class CodeIndex:
        def impact(self, root, paths, **kwargs):
            return {
                "success": True, "root": root,
                "changed_symbols": [{"name": "module_symbol"}],
                "likely_dependents": [{"path": "api_consumer.py", "symbols": ["consumer_api"]}],
                "suggested_tests": [{"path": "test_module.py"}],
            }

    monkeypatch.setattr(
        execution_source_context, "criterion_review_paths",
        lambda *_args: ["module.py", "implementation.py"],
    )
    repository_tools = RepositoryTools()
    result = execution_source_context.obligation_related_context(
        {"inventory": {"scope": "repository", "resources": [
            "module.py", "implementation.py", "api_consumer.py", "test_module.py",
        ], "exclusions": [{"path": "private.py", "reason": "private"}],
            "include_mapped_tests": True}},
            {"scope_check": {"complete": True}, "next_obligation": {
                "criterion": "review module", "resource": "module.py",
                "evidence_type": "source_review", "depends_on": ["review implementation"],
            }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=repository_tools, code_index=CodeIndex(),
    )

    assert result is not None
    assert result["relation_coverage"] == "incomplete"
    assert result["context"] == "module, consumer, and test snippets"
    assert repository_tools.request[2] == [
        "module.py", "implementation.py", "api_consumer.py", "test_module.py",
    ]
    assert repository_tools.request[3]["max_tokens"] == 1600
    assert repository_tools.request[3]["force_include_paths"] == ["module.py"]
    assert "module_symbol" in repository_tools.request[1]
    assert "consumer_api" in repository_tools.request[1]


def test_related_obligation_context_includes_exact_inventoried_dependency(tmp_path: Path):
    from local_ai_hub import execution_source_context

    class RepositoryTools:
        def context_pack_paths(self, root, query, paths, **kwargs):
            self.paths = paths
            self.query = query
            return {
                "success": True, "root": root, "context": "dependency context",
                "evidence": [{"path": path, "start_line": 1, "end_line": 1,
                              "file_sha256": "a" * 64} for path in paths],
            }

    repository_tools = RepositoryTools()
    result = execution_source_context.obligation_related_context(
        {"inventory": {"scope": "repository", "include_semantic_impact": True,
                        "resources": ["module.py", "dependency.py", "unrelated.py"],
                        "checks": [{"name": "review"}]}},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": "review: module.py", "resource": "module.py",
            "evidence_type": "source_review", "depends_on": ["review: dependency.py"],
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=repository_tools,
    )

    assert result is not None
    assert result["relation_coverage"] == "unavailable"
    assert repository_tools.paths == ["module.py", "dependency.py"]


@pytest.mark.parametrize(("filename", "content"), [
    ("openapi.json", '{"openapi":"3.1.0"}\n'),
    ("schema.sql", "CREATE TABLE items (id INTEGER);\n"),
    ("service.toml", 'name = "service"\n'),
    ("guide.rst", "Guide text\n"),
    ("AGENTS.md", "Review module against the repository project rules.\n"),
])
def test_related_obligation_context_retrieves_api_schema_and_config_resources(
    tmp_path: Path, filename: str, content: str,
):
    from local_ai_hub.execution_source_context import obligation_related_context
    from local_ai_hub.repo_tools import RepositoryTools

    (tmp_path / filename).write_text(content, encoding="utf-8")
    result = obligation_related_context(
        {"inventory": {"scope": "repository", "resources": [filename]}},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": f"review {filename}", "resource": filename,
            "evidence_type": "source_review",
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=RepositoryTools({}),
    )

    assert result is not None
    assert filename in {item["path"] for item in result["evidence"]}
    assert content.strip() in result["context"]


def test_related_obligation_context_includes_declared_agent_rules_with_mapped_tests(
    tmp_path: Path,
):
    from local_ai_hub.execution_source_context import obligation_related_context
    from local_ai_hub.repo_tools import RepositoryTools

    (tmp_path / "module.py").write_text("def review_module():\n    return True\n", encoding="utf-8")
    rules = "Review module according to project rules before changing behavior.\n"
    (tmp_path / "AGENTS.md").write_text(rules, encoding="utf-8")
    result = obligation_related_context(
        {"inventory": {
            "scope": "repository", "resources": ["module.py", "AGENTS.md"],
            "include_mapped_tests": True,
        }},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": "review module", "resource": "module.py",
            "evidence_type": "source_review",
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=RepositoryTools({}),
    )

    assert result is not None
    assert "project rules" in result["context"]
    assert "AGENTS.md" in {item["path"] for item in result["evidence"]}


def test_related_obligation_context_keeps_project_rules_and_manifests_with_mapped_tests(tmp_path: Path):
    from local_ai_hub.execution_source_context import obligation_related_context

    class RepositoryTools:
        def context_pack_paths(self, root, query, paths, **kwargs):
            self.paths = paths
            return {
                "success": True, "root": root, "context": "bounded project context",
                "evidence": [{
                    "path": path, "start_line": 1, "end_line": 1,
                    "file_sha256": "a" * 64,
                } for path in paths],
            }

    repository_tools = RepositoryTools()
    resources = [
        "module.py", "test_module.py", ".local-ai.toml", "Cargo.toml", "Dockerfile",
        "setup.gemspec", "excluded.gemspec",
    ]
    result = obligation_related_context(
        {"inventory": {
            "scope": "changes", "resources": resources, "include_mapped_tests": True,
            "exclusions": [{"path": "excluded.gemspec", "reason": "Reviewed separately"}],
        }},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": "review module", "resource": "module.py",
            "evidence_type": "source_review",
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=repository_tools,
    )

    assert result is not None
    assert set(repository_tools.paths) == {
        "module.py", "test_module.py", ".local-ai.toml", "Cargo.toml",
        "Dockerfile", "setup.gemspec",
    }


def test_related_obligation_context_prioritizes_project_rules_within_candidate_limit(
    tmp_path: Path, monkeypatch,
):
    from local_ai_hub import execution_source_context

    class RepositoryTools:
        def context_pack_paths(self, root, query, paths, **kwargs):
            self.paths = paths
            return {
                "success": True, "root": root, "context": "bounded project context",
                "evidence": [{
                    "path": path, "start_line": 1, "end_line": 1,
                    "file_sha256": "a" * 64,
                } for path in paths],
            }

    dependencies = [f"dependency_{index}.py" for index in range(70)]
    resources = ["module.py", ".local-ai.toml", *dependencies]
    monkeypatch.setattr(
        execution_source_context, "criterion_review_paths",
        lambda *_args: dependencies,
    )
    repository_tools = RepositoryTools()
    result = execution_source_context.obligation_related_context(
        {"inventory": {"scope": "repository", "resources": resources}},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": "review module", "resource": "module.py",
            "evidence_type": "source_review",
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=repository_tools,
    )

    assert result is not None
    assert len(repository_tools.paths) == 64
    assert repository_tools.paths[0] == "module.py"
    assert ".local-ai.toml" in repository_tools.paths


def test_related_obligation_retrieval_never_reads_code_index_paths_outside_inventory(
    tmp_path: Path, monkeypatch,
):
    from local_ai_hub import execution_source_context

    class RepositoryTools:
        def context_pack_paths(self, root, query, paths, **kwargs):
            self.paths = paths
            self.query = query
            return {
                "success": True, "root": root, "context": "bounded source",
                "evidence": [{"path": path, "start_line": 1, "end_line": 1,
                              "file_sha256": "a" * 64} for path in paths],
            }

    class CodeIndex:
        def impact(self, root, paths, **kwargs):
            return {
                "success": True, "root": root,
                "changed_symbols": [],
                "likely_dependents": [{"path": "unlisted.py", "symbols": ["private_api"]}],
                "suggested_tests": [],
            }

    monkeypatch.setattr(
        execution_source_context, "criterion_review_paths", lambda *_args: ["module.py"],
    )
    repository_tools = RepositoryTools()
    result = execution_source_context.obligation_related_context(
        {"inventory": {"scope": "repository", "resources": ["module.py"]}},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": "review module", "resource": "module.py",
            "evidence_type": "source_review",
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=repository_tools, code_index=CodeIndex(),
    )

    assert result is not None
    assert repository_tools.paths == ["module.py"]
    assert "private_api" not in repository_tools.query


def test_related_obligation_retrieval_rejects_out_of_inventory_evidence(tmp_path: Path, monkeypatch):
    from local_ai_hub import execution_source_context

    class RepositoryTools:
        def context_pack_paths(self, root, query, paths, **kwargs):
            return {
                "success": True, "root": root, "context": "unlisted source excerpt",
                "evidence": [{"path": "private.py", "start_line": 1, "end_line": 1,
                              "file_sha256": "a" * 64}],
            }

    monkeypatch.setattr(
        execution_source_context, "criterion_review_paths", lambda *_args: ["module.py"],
    )
    result = execution_source_context.obligation_related_context(
        {"inventory": {"scope": "repository", "resources": ["module.py"]}},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": "review module", "resource": "module.py",
            "evidence_type": "source_review",
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=RepositoryTools(),
    )

    assert result is None


@pytest.mark.parametrize("evidence_type", ["source_review", "test", "benchmark"])
def test_related_obligation_retrieval_returns_current_symbol_and_test_snippets(
    tmp_path: Path, monkeypatch, evidence_type: str,
):
    from local_ai_hub import execution_source_context
    from local_ai_hub.repo_tools import RepositoryTools

    (tmp_path / "module.py").write_text("def make_value():\n    return 1\n", encoding="utf-8")
    (tmp_path / "api_consumer.py").write_text(
        "from module import make_value\ndef consumer_api():\n    return make_value()\n",
        encoding="utf-8",
    )
    (tmp_path / "test_module.py").write_text(
        "from module import make_value\ndef test_make_value():\n    assert make_value() == 1\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        execution_source_context, "criterion_review_paths", lambda *_args: ["module.py"],
    )

    class CodeIndex:
        def impact(self, root, paths, **kwargs):
            return {
                "success": True, "root": root,
                "changed_symbols": [{"name": "make_value"}],
                "likely_dependents": [{"path": "api_consumer.py", "symbols": ["consumer_api"]}],
                "suggested_tests": [{"path": "test_module.py"}],
            }

    result = execution_source_context.obligation_related_context(
        {"inventory": {"scope": "repository", "resources": [
            "module.py", "api_consumer.py", "test_module.py",
        ], "include_mapped_tests": True}},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": "review make_value", "resource": "module.py",
            "evidence_type": evidence_type,
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=RepositoryTools({}), code_index=CodeIndex(),
    )

    assert result is not None
    assert "def make_value" in result["context"]
    assert "consumer_api" in result["context"]
    assert "test_make_value" in result["context"]
    assert {item["path"] for item in result["evidence"]} == {
        "module.py", "api_consumer.py", "test_module.py",
    }


def test_related_obligation_retrieval_finds_bounded_lexical_candidates_across_inventory(
    tmp_path: Path,
):
    from local_ai_hub.execution_source_context import obligation_related_context
    from local_ai_hub.repo_tools import RepositoryTools

    (tmp_path / "module.py").write_text("def calculate_tax(value):\n    return value\n", encoding="utf-8")
    resources = ["module.py"]
    for index in range(70):
        name = f"a{index:02d}.txt"
        (tmp_path / name).write_text("unrelated placeholder content\n", encoding="utf-8")
        resources.append(name)
    candidate = "zz_tax_calculation_handling.md"
    (tmp_path / candidate).write_text(
        "Tax calculation handling must preserve the rounding rule.\n", encoding="utf-8",
    )
    resources.append(candidate)
    mapped_test = "test_tax_calculation.py"
    (tmp_path / mapped_test).write_text(
        "Tax calculation handling test checks the rounding rule.\n", encoding="utf-8",
    )
    resources.append(mapped_test)

    result = obligation_related_context(
        {"inventory": {"scope": "repository", "resources": resources}},
        {"scope_check": {"complete": True}, "next_obligation": {
            "criterion": "review tax calculation handling and rounding rule",
            "resource": "module.py", "evidence_type": "source_review",
        }},
        requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=RepositoryTools({}),
    )

    assert result is not None
    assert candidate in {item["path"] for item in result["evidence"]}
    assert mapped_test not in {item["path"] for item in result["evidence"]}
    assert "preserve the rounding rule" in result["context"]
    assert result["lexical_coverage"] == "complete"


@pytest.mark.parametrize("evidence_type", ["source_review", "test", "benchmark"])
def test_related_obligation_context_enforces_project_path_policy(
    tmp_path: Path, evidence_type: str,
):
    from local_ai_hub.execution_source_context import obligation_related_context
    from local_ai_hub.repo_tools import RepositoryTools

    (tmp_path / "module.py").write_text("def inspect():\n    return True\n", encoding="utf-8")
    (tmp_path / ".local-ai.toml").write_text('exclude_paths = ["module.py"]\n', encoding="utf-8")
    config = {"inventory": {"scope": "repository", "resources": ["module.py"]}}
    execution = {"scope_check": {"complete": True}, "next_obligation": {
        "criterion": "inspect module", "resource": "module.py", "evidence_type": evidence_type,
    }}

    result = obligation_related_context(
        config, execution, requested_root=str(tmp_path), trusted_root=str(tmp_path),
        repository_tools=RepositoryTools({}),
    )

    assert result is None


def test_next_obligation_source_preview_rejects_symlink_and_unlisted_path(tmp_path: Path):
    from local_ai_hub.execution_source_context import obligation_source_context

    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("secret = 1\n", encoding="utf-8")
    link = root / "module.py"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unavailable")
    config = {"inventory": {"scope": "repository", "resources": ["module.py"]}}
    execution = {"scope_check": {"complete": True}, "next_obligation": {
        "resource": "module.py", "evidence_type": "source_review",
    }}
    kwargs = {"requested_root": str(root), "trusted_root": str(root)}
    assert obligation_source_context(config, execution, **kwargs) is None
    execution["next_obligation"]["resource"] = "../outside.py"
    assert obligation_source_context(config, execution, **kwargs) is None


def test_changed_source_context_rejects_deleted_and_excluded_sources(tmp_path: Path):
    from local_ai_hub.execution_source_context import obligation_source_context

    hidden = tmp_path / ".git" / "private.py"
    hidden.parent.mkdir()
    hidden.write_text("private = 1\n", encoding="utf-8")
    for resource in (".git/private.py", "deleted.py"):
        config = {"inventory": {"scope": "changes", "resources": [resource]}}
        execution = {"scope_check": {"complete": True}, "next_obligation": {
            "resource": resource, "evidence_type": "source_review",
        }}
        assert obligation_source_context(
            config, execution, requested_root=str(tmp_path), trusted_root=str(tmp_path),
        ) is None


def test_language_import_impact_adds_local_dependents_and_rechecks(tmp_path: Path):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Fixture")
    (tmp_path / "go.mod").write_text("module example.test/app\n", encoding="utf-8")
    (tmp_path / "internal" / "model").mkdir(parents=True)
    (tmp_path / "internal" / "model" / "model.go").write_text(
        "package model\ntype Model int\n", encoding="utf-8",
    )
    (tmp_path / "main.go").write_text(
        'package main\nimport "example.test/app/internal/model"\nfunc main() { _ = model.Model(1) }\n',
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "fixture")
    base_revision = git("rev-parse", "HEAD")
    (tmp_path / "internal" / "model" / "model.go").write_text(
        "package model\ntype Model string\n", encoding="utf-8",
    )
    raw = {"goal": "review", "slo_profile": {"verified_execution": {
        "version": 1,
        "inventory": {
            "scope": "changes", "base_revision": base_revision,
                "include_language_imports": True, "checks": [{"name": "review", "evidence_type": "source_review"}],
        },
    }}}
    contract = GoalContract.from_dict(compile_repository_contract(raw, str(tmp_path)))
    inventory = contract.slo_profile["verified_execution"]["inventory"]
    assert inventory["resources"] == ["internal/model/model.go", "main.go"]
    checked = check_repository_scope(contract.slo_profile["verified_execution"], str(tmp_path))
    assert checked["complete"], checked


@pytest.mark.parametrize(("files", "changed_path", "dependent_path"), [
    (
        {
            "src/model.ts": "export type Model = string;\n",
            "src/app.ts": 'import { Model } from "./model";\nconst model: Model = "ready";\n',
        },
        "src/model.ts", "src/app.ts",
    ),
    (
        {
            "src/lib.rs": "mod model;\nuse crate::model::Thing;\npub fn use_it(_: Thing) {}\n",
            "src/model.rs": "pub struct Thing;\n",
        },
        "src/model.rs", "src/lib.rs",
    ),
])
def test_language_import_impact_tracks_typescript_and_rust_dependents(
    tmp_path: Path, files: dict[str, str], changed_path: str, dependent_path: str,
):
    import time

    from local_ai_hub.execution_imports import language_import_dependents

    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")

    reverse = language_import_dependents(
        str(tmp_path), files, {changed_path}, deadline=time.monotonic() + 2,
    )

    assert reverse[changed_path] == {dependent_path}


def test_language_import_impact_tracks_typescript_paths_alias(tmp_path: Path):
    import time

    from local_ai_hub.execution_imports import language_import_dependents

    files = {
        "tsconfig.json": '{"compilerOptions":{"baseUrl":".","paths":{"@/*":["src/*"]}}}\n',
        "src/app.ts": 'import { User } from "@/models/user";\nconst user: User = {} as User;\n',
        "src/models/user.ts": "export interface User { id: string }\n",
    }
    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")

    reverse = language_import_dependents(
        str(tmp_path), files, {"src/models/user.ts"}, deadline=time.monotonic() + 2,
    )

    assert reverse["src/models/user.ts"] == {"src/app.ts"}


def test_language_import_impact_uses_nested_typescript_project_config(tmp_path: Path):
    import time

    from local_ai_hub.execution_imports import language_import_dependents

    files = {
        "apps/web/tsconfig.json": '{"compilerOptions":{"paths":{"@web/*":["src/*"]}}}\n',
        "apps/web/src/app.ts": 'import { User } from "@web/user";\nconst user: User = {} as User;\n',
        "apps/web/src/user.ts": "export interface User { id: string }\n",
    }
    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")

    reverse = language_import_dependents(
        str(tmp_path), files, {"apps/web/src/user.ts"}, deadline=time.monotonic() + 2,
    )

    assert reverse["apps/web/src/user.ts"] == {"apps/web/src/app.ts"}


@pytest.mark.parametrize("config", [
    '{"extends":"../shared.json","compilerOptions":{"paths":{"@/*":["src/*"]}}}',
    '{"references":[{"path":"./app"}],"compilerOptions":{"paths":{"@/*":["src/*"]}}}',
    '{"compilerOptions":{"baseUrl":"../outside","paths":{"@/*":["src/*"]}}}',
])
def test_language_import_impact_fails_closed_for_unsupported_typescript_config(
    tmp_path: Path, config: str,
):
    import time

    from local_ai_hub.execution_imports import language_import_dependents

    files = {
        "tsconfig.json": config,
        "src/app.ts": 'import { User } from "@/models/user";\n',
        "src/models/user.ts": "export interface User { id: string }\n",
    }
    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")

    with pytest.raises(ValueError, match="extended JavaScript|escapes the repository"):
        language_import_dependents(
            str(tmp_path), files, {"src/models/user.ts"}, deadline=time.monotonic() + 2,
        )


@pytest.mark.parametrize(("files", "changed_path", "dependent_path"), [
    ({
        "demo/model/User.java": "package demo.model; class User {}\n",
        "demo/api/Service.java": "package demo.api;\nimport demo.model.User;\nclass Service { User user; }\n",
    }, "demo/model/User.java", "demo/api/Service.java"),
    ({
        "demo/model/User.kt": "package demo.model\nclass User\n",
        "demo/api/Service.kt": "package demo.api\nimport demo.model.User\nclass Service(val user: User)\n",
    }, "demo/model/User.kt", "demo/api/Service.kt"),
    ({
        "Demo/Model/User.cs": "namespace Demo.Model; public class User {}\n",
        "Demo/Api/Service.cs": "using Demo.Model; namespace Demo.Api; class Service { User user; }\n",
    }, "Demo/Model/User.cs", "Demo/Api/Service.cs"),
    ({
        "src/Model.php": "<?php class Model {}\n",
        "src/Use.php": "<?php require_once 'Model.php';\n",
    }, "src/Model.php", "src/Use.php"),
    ({
        "src/Model.hpp": "struct Model {};\n",
        "src/Use.cpp": '#include "Model.hpp"\nModel value;\n',
    }, "src/Model.hpp", "src/Use.cpp"),
    ({
        "src/model.h": "struct Model;\n",
        "src/use.c": '#include "model.h"\nstruct Model *value;\n',
    }, "src/model.h", "src/use.c"),
    ({
        "src/model.cjs": "module.exports = {};\n",
        "src/use.cjs": "const model = require('./model.cjs');\n",
    }, "src/model.cjs", "src/use.cjs"),
])
def test_language_import_impact_tracks_supported_local_dependency_families(
    tmp_path: Path, files: dict[str, str], changed_path: str, dependent_path: str, monkeypatch: pytest.MonkeyPatch,
):
    from types import SimpleNamespace

    from local_ai_hub import execution_imports

    # Dependency coverage is independent of the import scan's deadline checks.
    monkeypatch.setattr(execution_imports, "time", SimpleNamespace(monotonic=lambda: 0.0))

    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")

    reverse = execution_imports.language_import_dependents(
        str(tmp_path), files, {changed_path}, deadline=2.0,
    )

    assert reverse[changed_path] == {dependent_path}


def test_language_import_impact_tracks_ruby_require_relative(tmp_path: Path):
    import time

    from local_ai_hub.execution_imports import language_import_dependents

    files = {
        "app.rb": 'require_relative "models/user"\n',
        "Gemfile": 'gem "rails"\n',
        "models/user.rb": "class User; end\n",
    }
    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")

    reverse = language_import_dependents(
        str(tmp_path), files, {"models/user.rb"}, deadline=time.monotonic() + 2,
    )

    assert reverse["models/user.rb"] == {"app.rb"}


def test_language_import_impact_tracks_ruby_lib_require(tmp_path: Path):
    import time

    from local_ai_hub.execution_imports import language_import_dependents

    files = {
        "app.rb": "require 'models/user'\n",
        "lib/models/user.rb": "class User; end\n",
    }
    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")

    reverse = language_import_dependents(
        str(tmp_path), files, {"lib/models/user.rb"}, deadline=time.monotonic() + 2,
    )

    assert reverse["lib/models/user.rb"] == {"app.rb"}


def test_language_import_impact_rejects_dynamic_ruby_require(tmp_path: Path):
    import time

    from local_ai_hub.execution_imports import language_import_dependents

    files = {"app.rb": 'target = "models/user"\nrequire target\n'}
    (tmp_path / "app.rb").write_text(files["app.rb"], encoding="utf-8")

    with pytest.raises(ValueError, match="dynamic Ruby require"):
        language_import_dependents(
            str(tmp_path), files, {"app.rb"}, deadline=time.monotonic() + 2,
        )


@pytest.mark.parametrize("source", ["load feature_path\n", "autoload :User, feature_path\n", "eval(code)\n"])
def test_language_import_impact_rejects_dynamic_ruby_loading_and_evaluation(
    tmp_path: Path, source: str,
):
    import time

    from local_ai_hub.execution_imports import language_import_dependents

    (tmp_path / "app.rb").write_text(source, encoding="utf-8")

    with pytest.raises(ValueError, match="Ruby dynamic loading or evaluation"):
        language_import_dependents(
            str(tmp_path), {"app.rb": source}, {"app.rb"}, deadline=time.monotonic() + 2,
        )


def test_ruby_obligation_context_follows_local_require_relative(tmp_path: Path):
    from local_ai_hub.execution_source_context import criterion_review_paths

    files = {
        ".ruby-version": "3.3.0\n",
        "Gemfile": 'source "https://rubygems.org"\n',
        "Gemfile.lock": "GEM\n  specs:\n",
        "Rakefile": "task :test\n",
        "app.rb": 'require_relative "models/user"\n',
        "demo.gemspec": 'Gem::Specification.new { |spec| spec.name = "demo" }\n',
        "models/user.rb": "class User; end\n",
    }
    for path, source in files.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(source, encoding="utf-8")
    config = {
        "inventory": {
            "scope": "repository", "resources": sorted(files),
            "checks": [{"name": "review", "evidence_type": "source_review"}],
            "include_language_imports": True,
        },
        "units": {"review: models/user.rb": {"depends_on": []}},
    }

    config["inventory"]["resources"] = sorted(files)
    assert criterion_review_paths(config, "review: models/user.rb", str(tmp_path)) == sorted(files)


def test_source_review_scope_uses_exact_obligation_dependencies_and_local_links(tmp_path: Path):
    from local_ai_hub.execution_source_context import criterion_input_sha256, criterion_review_paths

    (tmp_path / "a.md").write_text("source\n", encoding="utf-8")
    (tmp_path / "b.md").write_text("[related](a.md)\n", encoding="utf-8")
    (tmp_path / "c.md").write_text("independent\n", encoding="utf-8")
    config = {
        "inventory": {
            "scope": "repository", "resources": ["a.md", "b.md", "c.md"],
            "checks": [{"name": "review", "evidence_type": "source_review"}],
        },
        "units": {"review: b.md": {"depends_on": ["review: a.md"]}},
    }

    paths = criterion_review_paths(config, "review: b.md", str(tmp_path))

    assert paths == ["a.md", "b.md"]
    assert criterion_input_sha256(str(tmp_path), paths) == {
        path: __import__("hashlib").sha256((tmp_path / path).read_bytes()).hexdigest()
        for path in paths
    }


def test_source_review_scope_includes_transitive_importers(tmp_path: Path):
    from local_ai_hub.execution_source_context import criterion_review_paths

    (tmp_path / "core.ts").write_text("export const core = 1;\n", encoding="utf-8")
    (tmp_path / "middle.ts").write_text('import { core } from "./core"; void core;\n', encoding="utf-8")
    (tmp_path / "app.ts").write_text('import "./middle";\n', encoding="utf-8")
    config = {
        "inventory": {
            "scope": "repository", "resources": ["core.ts", "middle.ts", "app.ts"],
            "include_language_imports": True, "checks": [{"name": "review", "evidence_type": "source_review"}],
        },
    }

    assert criterion_review_paths(config, "review: core.ts", str(tmp_path)) == [
        "app.ts", "core.ts", "middle.ts",
    ]


def test_python_source_review_scope_includes_transitive_importers(tmp_path: Path):
    from local_ai_hub.execution_source_context import criterion_review_paths

    (tmp_path / "core.py").write_text("core = 1\n", encoding="utf-8")
    (tmp_path / "middle.py").write_text("from core import core\n", encoding="utf-8")
    (tmp_path / "app.py").write_text("import middle\n", encoding="utf-8")
    config = {
        "inventory": {
            "scope": "repository", "resources": ["core.py", "middle.py", "app.py"],
            "include_python_imports": True, "checks": [{"name": "review", "evidence_type": "source_review"}],
        },
    }

    assert criterion_review_paths(config, "review: core.py", str(tmp_path)) == [
        "app.py", "core.py", "middle.py",
    ]


def test_unresolved_language_imports_require_full_repository_scope(tmp_path: Path):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Fixture")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.ts").write_text('import("./" + moduleName);\n', encoding="utf-8")
    (tmp_path / "README.md").write_text("scope marker\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "fixture")
    base_revision = git("rev-parse", "HEAD")
    (tmp_path / "README.md").write_text("changed scope marker\n", encoding="utf-8")
    raw = {"goal": "review", "slo_profile": {"verified_execution": {
        "version": 1,
        "inventory": {
            "scope": "changes", "base_revision": base_revision,
            "include_language_imports": True, "checks": [{"name": "review", "evidence_type": "source_review"}],
        },
    }}}
    contract = GoalContract.from_dict(compile_repository_contract(raw, str(tmp_path)))
    inventory = contract.slo_profile["verified_execution"]["inventory"]
    assert inventory["resources"] == ["README.md", "src/app.ts"]
    assert inventory["language_import_impact"] == {"status": "conservative_full_repository"}


def test_dynamic_python_import_requires_full_repository_scope(tmp_path: Path):
    import subprocess

    def git(*args):
        return subprocess.check_output(["git", "-C", str(tmp_path), *args], text=True).strip()

    git("init")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "user.name", "Fixture")
    (tmp_path / "app.py").write_text(
        "import importlib\nmodule = importlib.import_module(plugin_name)\n", encoding="utf-8",
    )
    (tmp_path / "README.md").write_text("scope marker\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "fixture")
    base_revision = git("rev-parse", "HEAD")
    (tmp_path / "README.md").write_text("changed scope marker\n", encoding="utf-8")
    raw = {"goal": "review", "slo_profile": {"verified_execution": {
        "version": 1,
        "inventory": {
            "scope": "changes", "base_revision": base_revision,
            "include_python_imports": True, "checks": [{"name": "review", "evidence_type": "source_review"}],
        },
    }}}
    contract = GoalContract.from_dict(compile_repository_contract(raw, str(tmp_path)))
    inventory = contract.slo_profile["verified_execution"]["inventory"]
    assert inventory["resources"] == ["README.md", "app.py"]
    assert inventory["python_import_impact"] == {"status": "conservative_full_repository"}
