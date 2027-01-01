import hashlib
import json
from copy import deepcopy

import pytest

from local_ai_hub.nomic_candidate_measurements import NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA, nomic_cpu_capability_fingerprint
from local_ai_hub.nomic_contract import nomic_input_protocol_id
from local_ai_hub.nomic_retrieval_config import NOMIC_CPU_PROFILE, nomic_cpu_runtime_fingerprint
from local_ai_hub.recipe_candidate_store import RecipeCandidateStore, canonical_experiment_identity
from local_ai_hub.recipe_nomic_cpu_benchmark import run_recorded_nomic_cpu_recipe
from local_ai_hub.recipe_nomic_review import (
    make_observation, review_nomic_observations, review_recorded_nomic_observations, save_observation,
)
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates, stock


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def observations():
    candidate = selected_stock_recipe_candidates("embedding")[1]
    runtime = stock._profile(candidate["id"])["runtime"]
    engine, build = runtime["executable_sha256"], runtime["revision"][:8]
    modules = [{"filename": "llama-server.exe", "sha256": engine}]
    closure, manifest = digest(modules), "a" * 64
    fingerprint = nomic_cpu_runtime_fingerprint(engine, build, closure, manifest)
    capabilities = {"arch": "amd64", "isa_features": ["avx", "avx2"], "logical_cores": 8,
                    "physical_ram_bytes": 32 * 1024 ** 3,
                    "runtime_manifest_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                    "model_sha256": candidate["model_identity"]["sha256"]}
    capabilities_sha = nomic_cpu_capability_fingerprint(capabilities)
    rows = []
    for index in range(3):
        spec = {"role": "embedding", "workload": {"suite_id": "embedding_retrieval_dataset.v1",
                "data_sha256": "b" * 64}, "seed": 0, "methodology": {
                "id": "nomic-heldout-document-ndcg-v1", "repeat_count": 3, "repeat_index": index},
                "config": candidate["recipe"]}
        receipt = {"schema": "hub-nomic-cpu-runtime-receipt/1", "receipt_id": f"receipt-{index}",
                   "model_digest": candidate["model_identity"]["sha256"], "engine_sha256": engine,
                   "build": build, "loaded_modules": modules, "runtime_closure_sha256": closure,
                   "runtime_manifest_sha256": manifest, "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                   "runtime_fingerprint": fingerprint, "host_fingerprint": "c" * 64,
                   "cpu_capabilities_sha256": capabilities_sha, "owner_pid": 1,
                   "process_generation": str(index + 1) * 32, "launch_receipt_id": f"launch-{index}",
                   "capacity_lease_receipt_id": f"lease-{index}", "cleanup_receipt_id": f"cleanup-{index}",
                   "backend": "llama_cpp", "device": "cpu", "profile": NOMIC_CPU_PROFILE,
                   "dimension": 256, "normalized": True, "input_protocol": nomic_input_protocol_id(256),
                   "owner_started": True, "cleanup_confirmed": True}
        run_id = str(index + 1) * 32
        terminal = {"schema": "nomic_cpu_heldout_terminal.v2", "run_id": run_id,
                    "dataset_sha256": "b" * 64, "model_digest": candidate["model_identity"]["sha256"],
                    "cpu_runtime_receipt": receipt, "runtime_fingerprint": fingerprint,
                    "runtime_manifest_sha256": manifest, "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                    "cpu_capabilities_sha256": capabilities_sha, "cpu_capabilities": capabilities,
                    "host_fingerprint": "c" * 64,
                    "cleanup_confirmed": True, "fallback": False, "candidate_only": True,
                    "activation_allowed": False, "production_authorized": False, "qualification_receipt_issued": False}
        terminal["terminal_sha256"] = digest(terminal)
        result = {"candidate_measurement": {"cpu_runtime_receipt": receipt, "cpu_terminal_receipt": terminal,
                  "terminal_sha256": terminal["terminal_sha256"]}, "retrieval_metrics": {"ndcg_at_10": 0.9},
                  "total_elapsed_ms": 100 + index}
        rows.append(make_observation(candidate, spec, canonical_experiment_identity(candidate, spec), run_id, result))
    return rows


def review(rows, **policy):
    return review_nomic_observations(rows, **{"minimum_quality": 0.85, "maximum_quality_spread": 0.02,
                                             "maximum_duration_ratio": 1.1, **policy})


def test_review_requires_distinct_matching_native_receipts(tmp_path):
    rows = observations()
    report = review(rows)
    assert report["status"] == "eligible_for_review"
    assert report["activation_authorized"] is False
    assert review(rows, minimum_quality=0.95)["status"] == "failed"
    assert review(rows, maximum_duration_ratio=1.01)["status"] == "failed"
    assert [save_observation(tmp_path, row) for row in rows] == [digest(row) for row in rows]
    assert save_observation(tmp_path, rows[0]) == digest(rows[0])
    with pytest.raises(ValueError, match="duplicate"):
        review([rows[0], rows[0], rows[2]])
    altered = deepcopy(rows)
    altered[0]["terminal"]["cleanup_confirmed"] = False
    with pytest.raises(ValueError, match="terminal_evidence"):
        review(altered)
    altered = deepcopy(rows)
    altered[0]["quality_score"] = float("nan")
    with pytest.raises(ValueError, match="metrics_invalid"):
        review(altered)


def test_recorded_owner_bridge_preserves_three_distinct_runs(tmp_path, monkeypatch):
    from test_recipe_nomic_cpu_benchmark import _inputs

    candidate, base_spec, _, kwargs = _inputs()
    templates = observations()

    class Owner:
        calls = 0

        def evaluate_nomic_embedding_candidate_holdout(self, raw, **options):
            index = self.calls
            self.calls += 1
            terminal = deepcopy(templates[index]["terminal"])
            receipt = terminal["cpu_runtime_receipt"]
            manifest = kwargs["approved_runtime_manifest_sha256"]
            fingerprint = nomic_cpu_runtime_fingerprint(
                receipt["engine_sha256"], receipt["build"], receipt["runtime_closure_sha256"], manifest)
            receipt.update(runtime_manifest_sha256=manifest, runtime_fingerprint=fingerprint)
            terminal.update(run_id=options["run_id"], dataset_sha256=hashlib.sha256(raw).hexdigest(),
                            runtime_manifest_sha256=manifest, runtime_fingerprint=fingerprint)
            terminal.pop("terminal_sha256")
            terminal["terminal_sha256"] = digest(terminal)
            return {"success": True, "schema": "nomic_embedding_retrieval_candidate.v1",
                    "dataset_sha256": terminal["dataset_sha256"], "device": "cpu", "backend": "llama_cpp",
                    "model_digest": candidate["model_identity"]["sha256"], "cleanup_confirmed": True,
                    "activation_allowed": False, "production_authorized": False, "runtime_fingerprint": fingerprint,
                    "candidate_measurement": {"cpu_runtime_receipt": receipt, "cpu_terminal_receipt": terminal,
                    "runtime_roster_sha256": NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA,
                    "terminal_sha256": terminal["terminal_sha256"]},
                    "retrieval_metrics": {"ndcg_at_10": 0.9}, "total_elapsed_ms": 100 + index}

    owner = Owner()
    hashes = []
    owner.experiment_rows = []
    for index in range(3):
        spec = {**base_spec, "methodology": {"id": "nomic-heldout-document-ndcg-v1",
                                             "repeat_count": 3, "repeat_index": index}}
        identity = canonical_experiment_identity(candidate, spec)
        owner.experiment_rows.append(identity)
        options = {**kwargs, "authorized_experiment_id": identity, "run_id": str(index + 1) * 32}
        result = run_recorded_nomic_cpu_recipe(tmp_path, owner, candidate, spec, identity, **options)
        hashes.append(result["observation_sha256"])
        assert run_recorded_nomic_cpu_recipe(tmp_path, owner, candidate, spec, identity, **options)["status"] == (
            "already_claimed_or_attempted")
    assert owner.calls == 3
    report = review_recorded_nomic_observations(tmp_path, hashes, minimum_quality=0.85,
                                                maximum_quality_spread=0.02, maximum_duration_ratio=1.1)
    assert report["status"] == "eligible_for_review"
    from local_ai_hub import recipe_nomic_publication as publication

    approval = {"minimum_quality": 0.85, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1,
                "approved_review_sha256": report["review_sha256"], "operator_confirmed": True}
    with pytest.raises(ValueError, match="confirmation_required"):
        publication.publish_owned_nomic_recipe(tmp_path, hashes, **{**approval, "operator_confirmed": False})
    with pytest.raises(ValueError, match="review_not_approved"):
        publication.publish_owned_nomic_recipe(tmp_path, hashes, **{**approval, "approved_review_sha256": "0" * 64})
    published = publication.publish_owned_nomic_recipe(tmp_path, hashes, **approval)
    from local_ai_hub.selected_pack_installer import _authorize_local_qualified_pack, PortablePackError

    from local_ai_hub.recipe_nomic_publication import owned_qualified_stock_candidates
    from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates

    version = published["candidate_version"]["version"]
    projected = owned_qualified_stock_candidates(tmp_path, selected_stock_recipe_candidates("embedding"))
    signed = next(item for item in projected if item["id"] == candidate["id"])
    measured = signed["qualified_measurement"]
    assert measured["comparison_key"] == report["workload_sha256"]
    assert measured["quality_score"] == 0.9
    assert measured["duration_ms"] == 101
    assert measured["stable_repeated_runs"] is True
    assert review_recorded_nomic_observations(tmp_path, list(reversed(hashes)), minimum_quality=0.85,
        maximum_quality_spread=0.02, maximum_duration_ratio=1.1)["workload_sha256"] == measured["comparison_key"]
    requirements = published["candidate_version"]["qualification_review"]["portable_requirements"]
    hardware = {"capabilities": {}, "available_resources": {"ram_gib": 64},
                "static_capabilities": {"os": "windows", "architecture": "amd64",
                    "cpu_isa_flags": requirements["isa_features"], "logical_cpu_threads": 8,
                    "installed_physical_ram_bytes": 64 * 1024 ** 3}}
    authorize = {"state_dir": tmp_path, "version": version, "trusted_public_keys": (),
                 "hardware": hardware, "activation_authorized": True}
    _authorize_local_qualified_pack(candidate["id"], **authorize)
    with pytest.raises(PortablePackError, match="not_authorized"):
        _authorize_local_qualified_pack(candidate["id"], **{**authorize, "activation_authorized": False})
    with pytest.raises(PortablePackError, match="hardware_mismatch"):
        _authorize_local_qualified_pack(candidate["id"], **{**authorize, "hardware": {
            **hardware, "static_capabilities": {**hardware["static_capabilities"], "cpu_isa_flags": []}}})
    with pytest.raises(PortablePackError, match="not_authorized"):
        _authorize_local_qualified_pack("nomic-cuda-batch64-t2", **authorize)
    from local_ai_hub import recipe_stock_installation as installation
    from local_ai_hub.selected_pack_installer import portable_capability_for_profile

    target = portable_capability_for_profile(candidate["id"])
    actual = {key: value for key, value in target.items() if key != "runtime_revision"}
    actual["driver_major"] = actual.pop("driver_min_major")
    inventory = {"hardware": hardware, "hardware_ceiling": {"ram_gib": 64}, "actual_capabilities": [actual]}
    plan = installation.plan_qualified_stock_installation(tmp_path, "embedding", **inventory)
    assert plan["profile_id"] == candidate["id"]
    assert plan["qualified_version"] == version
    assert plan["activation_authorized"] is False
    calls = []
    monkeypatch.setattr(installation, "install_managed_stock_pack_from_store",
                        lambda *args, **kwargs: calls.append((args, kwargs)) or "installed")
    recorded = []
    monkeypatch.setattr(installation, "_record_install_receipt", lambda state, receipt: recorded.append((state, receipt)))
    transaction = dict(artifact_store=None, model_root="models", runtime_root="runtime",
                       prior_active_revision=None, owner_idle=lambda: True, register=lambda _: {},
                       unregister=lambda _: True, activate=lambda *_: "active", restore_active=lambda _: True)
    with pytest.raises(PortablePackError, match="authorization_required"):
        installation.install_qualified_stock_recipe(tmp_path, "embedding", **inventory, **transaction,
            expected_plan_sha256=plan["plan_sha256"], install_authorized=True, activation_authorized=False)
    with pytest.raises(PortablePackError, match="plan_changed"):
        installation.install_qualified_stock_recipe(tmp_path, "embedding", **inventory, **transaction,
            expected_plan_sha256="0" * 64, install_authorized=True, activation_authorized=True)
    assert calls == []
    assert installation.install_qualified_stock_recipe(tmp_path, "embedding", **inventory, **transaction,
        expected_plan_sha256=plan["plan_sha256"], install_authorized=True, activation_authorized=True) == "installed"
    assert calls[0][1]["qualified_version"] == version
    assert calls[0][1]["activation_authorized"] is True
    assert recorded == [(tmp_path, "installed")]
    def fail_receipt(*_args):
        raise OSError("fixture disk failure")
    monkeypatch.setattr(installation, "_record_install_receipt", fail_receipt)
    with pytest.raises(installation.QualifiedInstallReceiptUnconfirmed) as failure:
        installation.install_qualified_stock_recipe(tmp_path, "embedding", **inventory, **transaction,
            expected_plan_sha256=plan["plan_sha256"], install_authorized=True, activation_authorized=True)
    assert failure.value.receipt == "installed"
    assert len(calls) == 2  # One call per explicit request, no retry after receipt failure.
    from local_ai_hub.managed_artifact_store import ManagedArtifactStore
    from local_ai_hub.selected_pack_installer import compose_portable_stock_pack, install_managed_stock_pack_from_store

    pack = compose_portable_stock_pack(candidate["id"])
    with pytest.raises(PortablePackError, match="owner_busy"):
        install_managed_stock_pack_from_store(
            pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=candidate["id"],
            actual_capability=actual, artifact_store=ManagedArtifactStore(tmp_path / "cas"),
            model_root=str(tmp_path / "models"), runtime_root=str(tmp_path / "runtime"),
            prior_active_revision=None, owner_idle=lambda: False, register=lambda _: {},
            smoke=lambda *_: pytest.fail("A busy owner must prevent native smoke"),
            unregister=lambda _: True, activate=lambda *_: "active", restore_active=lambda _: True,
            qualification_state_dir=tmp_path, qualified_version=version, qualification_hardware=hardware,
            activation_authorized=True,
        )
    assert published["candidate_version"]["qualification_status"] == "qualified"
    assert published["activation_authorized"] is False
    assert len(published["candidate_version"]["benchmark_evidence"]) == 3
    store = RecipeCandidateStore(tmp_path)
    for request in owner.experiment_rows:
        assert store.find_experiment(request)["status"] == "verified_result"
    group_spec = {**base_spec, "methodology": {"id": "nomic-heldout-document-ndcg-v1", "repeat_count": 3}}
    group_id = canonical_experiment_identity(candidate, group_spec)
    group = store.find_experiment(group_id)
    assert group["outcome_claim"]["child_experiment_ids"] == sorted(owner.experiment_rows)
    assert len(group["verified_measurements"]) == 3
    from local_ai_hub.recipe_autotuning import plan_recipe_tuning

    tuning = plan_recipe_tuning(store, candidate, group_spec, quality_floor=0.85,
                                maximum_quality_spread=0.02, maximum_duration_ratio=1.1)
    # The legacy Nomic group does not bind retrieval metric, k and query count.
    # It cannot authorize embedding tuning without that evidence.
    assert tuning["baseline"]["status"] == "retrieval_evidence_required"
    assert tuning["baseline"]["id"] == group_id
    assert tuning["proposals"] == []
    assert published["candidate_version"]["qualification_review"]["review_sha256"] == report["review_sha256"]
    from local_ai_hub.recipe_qualification_signatures import export_signed_recipe, import_signed_recipe

    bundle = export_signed_recipe(tmp_path, published["candidate_version"]["version"])
    remote = tmp_path / "remote"
    remote.mkdir()
    with pytest.raises(ValueError, match="untrusted"):
        import_signed_recipe(remote, bundle, trusted_public_keys=())
    imported = import_signed_recipe(remote, bundle, trusted_public_keys=(bundle["signature"]["public_key"],))
    assert imported["activation_authorized"] is False
    stock_candidates = selected_stock_recipe_candidates("embedding")
    assert next(c for c in publication.owned_qualified_stock_candidates(
        remote, stock_candidates, trusted_public_keys=(bundle["signature"]["public_key"],),
    ) if c["id"] == candidate["id"])["qualification_status"] == "qualified"
    assert publication.owned_qualified_stock_candidates(remote, stock_candidates) == stock_candidates
    qualified = publication.owned_qualified_stock_candidates(tmp_path, stock_candidates)
    assert next(c for c in qualified if c["id"] == candidate["id"])["qualification_status"] == "qualified"
    changed = [{**c, "recipe": {**c["recipe"], "threads": 999}} for c in stock_candidates]
    assert all(c["qualification_status"] != "qualified" for c in publication.owned_qualified_stock_candidates(tmp_path, changed))
    # A fresh process can verify the signed version from disk without live observations.
    monkeypatch.setattr(publication, "_observations", {})
    assert next(c for c in publication.owned_qualified_stock_candidates(tmp_path, stock_candidates)
                if c["id"] == candidate["id"])["qualification_status"] == "qualified"
    with pytest.raises(ValueError, match="live_provenance_missing"):
        publication.publish_owned_nomic_recipe(tmp_path, hashes, **approval)


def test_recorded_review_requires_matching_store_outcomes(tmp_path):
    rows = observations()
    hashes = [save_observation(tmp_path, row) for row in rows]
    policy = {"minimum_quality": 0.85, "maximum_quality_spread": 0.02, "maximum_duration_ratio": 1.1}
    with pytest.raises(ValueError, match="record_mismatch"):
        review_recorded_nomic_observations(tmp_path, hashes, **policy)
    store = RecipeCandidateStore(tmp_path)
    for row, sha in zip(rows, hashes):
        store.record_experiment(row["candidate"], row["spec"], outcome={
            "status": "observed_unreviewed", "observation_sha256": sha,
            "quality_score": row["quality_score"], "duration_ms": row["duration_ms"],
            "terminal_sha256": row["terminal"]["terminal_sha256"],
        })
    report = review_recorded_nomic_observations(tmp_path, hashes, **policy)
    assert report["status"] == "eligible_for_review"
    assert report["publication_authorized"] is False
    with pytest.raises(ValueError, match="path_invalid"):
        review_recorded_nomic_observations(tmp_path, ["../bad", *hashes[:2]], **policy)
    path = tmp_path / "recipe-candidates" / "observations" / (hashes[0] + ".json")
    path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest_mismatch"):
        review_recorded_nomic_observations(tmp_path, hashes, **policy)
