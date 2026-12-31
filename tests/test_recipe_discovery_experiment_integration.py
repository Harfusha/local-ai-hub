from types import SimpleNamespace

from local_ai_hub import http_routes_post, recipe_candidate_store, state_paths


def test_http_discovery_loads_candidate_evidence_and_verified_experiment_ids(monkeypatch, tmp_path):
    candidate_id = "a" * 64
    verified_id = "b" * 64

    class Store:
        def __init__(self, state_dir):
            assert state_dir == tmp_path

        def list_persisted_experiment_ids(self):
            return [candidate_id]

        def list_verified_experiment_ids(self):
            return [candidate_id, verified_id]

    monkeypatch.setattr(recipe_candidate_store, "RecipeCandidateStore", Store)
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda _cfg, create=False: tmp_path)
    monkeypatch.setattr(http_routes_post.services_module, "APP", SimpleNamespace(config={}))

    experiment_ids, loaded = http_routes_post._persisted_recipe_experiment_ids()

    assert experiment_ids == [candidate_id, verified_id]
    assert loaded is True


def test_http_experiment_route_records_and_reads_candidate_attempt_without_execution(monkeypatch, tmp_path):
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda _cfg, create=False: tmp_path)
    monkeypatch.setattr(http_routes_post.services_module, "APP", SimpleNamespace(config={}))
    candidate = {
        "id": "new-gemma-recipe",
        "qualification_status": "candidate",
        "role": "preprocessing",
        "model_identity": {"id": "approved/gemma", "revision": "rev-1", "sha256": "a" * 64},
        "runtime_identity": {"id": "llama-cpu", "version": "b13584", "closure_sha256": "b" * 64},
        "capability_predicates": {"requires": ["cpu"]},
        "recipe": {"context": 4096},
    }
    spec = {
        "workload": {"suite_id": "preprocessing-smoke-v1", "data_sha256": "c" * 64},
        "seed": 13,
        "methodology": {"id": "fixed-quality-latency-v1"},
    }
    recorded = http_routes_post.build_recipe_experiment_response({
        "action": "record", "candidate": candidate, "spec": spec, "outcome": {"note": "attempt only"},
    })
    assert recorded["experiment"]["status"] == "unverified_attempt"
    assert recorded["execution"] == {"performed": False, "activation_performed": False}
    loaded = http_routes_post.build_recipe_experiment_response({
        "action": "get", "experiment_id": recorded["experiment"]["experiment_id"],
    })
    assert loaded["experiment"]["record_id"] == recorded["experiment"]["record_id"]
