"""Opt-in desktop integration checks. All writes stay in a disposable Hub."""

from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import threading

import pytest

from tools import desktop, desktop_smoke


@pytest.mark.skipif(os.environ.get("HUB_DESKTOP_LOGIC_E2E") != "1", reason="requires cached embeddings")
@pytest.mark.parametrize("skip_rag", [pytest.param(False, id="with-rag"), pytest.param(True, id="without-rag")])
def test_refresh_business_logic_persists_changed_rule(tmp_path, monkeypatch, skip_rag):
    from local_ai_hub import http_server
    from tools import desktop_smoke_health

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    root = tmp_path / "pricing"
    root.mkdir()
    if skip_rag:
        (root / ".local-ai.toml").write_text('skip_phases = ["rag"]\n', encoding="utf-8")
    source = root / "pricing.py"

    def change(rule):
        source.write_text(
            f'def {rule}(amount):\n    """Customers must pay the {rule} if amount exceeds 100."""\n'
            '    return amount > 100\n', encoding="utf-8",
        )

    # Use one real project instead of the ten paused navigation fixtures.
    monkeypatch.setattr(desktop_smoke_health, "seed_projects", lambda *_: {})
    configure = desktop_smoke_health.enable_isolated_project_registration
    monkeypatch.setattr(
        desktop_smoke_health, "enable_isolated_project_registration",
        lambda text: configure(text).replace(
            "[preprocessing]", "[preprocessing]\nfs_watcher_enabled=false\npoll_seconds=0.2",
        ),
    )
    with desktop_smoke.isolated_hub(tmp_path, projects=True) as (config, *_):
        client = desktop.HubControl(str(config))
        pre = http_server.APP.preprocessor
        key = pre._root(str(root))
        complete = threading.Event()
        save = pre._set_project

        def observe(path, **values):
            save(path, **values)
            if path == key and (values.get("phase") == "complete" or values.get("status") == "error"):
                complete.set()

        monkeypatch.setattr(pre, "_set_project", observe)

        def finished():
            assert complete.wait(120), pre._project_row(key)["last_error"]
            with pre._project_step_lock(key), closing(pre._connect()) as con:
                complete.clear()
                row = pre._project_row(key)
                assert row["phase"] == row["status"] == "complete", row["last_error"]
                card = con.execute(
                    "SELECT updated_at,card_json FROM project_cards WHERE root=?", (key,),
                ).fetchone()
                assert not json.loads(card["card_json"]).get("synthesis_pending")
                return row["last_complete_at"], card["updated_at"], card["card_json"]

        def run(name, confirmed=False, **fields):
            args = dict(name=name, root=str(root), fields=fields, confirmed=confirmed)
            result = desktop.dispatch(client, dict(op="operator_run", args=args))
            assert result["success"], result
            return result

        change("surcharge_alpha")
        assert pre.register(str(root), source="desktop-smoke")["success"]
        pre.ensure_running()
        assert "surcharge_alpha" in finished()[2]
        change("surcharge_beta")
        assert pre.notify_path_changed(str(source), root_hint=key)
        before = finished()
        assert "surcharge_beta" in before[2]
        assert run("Refresh project business logic", confirmed=True)["queued"]
        after = finished()
        assert after[0] > before[0] and after[1] > before[1]
        draft = run("Knowledge query", query="business logic", limit="8")["business_logic_draft"]
        for data in (after[2], json.dumps(draft["evidence"])):
            assert "surcharge_beta" in data and "surcharge_alpha" not in data


@pytest.mark.skipif(os.environ.get("HUB_DESKTOP_ISOLATED_E2E") != "1", reason="starts isolated Hub")
def test_desktop_confirmed_changes_round_trip(tmp_path, monkeypatch):
    for key in ("TMP", "TEMP", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(key, str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    with desktop_smoke.isolated_hub(tmp_path, projects=True, health=True) as (config, _, _, _):
        client = desktop.HubControl(str(config))
        root = tmp_path / "projects" / "alpha" / "Shared"
        assert root.is_dir() and tmp_path in root.resolve().parents

        def send(op, **args):
            result = desktop.dispatch(client, {"op": op, "args": args})
            assert result["success"] is True, result.get("error")
            return result

        def git(*args):
            return subprocess.run(
                ["git", "-C", str(root), *args], check=True, text=True, capture_output=True,
            ).stdout.strip()

        git("init", "-b", "master")
        git("config", "user.name", "Desktop fixture")
        git("config", "user.email", "fixture@example.invalid")
        for value in ("first", "second"):
            (root / "fixture.txt").write_text(value, encoding="utf-8")
            git("add", "--", "fixture.txt")
            assert git("diff", "--cached", "--name-only") == "fixture.txt"
            assert (root / "fixture.txt").stat().st_size < 100
            git("commit", "-m", value)

        from local_ai_hub.change_commit_journal import CommitJournal

        head = git("rev-parse", "HEAD")
        operation = "b" * 32
        CommitJournal(tmp_path / "state").prepare(
            root=str(root), branch="refs/heads/master", parent=git("rev-parse", "HEAD^"),
            tree=git("rev-parse", "HEAD^{tree}"), candidate=head, operation_id=operation,
        )
        args = {"root": str(root), "operation_id": operation}
        inspected = send("change_transaction", action="commit-inspect", **args)
        assert inspected["id"] == operation and inspected["recovery_status"] == "candidate_is_branch_tip"
        receipt = send("change_transaction", action="commit-reconcile", confirmed=True, **args)
        assert receipt["journal_reconciled"] and git("rev-parse", "HEAD") == head

        lease = desktop.checked_post(client, "/api/coord/worktree_lease", {"root": str(root)})
        path = Path(lease["worktree_path"]).resolve(strict=True)
        assert tmp_path in path.parents and path != root
        receipt = send("worktree_release", root=str(root), id=str(path),
                       worktree_id=lease["worktree_id"], confirmed=True)
        assert receipt["worktree_removed"] and not path.exists()

        from local_ai_hub.app import LocalAIApp

        settings = client.read("Settings")
        for mode in ("off", "minimal", "full"):
            result = send("telemetry", mode=mode, confirmed=True,
                          expected_revision=settings["settings_provenance"]["revision"])
            settings = client.read("Settings")
            assert result["restart_required"] == (settings["config"]["telemetry"]["mode"] != mode)
            assert result["applied_live"] != result["restart_required"]
            reloaded = LocalAIApp(str(config))
            try:
                assert reloaded.telemetry.mode == mode
            finally:
                reloaded.close()
