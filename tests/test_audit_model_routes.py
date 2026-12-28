import os
import json
from pathlib import Path

import pytest

from tools import audit_model_routes
from tools.audit_model_routes import audit_routes


def test_basalt_receipt_audit_distinguishes_stat_validity_and_pins(tmp_path, monkeypatch):
    from local_ai_hub.basalt_distribution import STQ3_REFERENCE, WINDOWS_X64_V011

    proof = tmp_path / "proof.json"
    proof.write_text(json.dumps({"runtime_version": WINDOWS_X64_V011["version"],
                                 "pack": {"sha256": STQ3_REFERENCE["sha256"]},
                                 "engine": {"sha256": WINDOWS_X64_V011["engine_sha256"]}}), encoding="utf-8")
    config = {"basalt": {"enabled": True, "executable": str(tmp_path / "engine"),
                         "python": str(tmp_path / "python"), "models": {
        STQ3_REFERENCE["logical_model"]: {"pack": str(tmp_path / "pack"), "alias": "fixture", "identity_proof": str(proof)},
    }}}
    monkeypatch.setattr("local_ai_hub.basalt_identity.valid_basalt_artifact_proof", lambda *_: True)
    def audit():
        return audit_model_routes.audit_basalt_readiness(config, verify_receipts=True)[STQ3_REFERENCE["logical_model"]]
    assert audit()["receipt_stat_valid"] and audit()["pinned_identity_matches"]
    assert not audit()["identity_verified"] and not audit()["runtime_verified"]
    data = json.loads(proof.read_text(encoding="utf-8"))
    data["pack"]["sha256"] = "0" * 64
    proof.write_text(json.dumps(data), encoding="utf-8")
    assert audit()["receipt_stat_valid"] and audit()["pinned_identity_matches"] is False
    proof.write_bytes(b"x" * 262145)
    assert audit()["receipt_stat_valid"] is False


def test_basalt_readiness_checks_exact_configured_assets(tmp_path):
    exe, python, proof, stq4 = (tmp_path / name for name in ("engine", "python", "proof", "stq4.basalt"))
    for path in (exe, python, proof, stq4):
        path.touch()
    config = {"basalt": {"enabled": True, "executable": str(exe), "python": str(python), "models": {
        "basalt:qwen4-35b-a3b-stq3": {"pack": str(tmp_path / "stq3.basalt"), "alias": "stq3",
                                     "identity_proof": str(proof)},
    }}}
    row = audit_model_routes.audit_basalt_readiness(config)["basalt:qwen4-35b-a3b-stq3"]
    assert row["missing"] == ["pack"]
    assert row["identity_verified"] is False and row["runtime_verified"] is False


def test_route_audit_reports_missing_assets_and_foreground_primary(tmp_path):
    proof = tmp_path / "proof.json"
    proof.write_text("{}", encoding="utf-8")
    report = audit_routes({
        "models": {"primary": "foreground", "fast_code": "fast"},
        "basalt": {"models": {"foreground": {"pack": str(tmp_path / "missing.basalt"),
                                           "identity_proof": str(proof)}}},
        "preprocessing": {"model": "prep"},
    })
    assert report["roles"]["fast_code"] == "fast"
    assert report["benchmark_default"] == "foreground"
    assert report["benchmark_configured_roles"]["fast_code"]["model"] == "fast"
    assert report["foreground"]["code"]["model"] == "fast"
    assert all(report["foreground"][kind]["model"] == "foreground"
               for kind in ("review", "general", "reasoning"))
    assert report["basalt_assets"]["foreground"] == {"pack_exists": False, "identity_proof_exists": True}
    assert report["scope"] == "configuration_and_file_presence_only"


def test_preprocessing_inventory_requires_one_complete_root(tmp_path, monkeypatch):
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    monkeypatch.setattr(audit_model_routes, "preprocessing_asset_specs", lambda *_: {
        "target": ("target.gguf", 3, "unused"), "draft": ("draft.gguf", 2, "unused"),
    })
    monkeypatch.setattr(audit_model_routes, "preprocessing_model_roots", lambda *_: [first, second])
    (first / "target.gguf").write_bytes(b"abc")
    (second / "draft.gguf").write_bytes(b"ab")
    config = {"preprocessing": {"model": "target"}}
    report = audit_model_routes.audit_preprocessing_assets(config)
    assert report["status"] == "no_common_complete_root"
    assert report["first_size_matching_root"] is None
    (first / "draft.gguf").write_bytes(b"ab")
    report = audit_model_routes.audit_preprocessing_assets(config)
    assert report["complete_roots"] == [str(first)]
    assert report["first_size_matching_root"] == str(first)
    assert report["identity_verified"] is False


def test_preprocessing_inventory_groups_hardlinks(tmp_path, monkeypatch):
    roots = [tmp_path / name for name in ("first", "linked", "separate")]
    for root in roots:
        root.mkdir()
    (roots[0] / "model.gguf").write_bytes(b"abc")
    os.link(roots[0] / "model.gguf", roots[1] / "model.gguf")
    (roots[2] / "model.gguf").write_bytes(b"abc")
    monkeypatch.setattr(audit_model_routes, "preprocessing_asset_specs", lambda *_: {
        "target": ("model.gguf", 3, "unused"),
    })
    monkeypatch.setattr(audit_model_routes, "preprocessing_model_roots", lambda *_: roots)
    report = audit_model_routes.audit_preprocessing_assets({"preprocessing": {"model": "target"}})
    groups = report["roles"]["target"]["file_identity_groups"]
    assert groups == [[str(roots[0]), str(roots[1])], [str(roots[2])]]


def test_preprocessing_inventory_preserves_worker_precedence_and_checks_one_stat(tmp_path, monkeypatch):
    from local_ai_hub import background_gpu

    preferred, alternate = tmp_path / "z-explicit", tmp_path / "a-default"
    preferred.mkdir()
    alternate.mkdir()
    (preferred / "model.gguf").write_bytes(b"abc")
    os.link(preferred / "model.gguf", alternate / "model.gguf")
    roots = [preferred, alternate, preferred]
    entries = {"target": ("model.gguf", 3, "unused")}
    for owner in (audit_model_routes, background_gpu):
        monkeypatch.setattr(owner, "preprocessing_asset_specs", lambda *_: entries)
        monkeypatch.setattr(owner, "preprocessing_model_roots", lambda *_: roots)

    observed = []
    original_stat = Path.stat
    original_lstat = Path.lstat

    def counted_stat(path, *args, **kwargs):
        if path.name == "model.gguf" and kwargs.get("follow_symlinks", True):
            observed.append((path, True))
        return original_stat(path, *args, **kwargs)

    def counted_lstat(path):
        if path.name == "model.gguf":
            observed.append((path, False))
        return original_lstat(path)

    monkeypatch.setattr(Path, "stat", counted_stat)
    monkeypatch.setattr(Path, "lstat", counted_lstat)
    config = {"preprocessing": {"model": "target"}}
    report = audit_model_routes.audit_preprocessing_assets(config)
    assert observed == [(preferred / "model.gguf", False), (alternate / "model.gguf", False)]
    assert report["complete_roots"] == [str(alternate), str(preferred)]  # old list contract
    assert report["first_size_matching_root"] == str(preferred)
    assert report["roles"]["target"]["file_identity_groups"] == [[str(preferred), str(alternate)]]
    assert report["identity_verified"] is False
    # Compare against the actual worker's read-only size gate, not a second
    # interpretation of the diagnostic's ordering.
    selected = background_gpu._local_preprocessing_artifacts(config, "target")
    assert selected == (preferred, entries)


def test_preprocessing_inventory_rejects_nonordinary_paths_and_wrong_size(tmp_path, monkeypatch):
    from local_ai_hub import background_gpu

    root_names = ("link", "directory", "wrong-size", "missing", "valid")
    roots = [tmp_path / name for name in root_names]
    for root in roots:
        root.mkdir()
    outside = tmp_path / "outside.gguf"
    outside.write_bytes(b"abc")
    try:
        (roots[0] / "model.gguf").symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("fixture symlink creation unavailable")
    (roots[1] / "model.gguf").mkdir()
    (roots[2] / "model.gguf").write_bytes(b"ab")
    (roots[4] / "model.gguf").write_bytes(b"abc")

    entries = {"target": ("model.gguf", 3, "unused")}
    for owner in (audit_model_routes, background_gpu):
        monkeypatch.setattr(owner, "preprocessing_asset_specs", lambda *_: entries)
        monkeypatch.setattr(owner, "preprocessing_model_roots", lambda *_: roots)
    config = {"preprocessing": {"model": "target"}}
    report = audit_model_routes.audit_preprocessing_assets(config)
    assert report["first_size_matching_root"] == str(roots[4])
    assert report["complete_roots"] == [str(roots[4])]
    assert report["roles"]["target"]["size_matching_roots"] == [str(roots[4])]
    assert report["identity_verified"] is False
    assert background_gpu._local_preprocessing_artifacts(config, "target") == (roots[4], entries)


def test_benchmark_default_skips_retired_primary(monkeypatch):
    monkeypatch.setenv("COMPUTERNAME", "AdamPC")
    report = audit_routes({"models": {"primary": "qwen2.5-coder:3b", "fast_code": "fast"}})
    assert report["benchmark_default"] == "fast"
    assert report["benchmark_configured_roles"]["primary"]["retired_on_host"] is True


def test_candidate_inventory_does_not_change_config(monkeypatch):
    config = {"preprocessing": {"model": "active", "cascade_enabled": True, "draft_model": "draft"}}

    def inspect(candidate):
        assert candidate["preprocessing"]["model"] == "alternative"
        assert candidate["preprocessing"]["cascade_enabled"] is False
        return {"status": "fixture"}

    monkeypatch.setattr(audit_model_routes, "audit_preprocessing_assets", inspect)
    result = audit_model_routes.audit_preprocessing_candidate(config, "alternative")
    assert result["assets"]["status"] == "fixture"
    assert config["preprocessing"]["model"] == "active"
    assert config["preprocessing"]["cascade_enabled"] is True
