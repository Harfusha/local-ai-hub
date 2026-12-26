from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from local_ai_hub.token_router import LosslessTokenRouter


@pytest.mark.parametrize("failure", [
    {"success": True, "output_truncated": True},
    {"success": True, "outcome_unknown": True},
    {"success": False, "timed_out": True},
    {"success": True, "text": "invalid JSON"},
])
def test_selector_fallback_does_not_poison_cache(tmp_path, failure):
    valid = {"success": True, "text": '{"ranges":[{"start":2,"end":2,"score":1}]}'}
    incomplete = {"text": valid["text"], **failure}
    generate = Mock(side_effect=[incomplete, valid])
    router = LosslessTokenRouter(
        {"server": {"state_dir": str(tmp_path)}, "lossless_router": {"enabled": True},
         "models": {"primary": "fixture-selector"}},
        SimpleNamespace(_generate=generate),
    )
    args = ("alpha\nbeta\ngamma", "beta")
    fallback = router.route_text(*args, force_local=True)
    assert fallback["success"] is True
    assert fallback["selector_fallback"] is True
    assert fallback["local_selector_used"] is False
    selected = router.route_text(*args, force_local=True)
    assert selected["local_selector_used"] is True
    assert router.route_text(*args, force_local=True)["cache_hit"] is True
    assert generate.call_count == 2

def test_selector_uses_dedicated_relevance_model_before_primary_and_legacy(tmp_path):
    generate = Mock(return_value={"success": True, "text": '{"ranges":[{"start":2,"end":2,"score":1}]}'})
    config = {"server": {"state_dir": str(tmp_path)}, "lossless_router": {"enabled": True},
              "models": {"context_relevance_model": "relevance", "primary": "primary", "fast_code": "legacy"}}
    router = LosslessTokenRouter(config, SimpleNamespace(_generate=generate))
    assert router.route_text("alpha\nbeta\ngamma", "beta", force_local=True)["local_selector_used"]
    assert generate.call_args.args[0] == "relevance"
    config["models"].pop("context_relevance_model")
    assert router.route_text("alpha\nbeta\ngamma", "beta", force_local=True)["local_selector_used"]
    assert generate.call_args.args[0] == "primary"
    assert generate.call_count == 2
