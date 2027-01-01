import hashlib
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server, nomic_shadow_producer
from tests import test_nomic_project_only_stage as stage
from tests import test_nomic_shadow_api as api


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_http_late_cancel_retains_closed_candidate(tmp_path, monkeypatch, device):
    incumbent = stage._offline_incumbent(monkeypatch, device)
    config, store, root, inventory = stage._empty_standalone_store(
        tmp_path, retained_config=incumbent.config,
    )
    retained_sha = hashlib.sha256(store.db_path.read_bytes()).hexdigest()
    service = api.ShadowServiceTests()._service(
        inventory, project_rows=[{"workspace": "project-only", "root": str(root),
                                  "registered_at": time.time()}],
    )
    service.config = config
    service.embeddings = incumbent
    service.rag = store
    monkeypatch.setattr(store, "workspace_id", lambda path: "project-only" if path == str(root) else None)
    cancel = threading.Event()
    staged = []
    real_produce = stage.produce_nomic_shadow_final_index_set

    def produce(config, **kwargs):
        result = real_produce(
            config, **kwargs, store_factory=lambda config, **kw: stage._LazyCandidate(config, source=store),
        )
        assert result["success"] is True, result
        assert result["owner_receipt_verified"] is True
        staged.append(result)
        cancel.set()
        return result

    monkeypatch.setattr(nomic_shadow_producer, "produce_nomic_shadow_final_index_set", produce)
    monkeypatch.setattr(http_server, "APP", SimpleNamespace(services=service))
    monkeypatch.setattr(http_server, "_invoke_cancellable_request",
                        lambda registry, callback, body, **kw: callback(body, cancel_event=cancel))
    response = api._Handler()._handle_nomic_shadow_index_action(api.payload(workspace="project-only", device=device))

    assert len(staged) == 1
    artifact = Path(staged[0]["index_path"])
    assert artifact.is_file()
    digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
    assert digest == staged[0]["artifact_binding"]["artifact_sha256"]
    assert response["success"] is False
    assert response["cancelled"] is True
    assert response["request_dispatched"] is True
    assert response["stale_candidate_retained"] is True
    assert response["artifact_sha256"] == digest
    assert response["activation_allowed"] is response["production_authorized"] is False
    assert response["qualified"] is False
    assert not ({"index_path", "artifact_binding", "owner_terminal_receipt"} & response.keys())
    assert hashlib.sha256(store.db_path.read_bytes()).hexdigest() == retained_sha
