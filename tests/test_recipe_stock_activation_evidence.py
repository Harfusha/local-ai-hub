import json
from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_stock_activation_evidence as evidence


def test_observation_rejects_modified_content(tmp_path):
    row = {"terminal": {"value": 1}}
    digest = evidence._digest(row)
    root = tmp_path / "recipe-candidates" / "observations"
    root.mkdir(parents=True)
    path = root / (digest + ".json")
    path.write_text(json.dumps(row, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    assert evidence._observation(tmp_path, digest) == row
    path.write_text('{"terminal":{"value":2}}', encoding="utf-8")
    with pytest.raises(ValueError, match="observation_digest"):
        evidence._observation(tmp_path, digest)


def test_preview_requires_signed_review_and_current_native_runtime(tmp_path, monkeypatch):
    from local_ai_hub import config, nomic_managed_owner, nomic_retrieval_config
    from local_ai_hub import recipe_candidate_store, recipe_installed_pack_evidence
    from local_ai_hub import recipe_nomic_review, recipe_qualification_signatures, recipe_stock_activation, state_paths

    config_path = tmp_path / "config.toml"
    config_path.write_text("# fixture", encoding="utf-8")
    hashes = []
    root = tmp_path / "recipe-candidates" / "observations"
    root.mkdir(parents=True)
    for i in range(3):
        row = {"terminal": {"cpu_runtime_receipt": {"run": i}}}
        digest = evidence._digest(row)
        (root / (digest + ".json")).write_bytes(json.dumps(row, sort_keys=True, separators=(",", ":")).encode())
        hashes.append(digest)
    review = {"status": "eligible_for_review", "observation_sha256": hashes, "policy": {}}
    record = {"version": "version", "candidate_id": "nomic-notebook-cpu-batch8-t4",
              "qualification_review": review}
    runtime = SimpleNamespace(runtime_fingerprint="fp", runtime_manifest_sha256="manifest",
                              host_fingerprint="host", cpu_capabilities_sha256="caps",
                              engine_sha256="engine", loaded_modules=())
    stage = SimpleNamespace(profile_id=record["candidate_id"], members=[
        SimpleNamespace(kind="model", destination=str(tmp_path / "models" / "model.gguf")),
        SimpleNamespace(kind="runtime", destination=str(tmp_path / "runtime" / "llama-server.exe")),
    ])
    install = SimpleNamespace(profile_id=stage.profile_id, stage_receipt_sha256="stage")
    native = {"runtime_fingerprint": "fp", "runtime_manifest_sha256": "manifest",
              "host_fingerprint": "host", "cpu_capabilities_sha256": "caps",
              "cpu_capabilities": {}, "root": tmp_path / "runtime"}
    monkeypatch.setattr(config, "load_config", lambda *a, **k: {})
    monkeypatch.setattr(config, "runtime_override_revision", lambda _: "revision")
    monkeypatch.setattr(state_paths, "configured_state_dir", lambda *a, **k: tmp_path)
    monkeypatch.setattr(recipe_candidate_store, "RecipeCandidateStore",
                        lambda _: SimpleNamespace(list_versions=lambda: [record]))
    monkeypatch.setattr(recipe_qualification_signatures, "verify_recipe_record", lambda *a, **k: True)
    monkeypatch.setattr(recipe_nomic_review, "review_recorded_nomic_observations", lambda *a, **k: review)
    monkeypatch.setattr(nomic_retrieval_config, "parse_nomic_cpu_runtime_receipt", lambda _: runtime)
    monkeypatch.setattr(evidence, "_read_evidence", lambda *a: b"{}")
    monkeypatch.setattr(evidence, "ManagedInstallReceipt", lambda **k: install)
    monkeypatch.setattr(evidence, "serialize_managed_install_receipt", lambda _: (b"{}", "install"))
    monkeypatch.setattr(evidence, "parse_stage_receipt", lambda *a, **k: stage)
    monkeypatch.setattr(nomic_managed_owner, "observe_nomic_cpu_runtime", lambda _: native)
    monkeypatch.setattr(evidence, "compose_portable_stock_pack", lambda _: SimpleNamespace(manifest_bytes=b"pack"))
    monkeypatch.setattr(evidence, "selected_stock_recipe_candidates", lambda _: [{"id": stage.profile_id}])
    verified = []
    monkeypatch.setattr(recipe_installed_pack_evidence, "verify_recipe_pack", lambda *a, **k: verified.append(k))
    monkeypatch.setattr(evidence, "plan_local_qualified_stock_installation", lambda *a, **k: {
        "plan": {"plan_sha256": "plan", "qualified_version": "version", "actual_capability": {}},
        "hardware_evidence": {"static_capabilities": {"installed_physical_ram_bytes": 1024 ** 3}}})
    monkeypatch.setattr(recipe_stock_activation, "project_qualified_nomic_cpu_config",
                        lambda **kw: {"receipt": kw["cpu_runtime_receipt"], "pending": True})
    args = dict(qualified_version="version", install_receipt_sha256="install",
                expected_plan_sha256="plan", url="http://127.0.0.1:19091")
    from local_ai_hub.http_routes_post import build_recipe_discovery_response

    request = {"local_qualified_nomic_cpu_preview": True, "verify_local_files": True, **args}
    response = build_recipe_discovery_response(request, config={"_config_path": str(config_path)})
    assert response["pending"] is True
    with pytest.raises(ValueError, match="request_invalid"):
        build_recipe_discovery_response({**request, "verify_local_files": False}, config={})
    with pytest.raises(ValueError, match="url"):
        evidence.preview_owned_nomic_cpu_config(config_path, tmp_path, **{**args, "url": "https://example.com"})
    assert len(verified) == 1
    native["host_fingerprint"] = "different"
    with pytest.raises(ValueError, match="native_runtime"):
        evidence.preview_owned_nomic_cpu_config(config_path, tmp_path, **args)
    monkeypatch.setattr(recipe_qualification_signatures, "verify_recipe_record", lambda *a, **k: False)
    with pytest.raises(ValueError, match="signature"):
        evidence.preview_owned_nomic_cpu_config(config_path, tmp_path, **args)


def test_owned_apply_requires_authorization_and_revalidates_inputs(tmp_path, monkeypatch):
    from local_ai_hub import recipe_stock_activation

    calls = []
    monkeypatch.setattr(evidence, "_owned_nomic_cpu_projection_inputs",
                        lambda *a, **k: ({"projection_sha256": "p"}, {"state_dir": tmp_path}))
    monkeypatch.setattr(recipe_stock_activation, "apply_qualified_nomic_cpu_config",
                        lambda *a, **k: calls.append(k) or {"status": "pending_activation"})
    with pytest.raises(ValueError, match="authorization"):
        evidence.apply_owned_nomic_cpu_config(tmp_path / "config", tmp_path,
                                              expected_projection_sha256="p", settings_write_authorized=False)
    assert not calls
    result = evidence.apply_owned_nomic_cpu_config(tmp_path / "config", tmp_path,
                                                 expected_projection_sha256="p", settings_write_authorized=True)
    assert result["status"] == "pending_activation"
    assert calls == [{"expected_projection_sha256": "p", "settings_write_authorized": True, "state_dir": tmp_path}]
