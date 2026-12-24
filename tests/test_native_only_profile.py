from unittest.mock import patch

import pytest
from local_ai_hub.hardware import native_only_text_profile
from local_ai_hub.llama_cpp_runtime import MANAGED_MODEL_ASSETS


def inventory(profile, vram, ram=32, vendor="nvidia", platform="win32"):
    return {"profile":profile,"platform":platform,"arch":"AMD64","ram":{"total_gb":ram},
            "gpus":[{"vendor":vendor,"vram_mb":vram,"integrated":profile=="integrated"}]}


@pytest.mark.parametrize("profile,vram,ram,vendor,platform", [
    ("cpu",0,32,"nvidia","win32"),("integrated",0,32,"intel","win32"),
    ("low",3072,32,"nvidia","win32"),("low",5120,32,"nvidia","win32"),
    ("balanced",8192,8,"nvidia","win32"),("balanced",8192,32,"amd","win32"),
    ("high",16384,32,"nvidia","linux"),("high",5120,32,"nvidia","win32"),
])
def test_unsupported_profile_does_not_invent_managed_candidate(profile,vram,ram,vendor,platform):
    assert native_only_text_profile(inventory(profile,vram,ram,vendor,platform)) == {}


@pytest.mark.parametrize("profile,vram,expected_fast,expected_reason", [
    ("balanced",6144,"qwen3.5:4b-q4_K_M",""),
    ("balanced",9216,"qwen3.5:4b-q4_K_M",""),
    ("medium",10240,"minicpm5:15b-a2.5b-iq3-m","minicpm5:15b-a2.5b-iq3-m"),
    ("medium",12288,"minicpm5:15b-a2.5b-q4-k-m","minicpm5:15b-a2.5b-q4-k-m"),
    ("high",16384,"minicpm5:15b-a2.5b-q4-k-m","qwen3.8:27b-iq3-s"),
    ("max",24576,"minicpm5:15b-a2.5b-q4-k-m","qwen3.8:27b-iq3-s"),
])
def test_native_plan_contains_only_exact_registered_candidates(profile,vram,expected_fast,expected_reason):
    plan=native_only_text_profile(inventory(profile,vram))
    assert plan["candidate_only"] and not plan["physically_qualified"]
    assert plan["policy"]["provision_without_start"] and not plan["policy"]["allow_cpu_fallback"]
    cfg=plan["configuration"]
    assert cfg["models"]["fast_code"] == expected_fast
    assert cfg["models"]["reasoning"] == expected_reason
    assert not cfg["models"]["vision"] and not cfg["features"]["vision"]
    assert cfg["scheduler"]["max_loaded_models"] == 1
    assert cfg["models"]["opencode"] == (expected_reason if profile in {"high","max"} else "")
    names=set(cfg["llama_cpp"]["managed_model_logicals"])
    assert names == set(cfg["llama_cpp"]["models"]) == set(plan["assets"])
    assert set(value for value in cfg["models"].values() if value) <= names
    for name in names:
        repo,revision,filename,size,digest=MANAGED_MODEL_ASSETS[name]
        assert plan["assets"][name] == {"repo":repo,"revision":revision,"filename":filename,"size_bytes":size,"sha256":digest}
        assert cfg["llama_cpp"]["models"][name]["model_sha256"] == digest
        assert size+2*1024**3 < vram*1024**2


def test_unregistered_asset_returns_no_candidate():
    with patch.dict(MANAGED_MODEL_ASSETS, {}, clear=True):
        assert native_only_text_profile(inventory("balanced",8192)) == {}
