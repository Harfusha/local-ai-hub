from pathlib import Path

import pytest

from local_ai_hub.magnitude_provider import MagnitudeRoute


MODEL = "magnitude:nemochonk-nano-95b-a7b-iq2-xxs"
REVISION = "b99721efdfe499cb2bd82ef70085ea26277194a2"
SHA256 = "94871ab5ac1f5dee757dd244dbf304eb9788f3568918d660b581b0c8ea8a5988"


def _candidate_config(root: Path) -> dict:
    model_store = root / "models"
    model_store.mkdir()
    model_path = model_store / "NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf"
    model_path.write_bytes(b"candidate identity is checked by provider preflight")
    runtime = root / "runtime"
    runtime.mkdir()
    executable = runtime / "magnitude.exe"
    executable.write_bytes(b"isolated runtime placeholder")
    installation = runtime / "installation.json"
    installation.write_text("{}", encoding="utf-8")
    return {"magnitude": {
        "enabled": True,
        "model": MODEL,
        "model_path": str(model_path),
        "revision": REVISION,
        "sha256": SHA256,
        "executable": str(executable),
        "installation": str(installation),
        "model_store": str(model_store),
        "cache_root": str(root / "cache"),
        "port": 18080,
        "context_tokens": 131072,
        "vram_cap_bytes": 13 * 1024**3,
        "vram_reserve_mib": 1024,
        "host_reserve_bytes": 6 * 1024**3,
        "gpu_index": 0,
    }}


def test_selected_profile_is_inert_until_explicitly_enabled():
    assert MagnitudeRoute.from_config({"magnitude": {"enabled": False}}) is None
    assert MagnitudeRoute.from_config({}) is None


def test_selected_iq2_profile_resolves_exact_pinned_route(tmp_path):
    config = _candidate_config(tmp_path)
    route = MagnitudeRoute.from_config(config)

    assert route is not None
    assert route.model == MODEL
    assert route.revision == REVISION
    assert route.sha256 == SHA256
    assert route.context == 131072
    assert route.vram_cap_bytes == 13 * 1024**3
    assert route.model_path.is_relative_to(route.model_store)


@pytest.mark.parametrize("field,value", [
    ("model", ""),
    ("sha256", "not-a-sha256"),
    ("revision", "not-a-revision"),
])
def test_selected_profile_rejects_malformed_identity(tmp_path, field, value):
    config = _candidate_config(tmp_path)
    config["magnitude"][field] = value

    with pytest.raises(ValueError, match="exact model identity"):
        MagnitudeRoute.from_config(config)


def test_selected_profile_rejects_model_outside_canonical_store(tmp_path):
    config = _candidate_config(tmp_path)
    outside = tmp_path / "outside.gguf"
    outside.write_bytes(b"duplicate or misplaced model")
    config["magnitude"]["model_path"] = str(outside)

    with pytest.raises(ValueError, match="configured model store"):
        MagnitudeRoute.from_config(config)
