import re

import pytest

from tools.desktop_dispatch_recipe_stock_smoke import prepare_request


def test_desktop_smoke_request_is_explicit_and_bound():
    args = dict(confirmed=True, plan_sha256="a" * 64, stage_sha256="b" * 64,
                memory_limit_mib=2048, selection_policy={"priority": ["quality"]})
    payload = prepare_request(**args)
    assert payload["action"] == "smoke_staged_stock_recipe" and payload["role"] == "embedding"
    assert payload["expected_plan_sha256"] == args["plan_sha256"]
    assert payload["stage_receipt_sha256"] == args["stage_sha256"]
    assert payload["selection_policy"] == args["selection_policy"]
    assert re.fullmatch(r"[a-f0-9]{32}", payload["run_id"])
    assert prepare_request(**args)["run_id"] != payload["run_id"]
    vision = prepare_request(**args, role="vision", vram_budget_mib=8192)
    assert vision["role"] == "vision" and vision["vram_budget_mib"] == 8192
    with pytest.raises(ValueError):
        prepare_request(**args, role="vision")
    for override in ({"confirmed": False}, {"plan_sha256": "bad"}, {"memory_limit_mib": True},
                     {"memory_limit_mib": 511}, {"selection_policy": []}):
        with pytest.raises(ValueError):
            prepare_request(**{**args, **override})
