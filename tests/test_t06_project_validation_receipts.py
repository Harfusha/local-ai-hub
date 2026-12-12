from __future__ import annotations

import hashlib
import json
import sys
import subprocess
from pathlib import Path

import pytest

from agent_fixture_support import bootstrap_project
project_config = pytest.importorskip("local_ai_hub.project_config")
from local_ai_hub.agent_identity import ScopeContext
from local_ai_hub.agent_tasks import GoalContract
from local_ai_hub.app import LocalAIApp
from local_ai_hub import repo_state
from local_ai_hub.verification_rules import project_command_environment_sha256


def _write_project(tmp_path: Path) -> tuple[LocalAIApp, Path, str]:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "empty_tests").mkdir()
    (repo / "lint_target.py").write_text("value = 1\n", encoding="utf-8")
    (repo / "tests" / "test_smoke.py").write_text("def test_smoke():\n    assert 1 == 1\n", encoding="utf-8")
    token = "private-project-command-value"
    exe = json.dumps(sys.executable)
    (repo / ".local-ai.toml").write_text(
        f"[commands.test]\nargv = [{exe}, \"-B\", \"-m\", \"pytest\", \"-q\", \"-p\", \"no:cacheprovider\"]\n"
        "[commands.test.env]\nT06_PRIVATE = \"${T06_PRIVATE}\"\n"
        f"[commands.lint]\nargv = [{exe}, \"-m\", \"pyflakes\", \"lint_target.py\"]\n"
        "[commands.lint.env]\nT06_PRIVATE = \"${T06_PRIVATE}\"\n"
        f"[commands.empty_test]\nargv = [{exe}, \"-m\", \"pytest\", \"-q\", \"empty_tests\"]\n"
        '[commands.badlint]\nargv = ["echo", "lint"]\n'
        '[verification_rules]\nrequired_commands = ["test", "lint"]\n',
        encoding="utf-8",
    )
    state_dir = tmp_path / "state"
    config_path = tmp_path / "hub.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n\n'
        f'[server]\nbind = "127.0.0.1"\nport = 11498\nstate_dir = "{state_dir.as_posix()}"\n'
        "\n[agent_state]\nenabled = true\n",
        encoding="utf-8",
    )
    app = LocalAIApp(str(config_path))
    task_id = "t06-project-validation"
    project_id = bootstrap_project(repo)
    app.agent_tasks.create(
        GoalContract(
            goal="validate project",
            acceptance_criteria=("test", "lint"),
            slo_profile={"verified_execution": {"version": 1, "units": {
                "test": {"evidence_type": "test"},
                "lint": {"evidence_type": "source_review"},
            }}},
        ),
        ScopeContext(task_id=task_id, repository_id=project_id),
        task_id=task_id,
        actor="agent",
        repo_root=str(repo),
    )
    return app, repo, task_id


def _proof(app: LocalAIApp, result: dict) -> dict:
    artifact = app.artifacts.get(
        result["verification_evidence_id"], max_chars=50_000
    )
    assert artifact["success"] is True, artifact
    return json.loads(artifact["text"])


def test_structured_project_validation_binds_args_and_private_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("T06_PRIVATE", "private-project-command-value")
    app, repo, task_id = _write_project(tmp_path)
    try:
        context = project_config.resolve_project_context(repo, app.config["server"]["state_dir"])
        positive = app.commands.run_project_command(
            "test", str(repo), task_id=task_id, criterion="test",
            args=["tests/test_smoke.py"], force=True,
        )
        assert positive["success"] is True, positive
        repository_state = positive["repo_state"]
        assert not repository_state.get("stale") and not repository_state.get("degraded"), repository_state
        assert positive.get("verification_receipt"), positive
        typed_receipt = positive["verification_receipt"]
        assert typed_receipt["owner"] == "agent"
        assert typed_receipt["mutation_generation"] == 0
        assert typed_receipt["evidence_type"] == "test"
        assert typed_receipt["repository_revision"] == positive["repository_revision"]
        from local_ai_hub.agent_verification import VerificationReceipt
        app.agent_verification.record(VerificationReceipt.from_dict(typed_receipt))
        proof = _proof(app, positive)
        assert proof["project_alias"] == "test"
        assert proof["project_config_digest"] == context.config_digest
        assert proof["command_classification"] == "test"
        assert len(proof["command_sha256"]) == 64
        assert all(character in "0123456789abcdef" for character in proof["command_sha256"])
        assert proof["project_environment_sha256"] == hashlib.sha256(
            json.dumps(
                {"T06_PRIVATE": "private-project-command-value"},
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        assert proof["configured_command_sha256"]
        assert proof["caller_arguments_sha256"] == hashlib.sha256(
            json.dumps(["tests/test_smoke.py"], separators=(",", ":")).encode()
        ).hexdigest()
        assert "private-project-command-value" not in json.dumps(proof)
        binding = {
            key: proof[key]
            for key in (
                "project_alias", "project_config_digest", "configured_command_sha256",
                "caller_arguments_sha256", "command_sha256", "project_environment_sha256",
            )
        }
        assert proof["project_execution_binding_sha256"] == hashlib.sha256(
            json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        project_context = project_config.resolve_project_context(
            repo, app.config["server"]["state_dir"]
        )
        configured_result = app.agent_verification.completion(
            task_id,
            current_revision=positive["repository_revision"],
            current_mutation_generation=0,
            verification_rules=project_context.settings.verification_rules,
            configured_criteria=tuple(project_context.settings.commands),
            configured_commands=project_context.settings.commands,
            project_config_digest=project_context.config_digest,
            configured_environment_sha256={
                name: project_command_environment_sha256(project_context.settings, name)
                for name in project_context.settings.commands
            },
            project_root=repo,
        )
        assert "test" in configured_result.satisfied_criteria, configured_result
        assert "lint" in configured_result.unsatisfied_criteria, configured_result

        help_result = app.commands.run_project_command(
            "test", str(repo), task_id=task_id, criterion="test",
            args=["--help"], force=True,
        )
        assert help_result["success"] is True, help_result
        assert "verification_receipt" not in help_result

        version_result = app.commands.run_project_command(
            "test", str(repo), task_id=task_id, criterion="test",
            args=["-V"], force=True,
        )
        assert version_result["success"] is True, version_result
        assert "verification_receipt" not in version_result

        collect_only = app.commands.run_project_command(
            "test", str(repo), task_id=task_id, criterion="test",
            args=["-o", "addopts=--collect-only", "tests/test_smoke.py"], force=True,
        )
        assert collect_only["success"] is True, collect_only
        assert "test_smoke.py::test_smoke" in collect_only.get("stdout", "")
        assert "verification_receipt" not in collect_only

        verbose = app.commands.run_project_command(
            "test", str(repo), task_id=task_id, criterion="test",
            args=["-v", "tests/test_smoke.py"], force=True,
        )
        assert verbose["success"] is True, verbose
        assert verbose.get("verification_receipt"), verbose
        verbose_proof = _proof(app, verbose)
        assert verbose_proof["caller_arguments_sha256"] == hashlib.sha256(
            json.dumps(["-v", "tests/test_smoke.py"], separators=(",", ":")).encode()
        ).hexdigest()

        empty_suite = app.commands.run_project_command(
            "empty_test", str(repo), task_id=task_id, criterion="empty_test", force=True,
        )
        assert empty_suite["success"] is False, empty_suite
        assert empty_suite["exit_code"] == 5
        assert "verification_receipt" not in empty_suite

        generic_command = f'"{sys.executable}" -m pytest -q tests/test_smoke.py'
        generic = app.commands.run(
            generic_command,
            str(repo), task_id=task_id, criterion="generic_test", force=True,
        )
        assert generic["success"] is True, generic
        assert "verification_receipt" not in generic

        fake_test = app.commands.run(
            f'"{sys.executable}" -c "print(\'pytest\')"',
            str(repo), task_id=task_id, criterion="test", force=True,
        )
        assert fake_test["success"] is True, fake_test
        assert "verification_receipt" not in fake_test

        bad_lint = app.commands.run_project_command(
            "badlint", str(repo), task_id=task_id, criterion="badlint", force=True,
        )
        assert "verification_receipt" not in bad_lint

        lint = app.commands.run_project_command(
            "lint", str(repo), task_id=task_id, criterion="lint", force=True,
        )
        assert lint["success"] is True, lint
        lint_proof = _proof(app, lint)
        assert lint_proof["command_classification"] == "source_review"
        assert lint_proof["project_alias"] == "lint"
        completion = app.agent_verification.completion(
            task_id,
            current_revision=lint["repository_revision"],
            current_mutation_generation=0,
            verification_rules=project_context.settings.verification_rules,
            configured_criteria=tuple(project_context.settings.commands),
            configured_commands=project_context.settings.commands,
            project_config_digest=project_context.config_digest,
            configured_environment_sha256={
                name: project_command_environment_sha256(project_context.settings, name)
                for name in project_context.settings.commands
            },
            project_root=repo,
        )
        assert completion.complete is True, completion
    finally:
        app.close()


def test_generic_test_receipt_cannot_satisfy_configured_alias_rule(
    tmp_path: Path,
) -> None:
    app, repo, task_id = _write_project(tmp_path)
    try:
        config_path = repo / ".local-ai.toml"
        config_path.write_text(
            config_path.read_text(encoding="utf-8").replace(
                'required_commands = ["test", "lint"]', 'test = ["test"]'
            ),
            encoding="utf-8",
        )
        generic = app.commands.run(
            f'"{sys.executable}" -m pytest -q tests/test_smoke.py',
            str(repo), task_id=task_id, criterion="test", force=True,
        )
        assert generic["success"] is True, generic
        assert "verification_receipt" not in generic
    finally:
        app.close()


@pytest.mark.parametrize("force", [False, True])
def test_new_command_receipt_refreshes_cached_source_identity_and_detects_later_edits(
    tmp_path: Path, force: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("T06_PRIVATE", "private-project-command-value")
    app, repo, task_id = _write_project(tmp_path)
    try:
        baseline = app.repo_state.fingerprint(str(repo), force=True)["fingerprint"]
        source = repo / "tests" / "test_smoke.py"
        source.write_text("def test_smoke():\n    assert 2 + 2 == 4\n", encoding="utf-8")
        # The proof boundary must refresh independently of the ordinary cache TTL.
        assert app.repo_state.fingerprint(str(repo))["fingerprint"] == baseline
        result = app.commands.run_project_command(
            "test", str(repo), task_id=task_id, criterion="test",
            args=["tests/test_smoke.py"], force=force,
        )
        assert result["success"] is True, result
        receipt = result["verification_receipt"]
        current = app.repo_state.fingerprint(str(repo), force=True)["fingerprint"]
        assert receipt["repository_revision"] == current
        assert current != baseline
        assert _proof(app, result)["repository_revision"] == current
        record = app.commands.get_command_execution_record(
            receipt["command_id"], task_id=task_id, repository_root=str(repo),
        )
        assert record is not None and record["repository_revision"] == current

        context = project_config.resolve_project_context(repo, app.config["server"]["state_dir"])

        def completion(revision: str):
            return app.agent_verification.completion(
                task_id, current_revision=revision, current_mutation_generation=0,
                verification_rules=context.settings.verification_rules,
                configured_criteria=tuple(context.settings.commands),
                configured_commands=context.settings.commands,
                project_config_digest=context.config_digest,
                configured_environment_sha256={
                    name: project_command_environment_sha256(context.settings, name)
                    for name in context.settings.commands
                },
                project_root=repo,
            )

        valid = completion(current)
        assert "test" in valid.satisfied_criteria, valid
        source.write_text("def test_smoke():\n    assert 2 + 2 == 5\n", encoding="utf-8")
        changed = app.repo_state.fingerprint(str(repo), force=True)["fingerprint"]
        assert changed != current
        stale = completion(changed)
        assert "test" in stale.stale_criteria, stale
        assert "test" not in stale.satisfied_criteria
        assert stale.complete is False
    finally:
        app.close()


def test_command_verification_opt_out_does_not_mint_generic_receipt(tmp_path: Path) -> None:
    app, repo, task_id = _write_project(tmp_path)
    try:
        result = app.commands.run(
            f'"{sys.executable}" -B -m pytest -q -p no:cacheprovider tests/test_smoke.py',
            str(repo), task_id=task_id, criterion="test", force=True,
            record_verification=False,
        )
        assert result["success"] is True, result
        assert "verification_receipt" not in result
        assert "verification_evidence_id" not in result
        assert app.commands.get_command_execution_record(
            result["execution_id"], task_id=task_id, repository_root=str(repo),
        ) is None
    finally:
        app.close()


def test_command_timeout_does_not_mint_receipt_for_stale_source(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("T06_PRIVATE", "private-project-command-value")
    app, repo, task_id = _write_project(tmp_path)
    try:
        app.repo_state.fingerprint(str(repo), force=True)
        source = repo / "tests" / "test_smoke.py"
        source.write_text("def test_smoke():\n    assert 2 + 2 == 4\n", encoding="utf-8")

        original_run_git = repo_state.RepoStateTracker._run_git
        timed_out_roots: list[str] = []

        def timeout_git_status(root, *args, **kwargs):
            if str(root).casefold() == str(repo).casefold() and args and args[0] == "status":
                timed_out_roots.append(str(root))
                raise subprocess.TimeoutExpired(["git", *args], timeout=1)
            return original_run_git(root, *args, **kwargs)

        monkeypatch.setattr(
            repo_state.RepoStateTracker, "_run_git", staticmethod(timeout_git_status),
        )
        result = app.commands.run_project_command(
            "test", str(repo), task_id=task_id, criterion="test",
            args=["tests/test_smoke.py"], force=True,
        )

        assert result["success"] is True, result
        assert timed_out_roots == [str(repo)]
        assert result["repo_state"]["stale"] is True
        assert result["repo_state"]["degraded_reason"] == "git status timed out"
        assert "verification_receipt" not in result, result
        assert "verification_evidence_id" not in result, result
        assert app.commands.get_command_execution_record(
            result["execution_id"], task_id=task_id, repository_root=str(repo),
        ) is None
    finally:
        app.close()
