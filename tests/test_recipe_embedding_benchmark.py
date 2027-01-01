import hashlib
import json

import pytest

from local_ai_hub.recipe_candidate_store import RecipeCandidateStore
from local_ai_hub.recipe_embedding_benchmark import (
    _digest, embedding_comparison_identity, run_recipe_embedding_comparison,
)


def test_discovery_binds_exact_nomic_schedule_to_cli_and_api(tmp_path):
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from local_ai_hub.recipe_embedding_benchmark import plan_recipe_embedding_comparison
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates
    from tools.recipe_discovery import _read_input

    _, raw = fixture()
    candidate = next(c for c in selected_stock_recipe_candidates("embedding")
                     if c["id"] == "nomic-notebook-cpu-batch8-t4")
    payload = {"role": "embedding", "hardware": {"capabilities": {"cpu": True},
               "static_capabilities": {"os": "windows", "architecture": "amd64"}},
               "candidates": [candidate], "benchmark_data": {"kind": "nomic_cpu_embedding", "seed": 0,
               "quality_floor": 0.9, "dataset_json": raw.decode()}}
    discovery = build_recipe_discovery_response(payload, config={})
    rows = discovery["benchmark"]["candidate_schedules"][0]["schedule"]
    choice = next(row for row in rows if row["kind"] != "baseline")
    request = {"candidate_id": candidate["id"], "experiment_id": choice["experiment_id"],
               "dataset_json": raw.decode(), "hardware_sha256": "c" * 64, "quality_floor": 0.9}
    payload["embedding_comparison_plan"] = request
    api = build_recipe_discovery_response(payload, config={})["embedding_comparison_plan"]
    path = tmp_path / "request.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    assert _read_input(str(path))["embedding_comparison_plan"] == api
    assert api["execution_authorized"] is False and "--embedding" in api["execution_cli_template"]
    arms = {name: {"candidate": candidate, "spec": arm["spec"]} for name, arm in api["request"]["arms"].items()}
    assert embedding_comparison_identity(arms, raw, "c" * 64, 0.9) == api["request"]["comparison_id"]
    assert plan_recipe_embedding_comparison({"arms": arms, "dataset_json": raw.decode(),
           "hardware_sha256": "c" * 64, "quality_floor": 0.9})["comparison_id"] == api["request"]["comparison_id"]
    mixed = {name: {"candidate": arm["candidate"], "spec": dict(arm["spec"])} for name, arm in arms.items()}
    mixed["candidate"]["spec"]["methodology"] = {"id": "embedding-heldout-retrieval-v1", "metric": "ndcg_at_10"}
    with pytest.raises(ValueError, match="workload_mismatch"):
        embedding_comparison_identity(mixed, raw, "c" * 64, 0.9)
    with pytest.raises(ValueError, match="quality_floor_mismatch"):
        build_recipe_discovery_response({**payload, "embedding_comparison_plan": {**request, "quality_floor": 0.1}}, config={})
    with pytest.raises(ValueError, match="experiment_missing"):
        build_recipe_discovery_response({**payload, "embedding_comparison_plan": {**request, "experiment_id": "bad"}}, config={})
    with pytest.raises(ValueError, match="workload_mismatch"):
        build_recipe_discovery_response({**payload, "embedding_comparison_plan": {
            **request, "dataset_json": raw.decode().replace("query 0", "changed 0")}}, config={})


def test_native_embedding_campaign_signs_reviews_and_publishes_only_exact_evidence(tmp_path, monkeypatch, capsys):
    from local_ai_hub import recipe_embedding_benchmark as benchmark, recipe_preprocessing_campaign as shared
    from local_ai_hub.recipe_cpu_embedding_owner import CpuEmbeddingOwner
    from local_ai_hub.recipe_candidate_store import canonical_experiment_identity
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates

    _, raw = fixture()
    candidate = next(c for c in selected_stock_recipe_candidates("embedding")
                     if c["id"] == "nomic-notebook-cpu-batch8-t4")
    payload = {"role": "embedding", "hardware": {"capabilities": {"cpu": True},
               "static_capabilities": {"os": "windows", "architecture": "amd64"}},
               "candidates": [candidate], "benchmark_data": {"kind": "nomic_cpu_embedding", "seed": 0,
               "quality_floor": 0.9, "dataset_json": raw.decode()}}
    rows = build_recipe_discovery_response(payload, config={})["benchmark"]["candidate_schedules"][0]["schedule"]
    payload["embedding_comparison_plan"] = {"candidate_id": candidate["id"],
        "experiment_id": next(r["experiment_id"] for r in rows if r["kind"] != "baseline"),
        "dataset_json": raw.decode(), "hardware_sha256": "c" * 64, "quality_floor": 0.9, "repetitions": 3}
    plan = build_recipe_discovery_response(payload, config={})["embedding_comparison_plan"]["request"]
    arms = {name: {"candidate": candidate, "spec": arm["spec"]} for name, arm in plan["arms"].items()}
    assert len({canonical_experiment_identity(a["candidate"], a["spec"]) for a in arms.values()}) == 2
    portable = {"os": "windows", "architecture": "amd64", "isa_features": ["avx2"],
                "minimum_logical_cores": 4, "minimum_physical_ram_bytes": 1024}
    monkeypatch.setattr(shared, "_observed_portable_requirements", lambda _: portable)
    owner = CpuEmbeddingOwner.__new__(CpuEmbeddingOwner)
    owner.authority_current = lambda: True
    owner.close = lambda: True
    owner.current = lambda identity: identity == owner.active
    def admit(c, spec, identity):
        owner.active = identity
        owner.config = {**c["recipe"], **spec["config"]}
        owner.identity = {"artifact_sha256": c["model_identity"]["sha256"],
                          "runtime_sha256": c["runtime_identity"]["closure_sha256"],
                          "hardware_sha256": "c" * 64, "generation_sha256": _digest(owner.config)}
        return True
    def embed(texts, purpose, identity):
        vectors = [[int(j == int(text.split()[-1])) for j in range(40)] for text in texts]
        return {"identity": owner.identity, "complete": True, "fallback_used": False, "truncated": False,
                "vectors": vectors, "elapsed_ms": 10 if owner.config["threads"] == 4 else 5,
                "ram_bytes": 1024**2, "vram_bytes": 0}
    owner.admit, owner.embed = admit, embed
    inputs = dict(dataset_raw=raw, hardware_sha256="c" * 64, quality_floor=0.9, repetitions=3)
    with pytest.raises(ValueError, match="native_owner_required"):
        benchmark.run_cpu_embedding_campaign(tmp_path, object(), arms, **inputs, authorized_campaign_id=plan["campaign_id"])
    result = benchmark.run_cpu_embedding_campaign(tmp_path, owner, arms, **inputs, authorized_campaign_id=plan["campaign_id"])
    assert len(result["receipt_sha256"]) == 3 and result["activation_authorized"] is False
    thresholds = {"minimum_quality_score": 0.9, "maximum_quality_regression": 0,
                  "minimum_repeats": 3, "maximum_completion_time_ms": 100,
                  "maximum_duration_cv": 0.05, "minimum_speedup_ratio": 1.1}
    review = benchmark.review_cpu_embedding_campaign(tmp_path, arms, thresholds=thresholds, **inputs)
    assert review["decision"]["promotion_ready"] is True
    with pytest.raises(ValueError, match="quality_floor_required"):
        benchmark.review_cpu_embedding_campaign(tmp_path, arms, thresholds={**thresholds, "minimum_quality_score": 0.1},
                                                **inputs)
    from tools.recipe_preprocessing_campaign import main as campaign_cli
    request = {key: plan[key] for key in ("arms", "dataset_json", "hardware_sha256", "quality_floor", "repetitions")}
    request["thresholds"] = thresholds
    request_path = tmp_path / "campaign.json"
    request_path.write_text(json.dumps(request), encoding="utf-8")
    assert campaign_cli(["review", "--embedding", "--request", str(request_path), "--state-dir", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["review_sha256"] == review["review_sha256"]
    from tools.desktop_dispatch_recipe_preprocessing import prepare_request
    dispatch = {key: plan[key] for key in ("comparison_id", "campaign_id", "arms", "dataset_json",
                                          "hardware_sha256", "quality_floor", "repetitions")}
    dispatch.update(memory_limit_mib=1024, stage_receipt_b64="test", stage_receipt_sha256="a" * 64)
    encoded = json.dumps(dispatch).encode()
    request_path.write_bytes(encoded)
    prepared = prepare_request({"action": "evaluate_cpu_embedding_recipes", "confirmed": True,
        "campaign_confirmed": True,
        "request_path": str(request_path), "request_sha256": hashlib.sha256(encoded).hexdigest()}, root=tmp_path)
    assert prepared["campaign_id"] == plan["campaign_id"] and prepared["repetitions"] == 3
    with pytest.raises(ValueError, match="authorization_required"):
        benchmark.publish_cpu_embedding_campaign(tmp_path, arms, thresholds=thresholds,
                                                 authorized_review_sha256="0" * 64, **inputs)
    published = benchmark.publish_cpu_embedding_campaign(tmp_path, arms, thresholds=thresholds,
                                                        authorized_review_sha256=review["review_sha256"], **inputs)
    assert published["publication"]["signed"] is True
    from local_ai_hub.selected_pack_installer import _authorize_local_qualified_pack, PortablePackError
    hardware = {"capabilities": {"cpu": True}, "static_capabilities": {
        "os": "windows", "architecture": "amd64", "cpu_isa_flags": ["avx2"],
        "logical_cpu_threads": 4, "installed_physical_ram_bytes": 1024}}
    version = published["publication"]["candidate"]["version"]
    _authorize_local_qualified_pack(candidate["id"], state_dir=tmp_path, version=version,
        trusted_public_keys=(), hardware=hardware, activation_authorized=True)
    with pytest.raises(PortablePackError):
        _authorize_local_qualified_pack(candidate["id"], state_dir=tmp_path, version=version,
            trusted_public_keys=(), hardware={**hardware, "static_capabilities": {}}, activation_authorized=True)
    receipt = tmp_path / "recipe-embedding-campaigns" / plan["campaign_id"] / "0.json"
    receipt.write_bytes(receipt.read_bytes().replace(b"ndcg_at_10", b"ndcg_at_11"))
    with pytest.raises(ValueError, match="receipt_invalid"):
        benchmark.review_cpu_embedding_campaign(tmp_path, arms, thresholds=thresholds, **inputs)


def fixture():
    docs = [{"document_id": f"d{i}", "text": f"document {i}", "language": "cs" if i < 20 else "en"}
            for i in range(40)]
    cases = [{"case_id": f"q{i}", "text": f"query {i}", "language": docs[i]["language"],
              "relevant_document_ids": [f"d{i}"],
              "judged_negative_document_ids": [d["document_id"] for d in docs if d["document_id"] != f"d{i}"]}
             for i in range(40)]
    raw = json.dumps({"schema": "embedding_retrieval_dataset.v1", "held_out": True, "operator_id": "test",
                      "dataset_role": "holdout", "label_scope": "document", "documents": docs, "cases": cases}).encode()
    arms = {}
    for arm, threads in (("baseline", 4), ("candidate", 8)):
        candidate = {"id": arm, "qualification_status": "candidate", "role": "embedding",
                     "model_identity": {"id": "model", "revision": "rev", "sha256": "a" * 64},
                     "runtime_identity": {"id": "runtime", "version": "v1", "closure_sha256": "b" * 64},
                     "capability_predicates": {}, "recipe": {"threads": threads, "dimensions": 40}}
        spec = {"role": "embedding", "seed": 0, "config": {},
                "workload": {"suite_id": "embedding_retrieval_dataset.v1", "data_sha256": hashlib.sha256(raw).hexdigest()},
                "methodology": {"id": "embedding-heldout-retrieval-v1", "metric": "ndcg_at_10"}}
        arms[arm] = {"candidate": candidate, "spec": spec}
    return arms, raw


class Owner:
    def __init__(self, *, bad_quality=False, fallback=False, cleanup=True):
        self.bad_quality, self.fallback, self.cleanup = bad_quality, fallback, cleanup
        self.calls = []
        self.active = None

    def admit(self, candidate, spec, experiment_id):
        self.calls.append("admit")
        self.active = experiment_id
        self.identity = {"artifact_sha256": candidate["model_identity"]["sha256"],
                         "runtime_sha256": candidate["runtime_identity"]["closure_sha256"],
                         "hardware_sha256": "c" * 64, "generation_sha256": _digest(candidate["recipe"])}
        return True

    def current(self, experiment_id):
        return self.active == experiment_id

    def embed(self, texts, purpose, experiment_id):
        self.calls.append(purpose)
        vectors = []
        for text in texts:
            i = int(text.split()[-1])
            vectors.append([int(j == (0 if self.bad_quality else i)) for j in range(40)])
        return {"identity": self.identity, "complete": True, "fallback_used": self.fallback, "truncated": False,
                "vectors": vectors, "elapsed_ms": 10, "ram_bytes": 1024**2, "vram_bytes": 0}

    def close(self):
        self.calls.append("close")
        self.active = None
        return self.cleanup


def run(owner, arms, raw, state, floor=0.9):
    comparison = embedding_comparison_identity(arms, raw, "c" * 64, floor)
    return run_recipe_embedding_comparison(owner, arms, store=RecipeCandidateStore(state), dataset_raw=raw, hardware_sha256="c" * 64,
                                           quality_floor=floor, authorized_comparison_id=comparison)


def test_cli_and_api_plan_exact_embedding_comparison(tmp_path):
    from tools.recipe_discovery import _read_input
    from local_ai_hub.http_routes_post import build_recipe_discovery_response

    arms, raw = fixture()
    payload = {"embedding_comparison": {"arms": arms, "dataset_json": raw.decode(),
               "hardware_sha256": "c" * 64, "quality_floor": 0.9}}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    cli = _read_input(str(path))
    api = build_recipe_discovery_response(payload, config={})
    assert cli == api
    assert cli["comparison_id"] == embedding_comparison_identity(arms, raw, "c" * 64, 0.9)
    assert cli["execution_authorized"] is False
    with pytest.raises(ValueError, match="request_invalid"):
        build_recipe_discovery_response({**payload, "hardware": {}}, config={})


def test_paired_embedding_measures_same_holdout_without_promotion(tmp_path):
    arms, raw = fixture()
    owner = Owner()
    result = run(owner, arms, raw, tmp_path)
    assert owner.calls == ["admit", "document", "query", "close"] * 2
    assert result["status"] == "observed_unreviewed"
    assert result["trusted_measurements"] == [] and result["activation_authorized"] is False
    for row in result["measurements"].values():
        assert row["quality_score"] == 1 and row["dimensions"] == 40
        assert set(row["retrieval_metrics_by_query_language"]) == {"cs", "en"}
        assert row["duration_ms"] == 20 and row["peak_memory_mib"] == 1
    repeated = Owner()
    with pytest.raises(RuntimeError, match="already_claimed_or_attempted"):
        run(repeated, arms, raw, tmp_path)
    assert repeated.calls == []


def test_baseline_quality_failure_prevents_candidate(tmp_path):
    arms, raw = fixture()
    owner = Owner(bad_quality=True)
    result = run(owner, arms, raw, tmp_path)
    assert result["status"] == "baseline_quality_failed"
    assert owner.calls == ["admit", "document", "query", "close"]


def test_authorization_and_cleanup_are_required(tmp_path):
    arms, raw = fixture()
    owner = Owner()
    with pytest.raises(ValueError, match="authorization_required"):
        run_recipe_embedding_comparison(owner, arms, store=RecipeCandidateStore(tmp_path), dataset_raw=raw, hardware_sha256="c" * 64,
                                        quality_floor=0.9, authorized_comparison_id="wrong")
    assert owner.calls == []
    owner = Owner(fallback=True)
    with pytest.raises(ValueError, match="observation_invalid"):
        run(owner, arms, raw, tmp_path / "fallback")
    assert owner.calls[-1] == "close"
    with pytest.raises(RuntimeError, match="cleanup_unconfirmed"):
        run(Owner(cleanup=False), arms, raw, tmp_path / "cleanup")
