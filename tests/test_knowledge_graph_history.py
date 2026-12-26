import hashlib
import json
import subprocess
from types import SimpleNamespace

from local_ai_hub import knowledge_graph_history
from local_ai_hub.repo_knowledge import RepoKnowledgeStore, query_repository_knowledge


def test_graph_history_reconstructs_removed_relations(tmp_path):
    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True,
                              text=True).stdout.strip()

    git("init", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    (tmp_path / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    folder = tmp_path / ".local-ai-hub"
    folder.mkdir()
    (folder / "project.json").write_text(json.dumps({"schema_version": 1, "project_id": project, "mode": "shared"}), encoding="utf-8")
    (tmp_path / "order.py").write_bytes(b"paid = True\n")
    digest = hashlib.sha256((tmp_path / "order.py").read_bytes()).hexdigest()
    store = RepoKnowledgeStore(tmp_path)

    def rule(name, relations):
        return {"schema_version": 1, "project_id": project, "kind": "business_rule", "id": name,
                "payload": {"title": name, "statement": "Order payment", "layer": "intended"},
                "provenance": {"origin_kind": "manual"}, "relations": relations,
                "evidence": [{"schema_version": 1, "path": "order.py", "content_digest": digest,
                              "start_line": 1, "end_line": 1}]}

    def save(record, expected="", key=None):
        assert store.save(record, expected_revision=expected, owner="operator", idempotency_key=key or record["id"],
                          authorize_write=lambda: True)["success"]

    save(rule("refund", []))
    save(rule("paid", [{"type": "depends_on", "target_kind": "business_rule", "target_id": "refund"}]))
    git("add", ".local-ai-hub/project.json", ".local-ai-hub/knowledge")
    git("commit", "-m", "Declare graph")
    initial = git("rev-parse", "HEAD")
    store = RepoKnowledgeStore(tmp_path)
    revision = store.get("business_rule", "paid")["revision"]
    save(rule("paid", []), revision, "remove-edge")
    git("add", ".local-ai-hub/knowledge")
    git("commit", "-m", "Remove edge")

    result = query_repository_knowledge({}, {"root": str(tmp_path), "query": "graph-history: business_rule/paid", "limit": 4})
    assert result["success"]
    history = result["graph_history"]
    assert history["status"] == "available"
    assert history["snapshots"][0]["graph"]["edges"] == []
    assert history["snapshots"][1]["commit"] == initial
    assert history["snapshots"][1]["graph"]["edges"][0]["target"]["id"] == "refund"
    assert query_repository_knowledge({}, {"root": str(tmp_path), "query": "graph-history: invalid"})["status_code"] == 400
    git("rm", ".local-ai-hub/knowledge/rules/paid.json")
    git("commit", "-m", "Delete root")
    deleted = query_repository_knowledge({}, {"root": str(tmp_path), "query": "graph-history: business_rule/paid@main"})
    assert deleted["graph_history"]["status"] == "available"
    assert deleted["graph_history"]["snapshots"][0]["graph"]["root_found"] is False
    assert deleted["graph_history"]["snapshots"][2]["graph"]["edges"][0]["target"]["id"] == "refund"
    for mode in ("review_only", "read_only"):
        (folder / "project.json").write_text(json.dumps({"schema_version": 1, "project_id": project, "mode": mode}), encoding="utf-8")
        git("add", ".local-ai-hub/project.json")
        git("commit", "-m", mode)
    first = query_repository_knowledge({}, {"root": str(tmp_path), "query": "graph-history: business_rule/paid"})["graph_history"]
    assert first["truncated"] and first["next_cursor"] == initial
    second = query_repository_knowledge({}, {"root": str(tmp_path), "query": "graph-history: business_rule/paid~" + first["next_cursor"]})["graph_history"]
    assert second["status"] == "available" and not second["truncated"]
    assert second["snapshots"][0]["commit"] == initial


def test_graph_history_rejects_truncated_git_inventory(tmp_path, monkeypatch):
    calls = []
    commit = "a" * 40

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        command = argv[3:]
        if command[:2] == ["rev-parse", "--show-toplevel"]:
            return SimpleNamespace(stdout=(str(tmp_path) + "\n").encode(), stdout_truncated=False)
        if command and command[0] == "rev-parse":
            return SimpleNamespace(stdout=(commit + "\n").encode(), stdout_truncated=False)
        if command and command[0] == "log":
            return SimpleNamespace(stdout=(commit + "\n").encode(), stdout_truncated=False)
        assert command and command[0] == "ls-tree"
        return SimpleNamespace(stdout=b"partial", stdout_truncated=True)

    monkeypatch.setattr(knowledge_graph_history, "run_hidden", run_hidden)
    result = knowledge_graph_history.graph_history(
        tmp_path, "business_rule", "paid", "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    )
    assert result == {"status": "unavailable", "snapshots": []}
    assert calls[-1][1]["max_output_bytes"] == knowledge_graph_history._GRAPH_TREE_OUTPUT_BYTES
