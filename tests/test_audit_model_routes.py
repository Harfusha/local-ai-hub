import os

from tools import audit_model_routes
from tools.audit_model_routes import audit_routes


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
    (first / "draft.gguf").write_bytes(b"ab")
    report = audit_model_routes.audit_preprocessing_assets(config)
    assert report["complete_roots"] == [str(first)]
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
