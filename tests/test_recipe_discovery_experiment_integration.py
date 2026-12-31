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
    monkeypatch.setattr(http_routes_post.services_module, "CFG", {}, raising=False)

    experiment_ids, loaded = http_routes_post._persisted_recipe_experiment_ids()

    assert experiment_ids == [candidate_id, verified_id]
    assert loaded is True

