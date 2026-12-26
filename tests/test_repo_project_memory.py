from __future__ import annotations

import json
from pathlib import Path
import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_project_memory import (
    build_project_memory_record,
    list_project_memory,
    load_project_memory,
    validate_project_memory_payload,
)
from local_ai_hub.repo_plan.schema_validation import RepoPlanValidationError


def _setup_repo(tmp_path: Path) -> RepoKnowledgeStore:
    root = tmp_path / "repo"
    root.mkdir()
    (root / ".local-ai-hub").mkdir()
    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    (root / ".local-ai-hub/project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    (root / ".local-ai-hub/agent-os/memory").mkdir(parents=True)
    return RepoKnowledgeStore(root)


def test_build_and_validate_canonical_memory(tmp_path: Path):
    store = _setup_repo(tmp_path)
    mem_input = {
        "record_id": "mem-cache-pattern",
        "kind": "pattern",
        "scope": "project",
        "key": "test_result_cache_rule",
        "value": "Never skip regressions or coverage checks using test cache",
        "confidence": 0.95,
        "source": "developer_guide",
        "sensitivity": "internal",
    }
    record = build_project_memory_record(store, mem_input)
    assert record["kind"] == "memory"
    assert record["id"] == "mem-cache-pattern"

    mem_file = store.root / ".local-ai-hub/agent-os/memory/mem-cache-pattern.json"
    mem_file.write_text(json.dumps(record, indent=2), encoding="utf-8")

    loaded = load_project_memory(store.root, "mem-cache-pattern")
    assert loaded["id"] == "mem-cache-pattern"

    all_mem = list_project_memory(store.root)
    assert len(all_mem) == 1
    assert all_mem[0]["payload"]["key"] == "test_result_cache_rule"


def test_project_memory_inventory_fails_closed_on_invalid_json(tmp_path: Path):
    store = _setup_repo(tmp_path)
    (store.root / ".local-ai-hub/agent-os/memory/mem-broken.json").write_text("{broken", encoding="utf-8")

    with pytest.raises(RepoPlanValidationError):
        list_project_memory(store.root)


def test_memory_loader_rejects_a_foreign_project_record(tmp_path: Path):
    store = _setup_repo(tmp_path)
    record = build_project_memory_record(store, {
        "record_id": "mem-foreign", "kind": "fact", "scope": "project",
        "key": "deployment_target", "value": "cloud-run",
    })
    record["project_id"] = "12d26d91-7769-429b-8033-4f4a8f431412"
    (store.root / ".local-ai-hub/agent-os/memory/mem-foreign.json").write_text(
        json.dumps(record), encoding="utf-8",
    )

    with pytest.raises(RepoPlanValidationError):
        load_project_memory(store.root, "mem-foreign")


def test_memory_loader_rejects_oversized_file_before_unbounded_read(tmp_path: Path, monkeypatch):
    store = _setup_repo(tmp_path)
    path = store.root / ".local-ai-hub/agent-os/memory/mem-oversized.json"
    path.write_bytes(b" " * 10001)
    original = Path.read_bytes

    def reject_memory_read(candidate):
        if candidate == path:
            pytest.fail("Memory size must be checked before an unbounded read")
        return original(candidate)

    monkeypatch.setattr(Path, "read_bytes", reject_memory_read)
    with pytest.raises(RepoPlanValidationError):
        load_project_memory(store.root, "mem-oversized")


def test_memory_rejects_credentials_and_session_tokens(tmp_path: Path):
    store = _setup_repo(tmp_path)
    leaky_input = {
        "record_id": "mem-leaky",
        "kind": "fact",
        "scope": "project",
        "key": "api_config",
        "value": {"session_id": "sess-secret-12345", "token": "ghp_secret"},
    }
    with pytest.raises(RepoPlanValidationError, match="private session, receipt, or credential data"):
        build_project_memory_record(store, leaky_input)


@pytest.mark.parametrize("value", [
    "Deployment password: CorrectHorseBatteryStaple-9284",
    "Authorization: Bearer eyJhbGciOiJub25lIn0.private-session-token",
    {"runtime": {"sessionId": "private-session-9284"}},
])
def test_memory_rejects_private_data_in_realistic_value_content(tmp_path: Path, value: object):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError):
        build_project_memory_record(store, {
            "record_id": "mem-private-value",
            "kind": "rule",
            "scope": "project",
            "key": "deployment_guidance",
            "value": value,
        })


def test_memory_rejects_confidential_content_from_shared_git_store(tmp_path: Path):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError, match="confidential memory cannot be published"):
        build_project_memory_record(store, {
            "record_id": "mem-confidential",
            "kind": "fact",
            "scope": "project",
            "key": "private_customer_data",
            "value": "Customer credential details",
            "sensitivity": "confidential",
        })


@pytest.mark.parametrize(("field", "value"), [
    ("confidence", True), ("confidence", float("nan")),
    ("created_at", float("inf")), ("updated_at", -1),
    ("expires_at", "tomorrow"),
])
def test_memory_rejects_invalid_numeric_metadata(tmp_path: Path, field: str, value: object):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError):
        build_project_memory_record(store, {
            "record_id": "mem-invalid-metadata", "kind": "fact", "scope": "project",
            "key": "safe_key", "value": "safe value", field: value,
        })


def test_memory_rejects_nonportable_evidence(tmp_path: Path):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError, match="portable source references"):
        build_project_memory_record(store, {
            "record_id": "mem-invalid-evidence", "kind": "fact", "scope": "project",
            "key": "safe_key", "value": "safe value", "evidence": [{"path": "README.md"}],
        })


@pytest.mark.parametrize("expiry", [None, 0, 9_000_000_000.25])
def test_memory_builder_preserves_lifetime_and_relationship_metadata(tmp_path: Path, expiry):
    store = _setup_repo(tmp_path)
    metadata = {
        "created_at": 100.25,
        "updated_at": 200.5,
        "expires_at": expiry,
        "contradicts_record_id": "mem-old-assumption",
        "supersedes_record_id": "mem-old-rule",
    }
    record = build_project_memory_record(store, {
        "record_id": "mem-complete", "kind": "rule", "scope": "project",
        "key": "deployment_target", "value": "cloud-run", **metadata,
    })
    assert {key: record["payload"].get(key) for key in metadata} == metadata
    assert all(key in record["payload"] for key in metadata)


@pytest.mark.parametrize("field", ["created_at", "updated_at", "expires_at"])
@pytest.mark.parametrize("invalid", [True, "123", -1, float("nan"), float("inf"), {}, []])
def test_memory_metadata_requires_finite_timestamps(tmp_path: Path, field, invalid):
    store = _setup_repo(tmp_path)
    memory = {
        "record_id": "mem-invalid-time", "kind": "fact", "scope": "project",
        "key": "deployment_target", "value": "cloud-run",
    }
    with pytest.raises(RepoPlanValidationError):
        build_project_memory_record(store, {**memory, field: invalid})
    # Hand-edited canonical files use the same validation as the builder.
    record = build_project_memory_record(store, memory)
    record["payload"][field] = invalid
    with pytest.raises(RepoPlanValidationError):
        validate_project_memory_payload(record)


@pytest.mark.parametrize("field", ["contradicts_record_id", "supersedes_record_id"])
@pytest.mark.parametrize("invalid", [123, True, "../other-project", "bad id"])
def test_memory_relationships_require_canonical_identifiers(tmp_path: Path, field, invalid):
    store = _setup_repo(tmp_path)
    with pytest.raises(RepoPlanValidationError):
        build_project_memory_record(store, {
            "record_id": "mem-invalid-link", "kind": "fact", "scope": "project",
            "key": "deployment_target", "value": "cloud-run", field: invalid,
        })


def test_loading_project_memory_does_not_probe_git_checkout(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge

    store = _setup_repo(tmp_path)
    record = build_project_memory_record(store, {
        "record_id": "mem-read", "kind": "fact", "scope": "project",
        "key": "test_fact", "value": "Synthetic fixture",
    })
    path = store.root / ".local-ai-hub/agent-os/memory/mem-read.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    def unexpected_probe(*_args):
        raise AssertionError("read-only memory lookup must not probe Git checkout")
    monkeypatch.setattr(repo_knowledge, "_git_checkout_generation", unexpected_probe)
    assert load_project_memory(store.root, "mem-read")["id"] == "mem-read"


def test_http_canonical_memory_read_does_not_probe_git_checkout(tmp_path, monkeypatch):
    from local_ai_hub import repo_knowledge
    from local_ai_hub.http_post_memory import _canonical_project_memory

    store = _setup_repo(tmp_path)
    record = build_project_memory_record(store, {
        "record_id": "mem-read", "kind": "fact", "scope": "project",
        "key": "test_fact", "value": "Synthetic fixture",
    })
    (store.root / ".local-ai-hub/agent-os/memory/mem-read.json").write_text(json.dumps(record), encoding="utf-8")
    monkeypatch.setattr(repo_knowledge, "_git_checkout_generation", lambda *_: pytest.fail("unexpected Git probe"))
    records = _canonical_project_memory(str(store.root), key="test_fact")
    assert [row["record_id"] for row in records] == ["mem-read"]


def test_canonical_memory_over_http_is_scoped(tmp_path, monkeypatch):
    import logging
    import threading
    from types import SimpleNamespace
    from urllib.error import HTTPError
    from urllib.parse import urlencode
    from urllib.request import urlopen

    from local_ai_hub import http_server
    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.agent_memory import MemoryStore

    store = _setup_repo(tmp_path)
    record = build_project_memory_record(store, {
        "record_id": "mem-read", "kind": "fact", "scope": "project",
        "key": "test_fact", "value": "Synthetic fixture",
    })
    (store.root / ".local-ai-hub/agent-os/memory/mem-read.json").write_text(json.dumps(record), encoding="utf-8")
    app = SimpleNamespace(
        config={"server": {"state_dir": str(tmp_path / "state")},
                "security": {"allowed_roots": [str(store.root)]}},
        agent_memory=MemoryStore(AgentStateStore(tmp_path / "state.sqlite3")),
        telemetry=SimpleNamespace(record_live=lambda **kw: None, record_http=lambda **kw: None,
                                  record_error=lambda **kw: None),
        logger=logging.getLogger(__name__),
    )
    monkeypatch.setattr(http_server, "APP", app)
    server = http_server.LocalAIHTTPServer(("127.0.0.1", 0), http_server.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    def request(root):
        query = urlencode({"root": str(root), "scope": "repository", "key": "test_fact"})
        try:
            with urlopen(base + "/api/agent-state/memory?" + query, timeout=5) as response:
                return response.status, json.load(response)
        except HTTPError as exc:
            with exc:
                return exc.code, json.load(exc)
    try:
        status, body = request(store.root)
        assert status == 200 and body["records"][0]["record_id"] == "mem-read"
        assert request(tmp_path)[0] == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
