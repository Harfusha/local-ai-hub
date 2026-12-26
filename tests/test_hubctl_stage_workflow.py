import json
import os
import subprocess
import sys
from pathlib import Path

from local_ai_hub.config import load_config
from local_ai_hub.deterministic import DeterministicEngine


def test_hubctl_stage_preview_and_apply_in_temporary_repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    empty_git_config = tmp_path / "empty-git-config"
    empty_git_config.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_git_config))

    def git(*args):
        return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True,
                              text=True, timeout=30).stdout.strip()

    git("init", "-b", "master")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "commit.gpgsign", "false")
    check_argv = [sys.executable, "-c", "from pathlib import Path; assert Path('a.txt').read_text() == 'updated\\n'"]
    (root / ".local-ai.toml").write_text(
        "[commands.check]\nargv = " + json.dumps(check_argv) + '\n[verification_rules]\ngit_commit = ["check"]\n',
        encoding="utf-8",
    )
    (root / "a.txt").write_text("old\n", encoding="utf-8")
    git("add", "a.txt", ".local-ai.toml")
    git("commit", "-m", "base")
    (root / "a.txt").write_text("updated\n", encoding="utf-8")
    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '[local_ai_hub]\nconfig_schema_version=1\n[server]\n'
        f'state_dir="{(tmp_path / "state").as_posix()}"\n'
        f'[security]\nallowed_roots=["{root.as_posix()}"]\n', encoding="utf-8",
    )
    config = load_config(str(config_path))
    summary = DeterministicEngine(config).split_changes(str(root), None)
    assert summary["success"] is True, summary
    revision = summary["observed_change_set_id"]
    cli = Path(__file__).resolve().parents[1] / "tools" / "hubctl.py"

    def command(*args, expect_success=True):
        result = subprocess.run(
            [sys.executable, "-B", str(cli), "--config", str(config_path), "changes", *args,
             "--root", str(root), "--expected-revision", revision, "--changed-path", "a.txt"],
            capture_output=True, text=True, timeout=120, env=os.environ.copy(),
        )
        assert (result.returncode == 0) is expect_success, (result.stdout, result.stderr)
        return json.loads(result.stdout)

    preview = command("stage-preview")
    assert preview["success"] and not preview["applied"]
    assert git("diff", "--cached", "--name-only") == ""
    applied = command("stage-apply", "--expected-tree", preview["prospective_tree_oid"], "--apply")
    assert applied["success"] and applied["applied"]
    assert git("diff", "--cached", "--name-only") == "a.txt"
    assert git("write-tree") == preview["prospective_tree_oid"]

    revision = DeterministicEngine(config).split_changes(str(root), None)["observed_change_set_id"]
    sequence_file = tmp_path / "sequence.json"
    sequence_file.write_text(json.dumps([{"paths": ["a.txt"], "message": "test: update fixture"}]), encoding="utf-8")
    tree = preview["prospective_tree_oid"]
    sequence = command("sequence-preview", "--expected-tree", tree, "--record-file", str(sequence_file))
    assert sequence["success"] and sequence["preview_digest"]
    parent = git("rev-parse", "HEAD")
    manifest = tmp_path / "verification.json"
    manifest.write_text(json.dumps({"commands": [check_argv]}), encoding="utf-8")
    wrong_manifest = tmp_path / "wrong-verification.json"
    wrong_manifest.write_text(json.dumps({"commands": [[sys.executable, "-c", "assert True"]]}), encoding="utf-8")
    apply_args = ("--expected-tree", tree, "--record-file", str(sequence_file),
                  "--preview-digest", sequence["preview_digest"], "--verification-file", str(manifest), "--apply")
    wrong = command("sequence-verify", "--expected-tree", tree, "--record-file", str(sequence_file),
                    "--verification-file", str(wrong_manifest), expect_success=False)
    assert wrong["success"] is False and "policy" in wrong["error"].lower()
    denied = command("sequence-apply", *apply_args, expect_success=False)
    assert denied["success"] is False and "verification" in denied["error"].lower()
    assert git("rev-parse", "HEAD") == parent
    verified = command("sequence-verify", "--expected-tree", tree, "--record-file", str(sequence_file),
                       "--verification-file", str(manifest))
    assert verified["success"] and verified["executed_step_count"] == 1
    assert verified["verified_steps"][0]["receipt_id"]
    committed = command("sequence-apply", *apply_args)
    assert committed["success"]
    assert committed["tree_check_receipt_ids"]
    assert git("rev-parse", "HEAD") != parent
    assert git("rev-parse", "HEAD^{tree}") == tree
    assert git("status", "--porcelain") == ""
