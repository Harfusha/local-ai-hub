import pytest
from local_ai_hub.basalt_routes import configured_basalt_model_ids, configured_basalt_routes, qualified_basalt_role_models


def config():
    return {"basalt": {"enabled": True, "executable": "C:/AI/basalt.exe", "python": "C:/AI/python.exe",
                       "models": {"basalt:fast": {"pack": "C:/AI/models/fast.basalt", "alias": "fast"},
                                  "basalt:max": {"pack": "C:/AI/models/max.basalt", "alias": "max", "allow_tools": True},
                                  "legacy-shared": {"pack": "C:/AI/models/other.basalt", "alias": "other"},
                                  "disabled": {"enabled": False}, "bad": {"model": "different"}}},
            "models": {"fast_code": "basalt:fast", "general": "ordinary", "heavy_code": "legacy-shared",
                       "reasoning": "basalt:max", "opencode": "basalt:max", "vision": "basalt:fast",
                       "embedding": "basalt:fast", "reranker": "basalt:max"}}


def test_exact_configured_ids_and_qualified_roles_do_not_infer_from_hardware_candidate():
    cfg=config(); cfg["_hardware"]={"basalt": {"candidate": {"pack": "theoretical"}, "compatible": True}}
    assert configured_basalt_model_ids(cfg)=={"basalt:fast", "basalt:max", "legacy-shared"}
    assert configured_basalt_model_ids(cfg,distinct_only=True)=={"basalt:fast", "basalt:max"}
    assert qualified_basalt_role_models(cfg,physically_qualified_ids=[])=={}
    assert qualified_basalt_role_models(cfg,physically_qualified_ids=["basalt:fast", "basalt:max", "ordinary"])=={
        "fast_code":"basalt:fast", "reasoning":"basalt:max", "opencode":"basalt:max"}
    # Images require explicit route support; retrieval roles are never assigned.
    cfg["basalt"]["models"]["basalt:fast"]["allow_images"]=True
    assert qualified_basalt_role_models(cfg,physically_qualified_ids=["basalt:fast"])["vision"]=="basalt:fast"
    cfg["basalt"]["enabled"]=False
    assert configured_basalt_model_ids(cfg)==frozenset()


def test_legacy_route_and_explicit_requested_qualified_role_selection():
    cfg={"basalt":{"enabled":True,"model":"basalt:legacy","alias":"a","pack":"local.basalt","executable":"exe","python":"py"}}
    assert set(configured_basalt_routes(cfg))=={"basalt:legacy"}
    assert qualified_basalt_role_models(cfg,physically_qualified_ids=["basalt:legacy"],requested_roles={"general":"basalt:legacy","opencode":"basalt:legacy"})=={"general":"basalt:legacy"}


def test_setup_filters_explicit_distinct_basalt_ids_not_ordinary_same_name_fallback():
    from tools import setup
    cfg=config();cfg.update({"ollama":{"enabled":True},"hardware":{"profile":"high"},"features":{"pull_models_during_setup":True,"preprocessing":False},"ollama_subagents":{"enabled":False},"_hardware":{"profile":"high","basalt":{"compatible":True,"candidate":{"pack":"theoretical"}}}})
    models=setup._configured_ollama_model_candidates(cfg)
    assert "basalt:fast" not in models and "basalt:max" not in models
    assert "ordinary" in models and "legacy-shared" in models
