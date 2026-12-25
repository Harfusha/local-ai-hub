import json
from types import SimpleNamespace

import pytest

from local_ai_hub import hardware


def _rocm_cards(monkeypatch, *cards):
    # ROCm's product name and PCI model identifier can appear in either order.
    monkeypatch.setattr(hardware.shutil, "which", lambda name: name if name == "rocm-smi" else None)
    sample = {f"card{i}": card for i, card in enumerate(cards)}
    monkeypatch.setattr(hardware, "_run", lambda *_args, **_kwargs: SimpleNamespace(
        returncode=0, stdout=json.dumps(sample),
    ))
    return hardware._amd()


@pytest.mark.parametrize("requested,expected_profile", [("auto", "integrated"), ("high", "high")])
def test_rocm_apu_cannot_create_a_foreground_text_role(monkeypatch, requested, expected_profile):
    cards = _rocm_cards(monkeypatch, {
        "Card model": "0x15bf", "Card series": "AMD Radeon 780M Graphics",
        "VRAM Total Memory (B)": str(8 * 1024**3),
    })
    profile = hardware.choose_profile(cards, 32, requested)
    cfg = hardware.profile_overrides(profile, {"ram": {"total_gb": 32}, "gpus": cards})
    assert profile == expected_profile
    assert cards[0]["name"] == "AMD Radeon 780M Graphics"
    assert cards[0]["integrated"] is cards[0]["shared_memory"] is True
    assert cards[0]["vram_mb"] == 8192  # Raw aperture preserved for diagnostics.
    assert cfg["models"]["general"] == cfg["models"]["opencode"] == ""
    assert cfg["features"]["reranker"] is True


def test_rocm_named_model_without_series_still_uses_shared_memory_policy(monkeypatch):
    cards = _rocm_cards(monkeypatch, {
        "Card model": "AMD Radeon 740M", "VRAM Total Memory (B)": str(2 * 1024**3),
    })
    assert hardware.choose_profile(cards, 8) == "cpu"


@pytest.mark.parametrize("reverse", [False, True])
def test_rocm_mixed_host_is_sized_from_discrete_card_only(monkeypatch, reverse):
    apu = {"Card series": "AMD Radeon 780M", "VRAM Total Memory (B)": str(16 * 1024**3)}
    discrete = {"Card model": "0x7480", "Card series": "AMD Radeon RX 7600",
                "VRAM Total Memory (B)": str(8 * 1024**3)}
    cards = _rocm_cards(monkeypatch, *(reversed([apu, discrete]) if reverse else [apu, discrete]))
    assert hardware.choose_profile(cards, 32) == "balanced"
    assert {row["name"] for row in cards} == {"AMD Radeon 780M", "AMD Radeon RX 7600"}
    assert not next(row for row in cards if "RX" in row["name"]).get("integrated")
