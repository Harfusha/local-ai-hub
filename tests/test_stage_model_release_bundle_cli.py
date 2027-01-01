import json
from pathlib import Path

import pytest

from tools import stage_model_release_bundle as cli


def test_model_bundle_cli_stages_only_with_explicit_authorization(tmp_path, monkeypatch, capsys):
    root = tmp_path / "models"
    root.mkdir()
    manifest = root / "manifest.json"
    manifest.write_bytes(b"pinned manifest bytes")
    source = root / "fixture.gguf"
    source.write_bytes(b"fixture model bytes")
    request_path = tmp_path / "request.json"
    request = {
        "manifest_path": str(manifest),
        "manifest_sha256": "a" * 64,
        "source_locations": {"fixture.gguf": str(source)},
        "artifact_store_root": str(root / "artifact-cas"),
    }
    request_path.write_text(json.dumps(request), encoding="utf-8")
    from local_ai_hub import model_release_bundle_staging

    seen = {}
    monkeypatch.setattr(model_release_bundle_staging, "MODEL_ROOT", root)
    monkeypatch.setattr(model_release_bundle_staging, "stage_model_release_bundle_from_paths", lambda **kwargs: (
        seen.update(kwargs)
        or {"status": "content_verified_pending_local_qualification", "activation_allowed": False}
    ))

    from tools import recipe_discovery

    assert recipe_discovery.main([
        "--stage-model-release-bundle", str(request_path), "--authorize-staging",
    ]) == 0
    assert seen == {
        "manifest_path": str(manifest), "manifest_sha256": "a" * 64,
        "source_locations": {"fixture.gguf": str(source)},
        "artifact_store_root": str(root / "artifact-cas"), "staging_authorized": True,
    }
    assert json.loads(capsys.readouterr().out)["activation_allowed"] is False


@pytest.mark.parametrize("field,value", [
    ("staging_authorized", False),
    ("source_locations", {"fixture.gguf": "C:/outside/fixture.gguf"}),
    ("artifact_store_root", "C:/outside/cas"),
    ("manifest_path", "C:/outside/manifest.json"),
])
def test_model_bundle_cli_rejects_unauthorized_or_noncanonical_paths(tmp_path, monkeypatch, field, value):
    root = tmp_path / "models"
    root.mkdir()
    source = root / "fixture.gguf"
    source.write_bytes(b"fixture")
    manifest = root / "manifest.json"
    manifest.write_bytes(b"manifest")
    request = {
        "manifest_path": str(manifest),
        "manifest_sha256": "a" * 64,
        "source_locations": {"fixture.gguf": str(source)},
        "artifact_store_root": str(root / "cas"),
    }
    staging_authorized = True
    if field == "staging_authorized":
        staging_authorized = value
    else:
        request[field] = value
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps(request), encoding="utf-8")
    from local_ai_hub import model_release_bundle_staging
    monkeypatch.setattr(model_release_bundle_staging, "MODEL_ROOT", root)

    with pytest.raises(cli.BundleStageCLIError):
        cli.stage_request(request_path, staging_authorized=staging_authorized)
