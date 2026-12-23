import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_management import manage_repository_knowledge

PROJECT = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"


@pytest.fixture
def project(tmp_path):
    if not shutil.which("git"):
        pytest.skip("Git unavailable")
    root = tmp_path / "project"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    store = RepoKnowledgeStore(root)
    store.bootstrap(PROJECT, mode="shared", owner="operator",
                    idempotency_key="bootstrap", authorize_write=lambda: True)
    return root, root / ".local-ai-hub/.gitattributes"


def manage(root, action, authorized=True, **fields):
    return manage_repository_knowledge(
        {}, {"action": action, "root": str(root), **fields},
        authorize_operator_write=lambda: authorized,
    )


@pytest.mark.parametrize("existing", [None, b"*.txt -text"])
def test_preview_apply_and_replay_preserve_existing_attributes(project, existing):
    root, attributes = project
    if existing is None:
        attributes.unlink()
    else:
        attributes.write_bytes(existing)
    preview = manage(root, "preview_portability")
    assert preview["status"] == "review_required"
    request = dict(expected_revision=preview["attribute_revision"], preview_digest=preview["preview_digest"],
                   operation_id="portable", apply=True)
    assert manage(root, "save_portability", authorized=False, **request)["status_code"] == 403
    assert (attributes.read_bytes() if attributes.exists() else None) == existing
    result = manage(root, "save_portability", **request)
    assert result["success"], result
    assert attributes.read_bytes().startswith(existing or b"")
    assert manage(root, "save_portability", **request) == result
    assert manage(root, "preview_portability")["status"] == "already_portable"


def test_changed_attributes_or_preview_cannot_be_applied(project):
    root, attributes = project
    attributes.write_bytes(b"*.txt -text\n")
    preview = manage(root, "preview_portability")
    request = dict(expected_revision=preview["attribute_revision"], preview_digest=preview["preview_digest"],
                   operation_id="portable", apply=True)
    attributes.write_bytes(b"*.md -text\n")
    assert not manage(root, "save_portability", **request)["success"]
    assert attributes.read_bytes() == b"*.md -text\n"
    preview = manage(root, "preview_portability")
    request.update(expected_revision=preview["attribute_revision"], preview_digest="0" * 64)
    assert not manage(root, "save_portability", **request)["success"]
    assert attributes.read_bytes() == b"*.md -text\n"


def test_checkout_filters_are_rejected_without_writing(project):
    root, attributes = project
    attributes.write_bytes(b"*.json filter=custom\n")
    result = manage(root, "preview_portability")
    assert not result["success"]
    assert attributes.read_bytes() == b"*.json filter=custom\n"


def test_interrupted_attribute_migration_recovers_only_reviewed_candidate(project, monkeypatch):
    from local_ai_hub.repo_plan.storage import RepoPlanStorage

    root, attributes = project
    attributes.write_bytes(b"*.txt -text\n")
    preview = manage(root, "preview_portability")
    request = dict(expected_revision=preview["attribute_revision"], preview_digest=preview["preview_digest"],
                   operation_id="portable", apply=True)
    original = RepoPlanStorage._atomic_write_bytes

    def fail_attributes(self, path, data):
        if path.name == ".gitattributes":
            raise OSError("interrupted")
        return original(self, path, data)

    with monkeypatch.context() as patch:
        patch.setattr(RepoPlanStorage, "_atomic_write_bytes", fail_attributes)
        assert not manage(root, "save_portability", **request)["success"]
    store = RepoKnowledgeStore(root)
    outcomes = store.storage.recover_pending_intents(
        only_key="portable", resume_unapplied=True, lease_check_fn=lambda: True,
    )
    assert any(row["status"] == "completed" for row in outcomes)
    assert attributes.read_bytes().startswith(b"*.txt -text\n")
    assert manage(root, "save_portability", **request)["success"]


def test_cli_preview_and_apply(project):
    root, attributes = project
    attributes.write_bytes(b"*.txt -text\n")
    cli = Path(__file__).resolve().parents[1] / "tools/hubctl.py"

    def run(*args):
        return subprocess.run([sys.executable, "-B", str(cli), "knowledge", *args, "--root", str(root)],
                              capture_output=True, text=True, timeout=30)

    preview = run("portability-preview")
    assert preview.returncode == 0, preview.stderr
    data = json.loads(preview.stdout)
    assert run("portability-apply").returncode != 0
    result = run("portability-apply", "--apply", "--expected-revision", data["attribute_revision"],
                 "--preview-digest", data["preview_digest"], "--operation-id", "cli-portable")
    assert result.returncode == 0, result.stderr or result.stdout
    assert json.loads(result.stdout)["success"]
    assert attributes.read_bytes().startswith(b"*.txt -text\n")
