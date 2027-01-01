import base64
import hashlib
import json

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from local_ai_hub import recipe_cpu_preprocessing_owner as native
from local_ai_hub import recipe_preprocessing_campaign as campaign
from local_ai_hub.recipe_preprocessing_benchmark import METHOD
from local_ai_hub.selected_pack_installer import selected_stock_recipe_candidates


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    candidate = next(c for c in selected_stock_recipe_candidates("preprocessing")
                     if c["id"] == "gemma-cpu-short-4k")
    cases = [{"id": "case1", "language": "cs", "source": "Alpha", "phase": "cold",
              "messages": [{"role": "user", "content": "Alpha"}], "expected": {"name": "Alpha"},
              "evidence": [{"start": 0, "end": 5, "quote": "Alpha", "field": "name"}]}]
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    spec = {"role": "preprocessing", "workload": {"suite_id": "grounded-fixture",
            "data_sha256": digest({"cases": cases, "output_schema": schema})},
            "seed": 7, "methodology": {"id": METHOD}, "config": candidate["recipe"]}
    arms = {"baseline": {"candidate": candidate, "spec": spec},
            "candidate": {"candidate": candidate, "spec": {**spec, "config": {"threads": 2}}}}
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(campaign, "_key", lambda *_args, **_kwargs: key)
    monkeypatch.setattr(campaign, "_observed_portable_requirements", lambda _hardware: {
        "os": "windows", "architecture": "amd64", "isa_features": ["avx2"],
        "minimum_logical_cores": 4, "minimum_physical_ram_bytes": 8 * 1024 ** 3,
    })

    class FakeOwner:
        def __init__(self):
            self.active = None
            self.calls = []

        def admit(self, candidate, spec, experiment_id):
            self.active = experiment_id
            return True

        def current(self, experiment_id):
            return self.active == experiment_id

        def execute(self, prompt, arm, experiment_id):
            self.calls.append(arm)
            spec = arms[arm]["spec"]
            return {"identity": {"artifact_sha256": candidate["model_identity"]["sha256"],
                    "runtime_sha256": candidate["runtime_identity"]["closure_sha256"],
                    "hardware_sha256": "a" * 64, "generation_sha256": digest(spec["config"])},
                    "input_sha256": digest(prompt), "text": '{"name":"Alpha"}', "complete": True,
                    "elapsed_ms": 10 if arm == "baseline" else 8, "output_tokens": 2,
                    "ram_bytes": 100, "vram_bytes": 0, "ttft_ms": 2}

        def close(self):
            self.active = None
            return True

    monkeypatch.setattr(native, "CpuPreprocessingOwner", FakeOwner)
    return tmp_path, FakeOwner(), arms, {"cases": cases, "output_schema": schema,
                                       "hardware_sha256": "a" * 64, "repetitions": 3}


def test_discovery_prepares_pinned_campaign_without_execution(inputs, tmp_path):
    from local_ai_hub.http_routes_post import build_recipe_discovery_response
    from tools.recipe_discovery import _read_input

    _, _, arms, args = inputs
    candidate, spec = arms["baseline"]["candidate"], arms["baseline"]["spec"]
    suite = {**spec["workload"], "seed": spec["seed"], "methodology": spec["methodology"], "quality_floor": 0.9}
    payload = {"role": "preprocessing", "candidates": [candidate], "benchmark_suite": suite,
               "hardware": {"capabilities": {"cpu": True},
                            "static_capabilities": {"os": "windows", "architecture": "amd64"}}}
    initial = build_recipe_discovery_response(payload)
    schedule = initial["benchmark"]["candidate_schedules"][0]["schedule"]
    choice = next(row for row in schedule if row["parameters"] == {"threads": 2})
    payload["preprocessing_campaign_plan"] = {
        "candidate_id": candidate["id"], "experiment_id": choice["experiment_id"], **args,
    }
    path = tmp_path / "discovery.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    for result in (build_recipe_discovery_response(payload), _read_input(str(path))):
        prepared = result["preprocessing_campaign_plan"]
        request = prepared["request"]
        assert request["arms"]["baseline"]["spec"] == spec
        assert request["arms"]["candidate"]["spec"]["config"] == {"threads": 2}
        assert request["campaign_id"] == campaign.preprocessing_campaign_identity(arms={
            "baseline": {"candidate": candidate, "spec": spec},
            "candidate": {"candidate": candidate, "spec": request["arms"]["candidate"]["spec"]},
        }, **args)
        assert prepared["execution_authorized"] is False
        assert "stage_receipt_sha256" in prepared["operator_fields_required"]
    payload["preprocessing_campaign_plan"]["experiment_id"] = "0" * 64
    with pytest.raises(ValueError, match="experiment_missing"):
        build_recipe_discovery_response(payload)


def test_signed_campaign_review_publish_and_replay(inputs, monkeypatch):
    state, owner, arms, args = inputs
    identity = campaign.preprocessing_campaign_identity(arms, **args)
    with pytest.raises(ValueError, match="authorization_required"):
        campaign.run_preprocessing_campaign(state, owner, arms, authorized_campaign_id="wrong", **args)
    result = campaign.run_preprocessing_campaign(state, owner, arms, authorized_campaign_id=identity, **args)
    assert len(result["receipt_sha256"]) == 3
    assert owner.calls == ["baseline", "candidate"] * 3
    thresholds = {"minimum_quality_score": 0.9, "maximum_quality_regression": 0.01,
                  "minimum_repeats": 3, "maximum_completion_time_ms": 11,
                  "maximum_duration_cv": 0.05, "minimum_speedup_ratio": 1.1}
    report = campaign.review_preprocessing_campaign(state, arms, thresholds=thresholds, **args)
    assert report["decision"]["promotion_ready"] is True
    with pytest.raises(ValueError, match="review_authorization_required"):
        campaign.publish_preprocessing_campaign(state, arms, thresholds=thresholds,
                                                authorized_review_sha256="wrong", **args)
    published = campaign.publish_preprocessing_campaign(state, arms, thresholds=thresholds,
                                                        authorized_review_sha256=report["review_sha256"], **args)
    assert published["publication"]["candidate"]["recipe"]["threads"] == 2
    from local_ai_hub.recipe_qualification_signatures import export_signed_recipe, validate_signed_recipe_bundle
    from cryptography.hazmat.primitives import serialization
    bundle = export_signed_recipe(state, published["publication"]["candidate"]["version"])
    from local_ai_hub.recipe_qualification_signatures import _key as signing_key
    public = base64.b64encode(signing_key(state, create=False).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    assert validate_signed_recipe_bundle(bundle, trusted_public_keys=(public,))["recipe"]["threads"] == 2
    from local_ai_hub.recipe_preprocessing_publication import qualified_preprocessing_candidates
    from local_ai_hub.recipe_stock_command import resolve_stock_recipe_profile
    from local_ai_hub.recipe_candidate_store import canonical_experiment_identity
    base = arms["candidate"]["candidate"]
    version = published["publication"]["candidate"]["version"]
    hardware = {"static_capabilities": {"os": "Windows", "architecture": "amd64",
                "cpu_isa_flags": ["avx2"], "logical_cpu_threads": 4,
                "installed_physical_ram_bytes": 8 * 1024 ** 3}}
    projected = qualified_preprocessing_candidates(state, [base], hardware, preferred_version=version)[0]
    assert projected["recipe"]["threads"] == 2
    assert projected["qualification_evidence"] == version
    assert projected["activation_authorized"] is False
    spec = {**arms["baseline"]["spec"], "config": projected["recipe"]}
    experiment_id = canonical_experiment_identity(projected, spec)
    profile = resolve_stock_recipe_profile(projected, spec, experiment_id,
                                          authorized_experiment_id=experiment_id)
    assert profile["route_settings"]["threads"] == 2
    incompatible = {"static_capabilities": {**hardware["static_capabilities"], "cpu_isa_flags": []}}
    from local_ai_hub import http_routes_post, state_paths
    from tools import recipe_discovery as cli
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda _config, create=False: state)
    request = {"role": "preprocessing", "candidate_catalog": "selected_stock_models",
               "hardware": hardware, "qualified_recipe_version": version}
    api_plan = http_routes_post.build_recipe_discovery_response(request, config={})
    assert api_plan["baseline"]["candidate_id"] == base["id"]
    request_file = state / "request.json"
    request_file.write_text(json.dumps(request), encoding="utf-8")
    cli_plan = cli._read_input(str(request_file), state_dir=str(state))
    assert cli_plan["baseline"]["candidate_id"] == base["id"]
    from local_ai_hub import recipe_stock_installation as installation, selected_pack_installer as packs
    hardware["capabilities"] = {"cpu": True}
    hardware["available_resources"] = {"ram_mib": 8192}
    actual = {"platform": "windows", "architecture": "x86_64", "backend": "cpu",
              "vendor": "cpu", "family": "x86_64", "driver_major": None}
    inventory = dict(hardware=hardware, hardware_ceiling={"ram_mib": 8192}, actual_capabilities=[actual])
    plan = installation.plan_qualified_stock_installation(state, "preprocessing", **inventory)
    assert plan["qualified_version"] == version
    assert plan["recipe"]["threads"] == 2
    packs._authorize_local_qualified_pack(base["id"], state_dir=state, version=version,
        trusted_public_keys=(), hardware=hardware, activation_authorized=True)
    transaction = dict(artifact_store=None, model_root="models", runtime_root="runtime",
        prior_active_revision=None, owner_idle=lambda: True, register=lambda _: {},
        unregister=lambda _: True, activate=lambda *_: "active", restore_active=lambda _: True,
        expected_plan_sha256=plan["plan_sha256"], install_authorized=True, activation_authorized=True)
    with pytest.raises(packs.PortablePackError, match="registry_adapter_required"):
        installation.install_qualified_stock_recipe(state, "preprocessing", **inventory, **transaction)
    calls = []
    from types import SimpleNamespace
    from local_ai_hub import recipe_stock_command as commands, selected_stock_packs as stock
    runtime_digest = stock._profile(base["id"])["runtime"]["executable_sha256"]
    stage = SimpleNamespace(profile_id=base["id"], members=[
        SimpleNamespace(kind="runtime", sha256=runtime_digest, destination="server.exe")])
    def smoke_factory(executable, candidate, spec, identity, **kwargs):
        assert executable == "server.exe" and candidate["recipe"]["threads"] == 2
        assert spec["config"] == candidate["recipe"]
        assert kwargs["authorized_experiment_id"] == identity
        return lambda _stage, timeout: {"status": "passed", "timeout": timeout}
    monkeypatch.setattr(commands, "create_recipe_stock_smoke", smoke_factory)
    monkeypatch.setattr(packs, "serialize_stage_receipt", lambda _: (b"stage", "a" * 64))
    monkeypatch.setattr(installation, "_record_evidence", lambda *_: None)
    def install_stub(_raw, **kwargs):
        smoke = kwargs["smoke"](stage, 30)
        assert smoke == {"status": "passed", "timeout": 30, "qualified_version": version,
                         "recipe_sha256": digest(plan["recipe"])}
        calls.append(kwargs["register"]("stage"))
        assert kwargs["qualified_version"] == version
        return "receipt"
    monkeypatch.setattr(installation, "install_managed_stock_pack_from_store", install_stub)
    monkeypatch.setattr(installation, "_record_install_receipt", lambda *_: None)
    def register_qualified(stage, candidate, qualified_version):
        assert (stage, candidate["recipe"]["threads"], qualified_version) == ("stage", 2, version)
        return {"model_id": "m", "runtime_id": "r", "recipe_id": "q"}
    from local_ai_hub.recipe_cpu_smoke_admission import CpuStockSmokeAdmission
    gate = CpuStockSmokeAdmission(scheduler=None, profile_id=base["id"], manifest_sha256=plan["manifest_sha256"],
                                 required_memory_bytes=1024, cpu_threads=2, authority_current=lambda: True)
    monkeypatch.setattr(gate, "run", lambda runner, stage, timeout: runner(stage, timeout))
    assert installation.install_qualified_stock_recipe(state, "preprocessing", **inventory,
        **transaction, register_qualified=register_qualified, cpu_admission=gate) == "receipt"
    assert len(calls) == 1
    assert qualified_preprocessing_candidates(state, [base], incompatible) == [base]
    with pytest.raises(ValueError, match="incompatible_or_unavailable"):
        qualified_preprocessing_candidates(state, [base], incompatible, preferred_version=version)
    with pytest.raises(ValueError, match="already_claimed"):
        campaign.run_preprocessing_campaign(state, owner, arms, authorized_campaign_id=identity, **args)
    assert len(owner.calls) == 6


def test_tampering_and_partial_campaign_fail_closed(inputs):
    state, owner, arms, args = inputs
    identity = campaign.preprocessing_campaign_identity(arms, **args)
    campaign.run_preprocessing_campaign(state, owner, arms, authorized_campaign_id=identity, **args)
    receipt = state / "recipe-preprocessing-campaigns" / identity / "1.json"
    envelope = json.loads(receipt.read_bytes())
    envelope["body"]["measurements"]["candidate"]["quality_score"] = 0.5
    receipt.write_bytes(campaign._raw(envelope))
    with pytest.raises(ValueError, match="verification_failed"):
        campaign._campaign_evidence(state, arms, **args)
    receipt.unlink()
    with pytest.raises(ValueError, match="missing_or_invalid"):
        campaign._campaign_evidence(state, arms, **args)
