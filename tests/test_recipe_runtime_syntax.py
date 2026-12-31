import copy

import pytest

from local_ai_hub import selected_pack_installer as packs
from local_ai_hub.recipe_runtime_syntax import attach_stock_runtime_syntax


def fixture():
    candidates = packs.selected_stock_recipe_candidates("preprocessing")
    candidate = next(c for c in candidates if c["id"] == "gemma-cpu-short-4k")
    profile = packs.stock._profile(candidate["id"])
    observation = {
        "schema": "hub-recipe-runtime-probe/1",
        "profile_id": candidate["id"],
        "manifest_sha256": packs.compose_portable_stock_pack(candidate["id"]).manifest_sha256,
        "runtime_executable_sha256": profile["runtime"]["executable_sha256"],
        "runtime_roster_sha256": "a" * 64,
        "advertised_options": ["--threads"],
    }
    plan = {"experiments": [{"candidate_id": candidate["id"], "execution_authorized": False,
                             "runtime_knob_evidence": {"proposed": ["threads", "batch_size", "other"]}},
                            {"candidate_id": "other", "runtime_knob_evidence": {"proposed": ["threads"]}}]}
    return candidates, observation, plan


def test_syntax_is_bound_to_exact_stock_runtime_and_never_authorizes():
    candidates, observation, plan = fixture()
    result = attach_stock_runtime_syntax(plan, candidates, observation)
    evidence = result["experiments"][0]["runtime_knob_evidence"]["cli_syntax"]
    assert evidence["observed"] == ["threads"]
    assert evidence["missing"] == ["batch_size"]
    assert evidence["unmapped"] == ["other"]
    assert evidence["values_verified"] is False
    assert evidence["device_placement_verified"] is False
    assert result["experiments"][0]["execution_authorized"] is False
    assert "cli_syntax" not in result["experiments"][1]["runtime_knob_evidence"]


def test_rejects_changed_identity_and_candidate():
    candidates, observation, plan = fixture()
    for key in ("manifest_sha256", "runtime_executable_sha256"):
        changed = dict(observation, **{key: "b" * 64})
        with pytest.raises(ValueError, match="identity_mismatch"):
            attach_stock_runtime_syntax(copy.deepcopy(plan), candidates, changed)
    changed = copy.deepcopy(candidates)
    next(c for c in changed if c["id"] == observation["profile_id"])["recipe"]["threads"] = 999
    with pytest.raises(ValueError, match="candidate_mismatch"):
        attach_stock_runtime_syntax(plan, changed, observation)


def test_cli_probe_requires_stock_catalog_and_separate_request(tmp_path, monkeypatch):
    import json
    from tools import recipe_discovery as cli

    _, observation, _ = fixture()
    request = str(tmp_path / "probe.json")
    calls = []
    monkeypatch.setattr(cli, "_probe_staged_runtime", lambda path: calls.append(path) or observation)
    source = tmp_path / "input.json"
    source.write_text(json.dumps({"role": "preprocessing", "candidate_catalog": "selected_stock_models",
                                  "hardware": {"capabilities": {}, "available_resources": {}}}), encoding="utf-8")
    cli._read_input(str(source), probe_request=request)
    assert calls == [request]
    with pytest.raises(ValueError, match="separate request"):
        cli._read_input(str(source), probe_request="-")
    assert calls == [request]
