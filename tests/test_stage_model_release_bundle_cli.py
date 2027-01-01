import json
from pathlib import Path

import pytest

from tools import stage_model_release_bundle as cli


def test_model_bundle_cli_stages_only_with_explicit_authorization(tmp_path, monkeypatch, capsys):
    root = tmp_path / "models"
    root.mkdir()
    manifest = tmp_path / "manifest.json"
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
    seen = {}
    monkeypatch.setattr(cli, "MODEL_ROOT", root)
    monkeypatch.setattr(cli, "ManagedArtifactStore", lambda path: seen.setdefault("store_root", path))
    monkeypatch.setattr(cli, "stage_model_release_bundle_members", lambda raw, **kwargs: (
        seen.update(raw=raw, **kwargs)
        or {"status": "content_verified_pending_local_qualification", "activation_allowed": False}
    ))

    from tools import recipe_discovery

    assert recipe_discovery.main([
        "--stage-model-release-bundle", str(request_path), "--authorize-staging",
    ]) == 0
    assert seen["raw"] == b"pinned manifest bytes"
    assert seen["source_locations"] == {"fixture.gguf": str(source)}
    assert seen["store_root"] == root / "artifact-cas"
    assert json.loads(capsys.readouterr().out)["activation_allowed"] is False


@pytest.mark.parametrize("field,value", [
    ("staging_authorized", False),
    ("source_locations", {"fixture.gguf": "C:/outside/fixture.gguf"}),
    ("artifact_store_root", "C:/outside/cas"),
])
def test_model_bundle_cli_rejects_unauthorized_or_noncanonical_paths(tmp_path, monkeypatch, field, value):
    root = tmp_path / "models"
    root.mkdir()
    source = root / "fixture.gguf"
    source.write_bytes(b"fixture")
    manifest = tmp_path / "manifest.json"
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
    monkeypatch.setattr(cli, "MODEL_ROOT", root)

    with pytest.raises(cli.BundleStageCLIError):
        cli.stage_request(request_path, staging_authorized=staging_authorized)
