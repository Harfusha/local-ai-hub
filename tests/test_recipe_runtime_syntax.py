import copy

import pytest

from local_ai_hub import selected_pack_installer as packs
from local_ai_hub.recipe_runtime_syntax import _command_template, attach_stock_runtime_syntax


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
        "command_template": ["server", "--threads", str(candidate["recipe"]["threads"])],
        "command_error": None,
    }
    changes = {"threads": candidate["recipe"]["threads"] // 2}
    plan = {"experiments": [{"id": "change", "candidate_id": candidate["id"], "parameters": changes,
                             "execution_authorized": False, "scheduler_input": {"test": True},
                             "runtime_knob_evidence": {"proposed": ["threads", "batch_size", "other"]}},
                            {"candidate_id": "other", "runtime_knob_evidence": {"proposed": ["threads"]}}]}
    return candidates, observation, plan


def test_tuning_combination_gets_bound_syntax_only():
    from local_ai_hub.recipe_candidate_store import canonical_experiment_identity

    candidates, observation, plan = fixture()
    candidate = next(c for c in candidates if c["id"] == observation["profile_id"])
    observation["advertised_options"] = ["--flash-attn", "--cache-type-k"]
    observation["command_template"] = ["server", "--flash-attn", "auto", "--cache-type-k", "f16"]
    spec = {"role": "preprocessing", "workload": {"suite_id": "test", "data_sha256": "c" * 64},
            "seed": 0, "methodology": {"id": "test"}, "config": {"flash_attention": "on", "cache_type_k": "q8_0"}}
    identity = canonical_experiment_identity(candidate, spec)
    proposal = {"experiment_id": identity, "scheduler_input": {"candidate": candidate, "spec": spec},
                "execution_authorized": False}
    invalid = {**proposal, "experiment_id": "0" * 64}
    tuning = {"proposals": [proposal, invalid]}
    plan["tuning"] = tuning
    plan["tuning_by_candidate"] = [{"candidate_id": candidate["id"], "tuning": tuning}]
    attach_stock_runtime_syntax(plan, candidates, observation)
    assert proposal["command_template"] == ["server", "--flash-attn", "on", "--cache-type-k", "q8_0"]
    assert proposal["runtime_command_state"] == "syntax_only"
    assert proposal["execution_authorized"] is False
    assert proposal["device_placement_verified"] is False
    assert invalid["command_template"] is None and invalid["runtime_command_state"] == "unavailable"


@pytest.mark.parametrize("reasons,group", [
    (["candidate_not_qualified"], "alternatives"),
    (["candidate_not_qualified", "missing_capability:cpu"], "capability_evidence_gaps"),
])
def test_probe_identity_reaches_alternatives(reasons, group):
    from local_ai_hub.recipe_discovery_alternatives import plan_discovery_alternatives

    candidates, observation, plan = fixture()
    cid = observation["profile_id"]
    candidate = next(c for c in candidates if c["id"] == cid)
    plan["fallback_guidance"] = {"candidates": [
        {"candidate_id": cid, "runtime_fingerprint": {"status": "not_observed", "sha256": None}},
    ]}
    plan["rejected_candidates"] = [{"candidate_id": cid, "reasons": reasons}]
    attach_stock_runtime_syntax(plan, candidates, observation)
    result = plan_discovery_alternatives(plan, [candidate])
    row = result[group][0]
    evidence = row["runtime_fingerprint_evidence"]
    assert evidence["sha256"] == observation["runtime_executable_sha256"]
    assert evidence["runtime_roster_sha256"] == observation["runtime_roster_sha256"]
    assert evidence["confidence"] == "syntax_only"
    assert result["execution_authorized"] is False
    assert row.get("runnable", False) is False


def test_probe_updates_only_matching_fallback_fingerprint():
    candidates, observation, plan = fixture()
    plan["fallback_guidance"] = {"candidates": [
        {"candidate_id": observation["profile_id"], "runtime_fingerprint": {"status": "not_observed", "sha256": None}},
        {"candidate_id": "other", "runtime_fingerprint": {"status": "not_observed", "sha256": None}},
    ], "native_qualification_proven": False, "execution_authorized": False}
    result = attach_stock_runtime_syntax(plan, candidates, observation)["fallback_guidance"]
    observed, other = result["candidates"]
    assert observed["runtime_fingerprint"]["sha256"] == observation["runtime_executable_sha256"]
    assert observed["runtime_fingerprint"]["runtime_roster_sha256"] == observation["runtime_roster_sha256"]
    assert observed["runtime_fingerprint"]["device_placement_verified"] is False
    assert other["runtime_fingerprint"]["status"] == "not_observed"
    assert result["native_qualification_proven"] is False and result["execution_authorized"] is False


def test_cpu_attention_and_key_cache_keep_exact_syntax_only_commands():
    candidates, observation, plan = fixture()
    candidate = next(c for c in candidates if c["id"] == observation["profile_id"])
    observation["advertised_options"] = ["--flash-attn", "--cache-type-k"]
    observation["command_template"] = [
        "server", "--flash-attn", candidate["recipe"]["flash_attention"],
        "--cache-type-k", candidate["recipe"]["cache_type_k"],
    ]
    experiment = plan["experiments"][0]
    experiment["parameters"] = {"flash_attention": "on"}
    experiment["runtime_knob_evidence"] = {"proposed": ["flash_attention"]}
    result = attach_stock_runtime_syntax(plan, candidates, observation)["experiments"][0]
    assert result["command_template"] == ["server", "--flash-attn", "on", "--cache-type-k", "f16"]
    assert result["scheduler_input"] == {"test": True}
    assert result["runtime_knob_evidence"]["cli_syntax"]["values_verified"] is False
    assert _command_template(observation, candidate["recipe"], {"cache_type_k": "q8_0"}) == [
        "server", "--flash-attn", "auto", "--cache-type-k", "q8_0",
    ]
    assert _command_template({**observation, "profile_id": "other"}, candidate["recipe"],
                             {"cache_type_k": "q8_0"}) is None
    assert _command_template({**observation, "advertised_options": []}, candidate["recipe"],
                             {"flash_attention": "on"}) is None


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
    assert result["experiments"][0]["command_template"] == ["server", "--threads", str(candidates[-1]["recipe"]["threads"] // 2)]
    assert result["experiments"][0]["scheduler_input"] is not None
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


def test_command_template_rejects_missing_flags_and_mismatched_values():
    observation = {"command_template": ["server", "--threads", "8"], "advertised_options": ["--threads"]}
    baseline = {"threads": 8, "batch_size": 16}
    assert _command_template(observation, baseline, {"threads": 4}) == ["server", "--threads", "4"]
    assert _command_template(observation, baseline, {"batch_size": 8}) is None
    assert _command_template(observation, baseline, {"threads": True}) is None
    assert _command_template(observation, {"threads": 9}, {"threads": 4}) is None


def test_missing_syntax_or_failed_baseline_blocks_scheduler_inputs():
    candidates, observation, plan = fixture()
    plan["benchmark"] = {"schedule": [
        {"candidate_id": observation["profile_id"], "kind": "baseline", "scheduler_input": {"test": True}},
        {"candidate_id": observation["profile_id"], "kind": "optimization", "experiment_id": "change",
         "scheduler_input": {"test": True}},
    ]}
    observation["command_error"] = "missing option"
    result = attach_stock_runtime_syntax(plan, candidates, observation)
    assert result["experiments"][0]["scheduler_input"] is None
    assert result["experiments"][0]["command_template"] is None
    assert all(item["scheduler_input"] is None and item["runtime_command_state"] == "unavailable"
               for item in result["benchmark"]["schedule"])


def test_qualified_variant_uses_probed_baseline_values():
    candidates, observation, plan = fixture()
    base = next(c for c in candidates if c["id"] == observation["profile_id"])
    change = next(o["parameters"] for o in base["experiment_options"]
                  if set(o["parameters"]) == {"threads"})
    projected = {**base, "recipe": {**base["recipe"], **change}, "experiment_options": [],
                 "qualification_status": "qualified", "qualification_evidence": "b" * 64,
                 "qualified_portable_requirements": {}, "qualified_measurement": {}}
    candidates = [projected if c["id"] == base["id"] else c for c in candidates]
    plan["experiments"] = []
    plan["benchmark"] = {"schedule": [{"candidate_id": base["id"], "kind": "baseline",
                                       "scheduler_input": {"test": True}}]}
    result = attach_stock_runtime_syntax(plan, candidates, observation)
    assert result["benchmark"]["schedule"][0]["command_template"] == [
        "server", "--threads", str(change["threads"])]
    observation["command_template"][-1] = "999"
    result = attach_stock_runtime_syntax(plan, candidates, observation)
    assert result["benchmark"]["schedule"][0]["scheduler_input"] is None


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


def unavailable_observation(role, profile_id):
    profile = packs.stock._profile(profile_id)
    return {
        "schema": "hub-recipe-runtime-probe/1", "profile_id": profile_id,
        "manifest_sha256": packs.compose_portable_stock_pack(profile_id).manifest_sha256,
        "runtime_executable_sha256": profile["runtime"]["executable_sha256"],
        "runtime_roster_sha256": "a" * 64, "runtime_probe_status": "unavailable",
        "advertised_options": [], "command_template": None,
        "command_error": "recipe_runtime_probe_help_failed",
        "model_loaded": False, "device_placement_verified": False,
        "precision_values_verified": False, "execution_authorized": False,
    }


@pytest.mark.parametrize("role,failed,cpu", [
    ("embedding", "nomic-cuda-batch64-t2", "nomic-notebook-cpu-batch8-t4"),
    ("preprocessing", "gemma-notebook-arc-ov-4096", "gemma-cpu-short-4k"),
])
def test_optional_failed_accelerator_help_keeps_independent_cpu_discovery(tmp_path, monkeypatch, role, failed, cpu):
    import json
    from local_ai_hub import recipe_runtime_probe as probe
    from tools import recipe_discovery as cli

    observation = unavailable_observation(role, failed)
    failure = getattr(probe, "RuntimeHelpUnavailable", ValueError)(observation["command_error"])
    failure.observation = observation

    def interrupted(_path):
        raise failure

    source = tmp_path / "input.json"
    source.write_text(json.dumps({
        "role": role, "candidate_catalog": "selected_stock_models",
        "hardware": {
            "capabilities": {"cpu": True, "igpu": True, "cuda": False, "openvino": False},
            "static_capabilities": {"os": "windows", "architecture": "amd64"},
            "available_resources": {"ram_mib": 12288},
        },
    }), encoding="utf-8")
    plain = cli._read_input(str(source))
    monkeypatch.setattr(cli, "_probe_staged_runtime", interrupted)
    result = cli._read_input(str(source), probe_request=str(tmp_path / "probe.json"))
    assert result["runtime_probe"] == {
        "candidate_id": failed, "status": "unavailable", "reason": observation["command_error"],
        "device_placement_verified": False, "execution_authorized": False,
    }
    def cpu_rows(plan):
        return [row for row in plan["discovery_next_steps"]["alternatives"] if row["candidate_id"] == cpu]
    assert cpu_rows(result) == cpu_rows(plain) and cpu_rows(result)
    assert result["execution"]["performed"] is False
    assert result["discovery_next_steps"]["execution_authorized"] is False
    for reason in ("recipe_runtime_probe_authorization_required", "recipe_runtime_probe_digest_mismatch",
                   "recipe_runtime_probe_unpinned_binary"):
        def invalid(_path):
            raise ValueError(reason)
        monkeypatch.setattr(cli, "_probe_staged_runtime", invalid)
        with pytest.raises(ValueError, match=reason):
            cli._read_input(str(source), probe_request=str(tmp_path / "probe.json"))


def test_unavailable_syntax_clears_only_matching_work_and_not_claimed_missing_flags():
    candidates, observation, plan = fixture()
    cid = observation["profile_id"]
    candidate = next(c for c in candidates if c["id"] == cid)
    observation = unavailable_observation("preprocessing", cid)
    plan["fallback_guidance"] = {"candidates": [
        {"candidate_id": cid, "runtime_fingerprint": {"status": "not_observed", "sha256": None}},
        {"candidate_id": "other", "runtime_fingerprint": {"status": "not_observed", "sha256": None}},
    ]}
    other = {"candidate_id": "other", "kind": "baseline", "scheduler_input": {"untouched": True}}
    plan["benchmark"] = {"schedule": [
        {"candidate_id": cid, "kind": "baseline", "scheduler_input": {"test": True}}, other,
    ]}
    proposal = {"experiment_id": "broken", "scheduler_input": {"candidate": candidate, "spec": {}},
                "execution_authorized": False}
    plan["tuning"] = {"proposals": [proposal]}
    result = attach_stock_runtime_syntax(plan, candidates, observation)
    assert result["runtime_probe"]["status"] == "unavailable"
    assert result["experiments"][0]["scheduler_input"] is None
    assert result["experiments"][0]["runtime_command_state"] == "unavailable"
    assert result["experiments"][0]["runtime_knob_evidence"]["cli_syntax"]["missing"] == []
    assert result["experiments"][0]["runtime_knob_evidence"]["cli_syntax"]["status"] == "unavailable"
    assert result["benchmark"]["schedule"][0]["scheduler_input"] is None
    assert result["benchmark"]["schedule"][1] == other
    assert proposal["scheduler_input"] is None and proposal["runtime_command_state"] == "unavailable"
    observed, untouched = result["fallback_guidance"]["candidates"]
    assert observed["runtime_fingerprint"]["status"] == "runtime_probe_unavailable"
    assert untouched["runtime_fingerprint"]["status"] == "not_observed"
