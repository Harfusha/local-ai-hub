"""HTTP selector and registered workspace agreement for dotted project names."""
from types import SimpleNamespace
import threading
from unittest.mock import Mock, patch

import pytest

from local_ai_hub import embeddings, http_server, nomic_candidate_execution, service_repository
from local_ai_hub.rag import RAGStore
from tests import test_nomic_shadow_api as api


def _service(root, workspace):
    return api.ShadowServiceTests()._service(
        {"status": "verified", "count": 0, "receipts": []},
        project_rows=[{"workspace": workspace, "root": str(root)}])


def _dispatch(service, workspace, runner):
    with (patch.object(service_repository, "current_execution_budget", return_value=object()),
          patch.object(embeddings, "EmbeddingModel", api.ShadowServiceTests._Owner),
          patch.object(nomic_candidate_execution, "run_nomic_shadow_index_candidate", runner),
          patch.object(http_server, "APP", SimpleNamespace(services=service)),
          patch.object(http_server, "_invoke_cancellable_request",
                       lambda registry, callback, body, **kw: callback(body, cancel_event=threading.Event()))):
        return api._Handler()._handle_nomic_shadow_index_action(api.payload(workspace=workspace))


def _prepared(*args, **kwargs):
    return {
        "success": True, "candidate_only": True, "production_authorized": False,
        "activation_allowed": False, "full_coverage_verified": False, "owner_receipt_verified": True,
        "standalone_inventory_verified": True, "standalone_receipt_count": 0, "workspace_count": 1,
        "identity": {"device": "cpu", "identity_sha256": "b" * 64},
        "artifact_binding": {"terminal_receipt_sha256": "c" * 64, "artifact_sha256": "d" * 64},
    }


@pytest.mark.parametrize("dot_name", [False, True])
def test_generated_registered_workspace_reaches_owner(tmp_path, dot_name):
    root = tmp_path / (".local-ai-hub" if dot_name else "local-ai-hub")
    root.mkdir()
    workspace = RAGStore.workspace_id(str(root))
    assert workspace.startswith(".local-ai-hub-") is dot_name
    service = _service(root, workspace)
    service.rag.workspace_id = RAGStore.workspace_id
    runner = Mock(side_effect=_prepared)
    result = _dispatch(service, workspace, runner)
    assert result["success"] is True, result
    assert result["source_count"] == 0
    runner.assert_called_once()
    assert runner.call_args.args[0] is service.embeddings


def test_unregistered_lookalike_does_not_dispatch(tmp_path):
    root = tmp_path / ".local-ai-hub"
    root.mkdir()
    workspace = RAGStore.workspace_id(str(root))
    other = workspace[:-1] + ("0" if workspace[-1] != "0" else "1")
    service = _service(root, workspace)
    service._run_embedding_route = Mock()
    runner = Mock(side_effect=_prepared)
    result = _dispatch(service, other, runner)
    assert result["success"] is False
    assert result["error_code"] == "nomic_shadow_workspace_root_unavailable"
    service._run_embedding_route.assert_not_called()
    runner.assert_not_called()


def test_registered_hidden_selector_bound_to_wrong_root_still_fails(tmp_path):
    root, other = tmp_path / ".repo", tmp_path / ".other"
    root.mkdir()
    other.mkdir()
    workspace = RAGStore.workspace_id(str(root))
    service = _service(other, workspace)
    service.rag.workspace_id = RAGStore.workspace_id
    runner = Mock(side_effect=_prepared)
    result = _dispatch(service, workspace, runner)
    assert result["error_code"] == "nomic_shadow_workspace_root_mismatch"
    runner.assert_not_called()


def test_legacy_nondotted_short_selector_remains_valid(tmp_path):
    root = tmp_path / "legacy"
    root.mkdir()
    service = _service(root, "legacy")
    runner = Mock(side_effect=_prepared)
    result = _dispatch(service, "legacy", runner)
    assert result["success"] is True, result
    runner.assert_called_once()


@pytest.mark.parametrize("workspace", [
    ".", "..", ".foo", "../x", ".foo-not-a-hash", ".foo-123456789abg",
    ".foo-123456789ab", ".foo-123456789abcd", None, 123, [], "a" * 257,
])
def test_invalid_workspace_rejected_by_http_before_service(workspace):
    service = SimpleNamespace(prepare_nomic_shadow_index_candidate=Mock())
    with (patch.object(http_server, "APP", SimpleNamespace(services=service)),
          patch.object(http_server, "_invoke_cancellable_request") as invoke):
        result = api._Handler()._handle_nomic_shadow_index_action(api.payload(workspace=workspace))
    assert result["success"] is False
    assert result["error_code"] == "nomic_shadow_request_invalid"
    invoke.assert_not_called()
    service.prepare_nomic_shadow_index_candidate.assert_not_called()
