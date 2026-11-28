from __future__ import annotations

import pytest

from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.verified_execution import (
    execution_projection, mutation_affected_criteria, normalize_execution,
)


def _project(*, satisfied=(), unsatisfied=(), stale=(), blockers=(), complete=False):
    return execution_projection(
        ("api", "consumer", "docs"),
        {"profile": "implementation", "units": {
            "api": {"dimension": "contract"},
            "consumer": {"dimension": "integration", "depends_on": ["api"], "priority": 90},
            "docs": {"dimension": "documentation"},
        }},
        satisfied=satisfied, unsatisfied=unsatisfied, stale=stale,
        receipt_ids={"consumer": "receipt-consumer", "api": "receipt-api"},
        receipt_gate_complete=complete, blockers=blockers,
    )


def test_contract_round_trip_and_no_aliasing():
    raw = {"verified_execution": {"units": {"b": {"depends_on": ["a"]}}}}
    contract = GoalContract("implement", acceptance_criteria=("a", "b"), slo_profile=raw)
    raw["verified_execution"]["units"]["b"]["depends_on"].clear()
    restored = GoalContract.from_dict(contract.to_dict())
    assert restored == contract
    assert restored.slo_profile["verified_execution"]["units"]["b"]["depends_on"] == ["a"]


def test_mutation_impact_is_transitive_and_fail_closed_for_unknown_inputs():
    criteria = ("review: a.md", "review: b.md", "review: c.md", "review: d.md")
    config = {
        "units": {
            "review: b.md": {"depends_on": ["review: a.md"]},
            "review: c.md": {"depends_on": ["review: b.md"]},
        },
        "inventory": {
            "scope": "repository",
            "resources": ["a.md", "b.md", "c.md", "d.md"],
            "checks": [{"name": "review"}],
        },
    }
    assert mutation_affected_criteria(criteria, config, ["a.md"]) == {
        "review: a.md", "review: b.md", "review: c.md",
    }
    assert mutation_affected_criteria(criteria, config, ["outside.md"]) is None
    assert mutation_affected_criteria(criteria, config, ["a.md"], ["module.symbol"]) is None
    assert mutation_affected_criteria(criteria, config, ["pyproject.toml"]) is None
    assert mutation_affected_criteria(criteria, {
        **config,
        "units": {key.replace(".md", ".py"): value for key, value in config["units"].items()},
        "inventory": {**config["inventory"], "resources": [path.replace(".md", ".py")
                                                             for path in config["inventory"]["resources"]]},
    }, ["a.py"]) is None


@pytest.mark.parametrize("config", [
    {"units": {"a": {"depends_on": ["b"]}, "b": {"depends_on": ["a"]}}},
    {"units": {"a": {"depends_on": ["missing"]}}},
    {"units": {"a": {"priority": True}}},
    {"units": {"a": {"depends_on": ["a"]}}},
    {"units": {"a": {"parent": "missing"}}},
    {"units": {"a": {"parent": "b"}, "b": {"parent": "a"}}},
    {"units": {"missing": {}}},
    {"required_dimensions": ["security"]},
    {"version": True},
    {"units": {"a": {"status": "verified"}}},
])
def test_reject_invalid_contract_graph(config):
    with pytest.raises(ValueError):
        normalize_execution(("a", "b"), config)


def test_reject_duplicate_or_empty_criteria():
    for criteria in ((), ("a", "a")):
        with pytest.raises(ValueError):
            normalize_execution(criteria, {})


def test_stale_prerequisite_invalidates_dependent_coverage():
    result = _project(satisfied=("consumer",), stale=("api",), unsatisfied=("docs",))
    assert result["coverage"] == {
        "total": 3, "verified": 0, "unverified": 1, "stale": 1, "dependency_blocked": 1,
    }
    assert result["next_obligation"]["criterion"] == "api"
    assert not result["ready_for_completion_attempt"]


def test_no_receipt_id_can_fake_verification():
    result = _project(unsatisfied=("api", "consumer", "docs"))
    assert result["coverage"]["verified"] == 0
    assert result["next_obligation"]["criterion"] == "api"
    assert "verified_receipt_id" not in result["next_obligation"]


def test_project_obligation_and_checkpoint_blockers():
    result = _project(satisfied=("api", "consumer", "docs"), unsatisfied=("lint",))
    assert result["dimensions"]["project_verification"] == {"total": 1, "verified": 0}
    assert result["next_obligation"]["criterion"] == "lint"
    blocked = _project(satisfied=("api", "consumer", "docs"), complete=True, blockers=("investigate",))
    assert blocked["receipt_gate_complete"] is True
    assert blocked["ready_for_completion_attempt"] is False
    assert blocked["checkpoint_blocker_count"] == 1


def test_all_obligations_verified():
    result = _project(satisfied=("api", "consumer", "docs"), complete=True)
    assert result["coverage"]["verified"] == 3
    assert result["ready_for_completion_attempt"] is True
    assert result["next_obligation"] is None


def test_parent_obligation_aggregates_child_completion():
    criteria = ("project review", "api review", "desktop review")
    config = normalize_execution(criteria, {"units": {
        "api review": {"parent": "project review"},
        "desktop review": {"parent": "project review"},
    }})
    partial = execution_projection(
        criteria, config, satisfied=("project review",),
        unsatisfied=("api review", "desktop review"), stale=(),
        receipt_ids={"project review": "r-parent"}, receipt_gate_complete=False,
    )
    assert partial["coverage"]["verified"] == 0
    parent = next(row for row in partial["remaining_preview"] if row["criterion"] == "project review")
    assert parent["status"] == "dependency_blocked"
    assert parent["waiting_on"] == ["api review", "desktop review"]
    complete = execution_projection(
        criteria, config, satisfied=criteria, unsatisfied=(), stale=(),
        receipt_ids={criterion: f"r-{criterion}" for criterion in criteria},
        receipt_gate_complete=True,
    )
    assert complete["coverage"] == {"total": 3, "verified": 3, "unverified": 0,
                                    "stale": 0, "dependency_blocked": 0}


def test_preview_is_bounded_and_counts_are_not_truncated():
    criteria = tuple(f"check-{i:04}" for i in range(100))
    result = execution_projection(
        criteria, {}, satisfied=(), unsatisfied=criteria, stale=(),
        receipt_ids={}, receipt_gate_complete=False,
    )
    assert result["remaining_count"] == 100
    assert len(result["remaining_preview"]) == 12
    assert result["preview_truncated"] is True


def test_additive_steering_inherits_mandatory_independent_unit():
    raw = normalize_execution(("a",), {"units": {"a": {"dimension": "audit"}}})
    result = execution_projection(
        ("a", "new-obligation"), raw, satisfied=("a",), unsatisfied=("new-obligation",),
        stale=(), receipt_ids={"a": "r"}, receipt_gate_complete=False,
    )
    assert result["next_obligation"]["criterion"] == "new-obligation"
    assert result["coverage"]["total"] == 2


def test_inventory_compiles_generic_resource_check_matrix():
    contract = GoalContract(
        "evaluate a collection",
        acceptance_criteria=("final review",),
        slo_profile={"verified_execution": {
            "profile": "research",
            "inventory": {
                "resources": ["article-a", "article-b"],
                "checks": [
                    {"name": "source review", "dimension": "quality", "priority": 50},
                    {"name": "verify citation", "dimension": "citations"},
                ],
            },
            "required_dimensions": ["quality", "citations"],
        }},
    )
    assert contract.acceptance_criteria == (
        "final review", "source review: article-a", "verify citation: article-a",
        "source review: article-b", "verify citation: article-b",
    )
    assert GoalContract.from_dict(contract.to_dict()) == contract
    projection = execution_projection(
        contract.acceptance_criteria, contract.slo_profile["verified_execution"],
        satisfied=(), unsatisfied=contract.acceptance_criteria, stale=(),
        receipt_ids={}, receipt_gate_complete=False,
    )
    assert projection["inventory"] == {
        "authority": "declared", "resources": 2, "checks": 2, "obligations": 4,
    }
    assert projection["next_obligation"]["criterion"] == "source review: article-a"


def test_inventory_cannot_be_silently_removed_by_criteria_only_update():
    from dataclasses import replace
    contract = GoalContract("review", slo_profile={"verified_execution": {
        "inventory": {"resources": ["a"], "checks": [{"name": "review"}]},
    }})
    updated = replace(contract, acceptance_criteria=())
    assert updated.acceptance_criteria == ("review: a",)


@pytest.mark.parametrize("inventory", [
    {"resources": ["a", "a"], "checks": [{"name": "review"}]},
    {"resources": [], "checks": [{"name": "review"}]},
    {"resources": ["a"], "checks": [{"name": "review: a"}]},
    {"resources": ["a"], "checks": [{"name": "review"}, {"name": "review"}]},
    {"resources": [str(i) for i in range(300)], "checks": [{"name": "review"}, {"name": "verify"}]},
])
def test_inventory_rejects_duplicate_or_oversized_scope(inventory):
    with pytest.raises(ValueError):
        GoalContract("review", slo_profile={"verified_execution": {"inventory": inventory}})


def test_inventory_rejects_conflicting_generated_metadata():
    with pytest.raises(ValueError):
        GoalContract("review", slo_profile={"verified_execution": {
            "inventory": {"resources": ["a"], "checks": [{"name": "review", "dimension": "security"}]},
            "units": {"review: a": {"dimension": "general"}},
        }})


def test_inventory_check_dependencies_apply_per_resource():
    contract = GoalContract("review", slo_profile={"verified_execution": {
        "inventory": {"resources": ["a", "b"], "checks": [
            {"name": "inspect"},
            {"name": "verify", "depends_on": ["inspect"], "priority": 90},
        ]},
    }})
    config = contract.slo_profile["verified_execution"]
    assert config["units"]["verify: a"]["depends_on"] == ["inspect: a"]
    assert config["units"]["verify: b"]["depends_on"] == ["inspect: b"]
    assert GoalContract.from_dict(contract.to_dict()) == contract
    result = execution_projection(contract.acceptance_criteria, config,
                                  satisfied=("inspect: a",), unsatisfied=("verify: a", "inspect: b", "verify: b"),
                                  stale=(), receipt_ids={}, receipt_gate_complete=False)
    assert result["coverage"]["dependency_blocked"] == 1
    assert result["next_obligation"]["criterion"] == "verify: a"


@pytest.mark.parametrize("checks", [
    [{"name": "inspect", "depends_on": ["missing"]}],
    [{"name": "a", "depends_on": ["b"]}, {"name": "b", "depends_on": ["a"]}],
])
def test_inventory_check_dependencies_reject_invalid_graph(checks):
    with pytest.raises(ValueError):
        GoalContract("review", slo_profile={"verified_execution": {
            "inventory": {"resources": ["a"], "checks": checks},
        }})


def test_evidence_progress_is_advisory_and_ignores_future_observations():
    from local_ai_hub.verified_execution import evidence_progress

    result = evidence_progress(created_at=10, now=1000, active=True, complete=False,
                               observed_receipt_times=[20, 2000])
    assert result["status"] == "no_recent_verified_evidence"
    assert result["seconds_since_verified_observation_or_creation"] == 980
    assert result["advisory"] is True
    assert evidence_progress(created_at=10, now=1000, active=False, complete=False,
                             observed_receipt_times=[])["status"] == "recent_or_not_active"


def test_inventory_projection_preserves_exact_resource_and_check_identity():
    from local_ai_hub.verified_execution import execution_resume_summary

    contract = GoalContract("review", slo_profile={"verified_execution": {
        "inventory": {"resources": ["module: detail.py"], "checks": [
            {"name": "inspect", "evidence_type": "source_review"},
        ]},
    }})
    result = execution_projection(
        contract.acceptance_criteria, contract.slo_profile["verified_execution"],
        satisfied=(), unsatisfied=contract.acceptance_criteria, stale=(),
        receipt_ids={}, receipt_gate_complete=False,
    )
    unit = result["next_obligation"]
    assert unit["resource"] == "module: detail.py"
    assert unit["check"] == "inspect"
    assert unit["evidence_type"] == "source_review"
    assert "Declared resource: module: detail.py; check: inspect" in execution_resume_summary(result)
    assert "Required evidence: source_review" in execution_resume_summary(result)


def test_execution_projection_exposes_bounded_verified_receipt_rows():
    criteria = tuple(f"criterion-{index:02}" for index in range(14))
    result = execution_projection(
        criteria,
        {"units": {"criterion-01": {"parent": "criterion-00", "evidence_type": "test"}}},
        satisfied=criteria, unsatisfied=(), stale=(),
        receipt_ids={criterion: f"receipt-{index:02}" for index, criterion in enumerate(criteria)},
        receipt_gate_complete=True,
    )

    assert result["verified_receipt_count"] == 14
    assert result["verified_receipts_truncated"] is True
    assert len(result["verified_receipts_preview"]) == 12
    assert next(row for row in result["verified_receipts_preview"] if row["criterion"] == "criterion-01") == {
        "criterion": "criterion-01", "receipt_id": "receipt-01",
        "dimension": "general", "evidence_type": "test", "parent": "criterion-00",
    }
    invalidated = execution_projection(
        ("current", "stale"), {}, satisfied=("current", "stale"), unsatisfied=(),
        stale=("stale",), receipt_ids={"current": "receipt-current", "stale": "receipt-stale"},
        receipt_gate_complete=False,
    )
    assert invalidated["verified_receipt_count"] == 1
    assert [row["receipt_id"] for row in invalidated["verified_receipts_preview"]] == ["receipt-current"]


def test_seeded_missing_receipt_in_maximum_inventory_prevents_completion():
    resources = [f"resource-{i:03d}" for i in range(256)]
    contract = GoalContract("review collection", slo_profile={"verified_execution": {
        "inventory": {"resources": resources, "checks": [
            {"name": "inspect"}, {"name": "verify", "depends_on": ["inspect"]},
        ]},
    }})
    missing = "inspect: resource-255"
    result = execution_projection(
        contract.acceptance_criteria, contract.slo_profile["verified_execution"],
        satisfied=tuple(c for c in contract.acceptance_criteria if c != missing),
        unsatisfied=(missing,), stale=(), receipt_ids={}, receipt_gate_complete=True,
    )
    assert result["coverage"]["total"] == 512
    assert result["coverage"]["verified"] == 510
    assert result["coverage"]["dependency_blocked"] == 1
    assert result["next_obligation"]["criterion"] == missing
    assert not result["ready_for_completion_attempt"]


def test_dependency_receipt_order_invalidates_only_affected_chain():
    criteria = ("api", "consumer", "integration", "docs")
    config = {"units": {"consumer": {"depends_on": ["api"]},
                        "integration": {"depends_on": ["consumer"]}}}
    result = execution_projection(
        criteria, config, satisfied=criteria, unsatisfied=(), stale=(),
        receipt_ids={key: key for key in criteria}, receipt_gate_complete=True,
        receipt_observed_at={"api": 20, "consumer": 10, "integration": 30, "docs": 5},
    )
    assert result["coverage"] == {
        "total": 4, "verified": 2, "stale": 1, "unverified": 0, "dependency_blocked": 1,
    }
    assert result["dependency_stale_criteria"] == ["consumer"]
    assert result["next_obligation"]["superseded_by"] == ["api"]
    assert "verified_receipt_id" not in result["next_obligation"]
    assert not result["ready_for_completion_attempt"]
    refreshed = execution_projection(
        criteria, config, satisfied=criteria, unsatisfied=(), stale=(),
        receipt_ids={key: key for key in criteria}, receipt_gate_complete=True,
        receipt_observed_at={"api": 20, "consumer": 40, "integration": 30, "docs": 5},
    )
    assert refreshed["dependency_stale_criteria"] == ["integration"]
    complete = execution_projection(
        criteria, config, satisfied=criteria, unsatisfied=(), stale=(),
        receipt_ids={key: key for key in criteria}, receipt_gate_complete=True,
        receipt_observed_at={"api": 20, "consumer": 40, "integration": 50, "docs": 5},
    )
    assert complete["ready_for_completion_attempt"]


def test_evidence_progress_detects_repeated_failures_only_for_current_scope():
    from types import SimpleNamespace

    from local_ai_hub.verified_execution import consecutive_failed_verifications, evidence_progress

    def receipt(receipt_id, observed_at, *, passed=False, criterion="review", revision="rev", generation=1, owner="agent"):
        return SimpleNamespace(receipt_id=receipt_id, observed_at=observed_at, passed=passed,
                               criterion=criterion, repository_revision=revision,
                               mutation_generation=generation, owner=owner)

    attempts = [receipt("other", 100, criterion="other"), receipt("foreign", 99, owner="other"),
                receipt("three", 98), receipt("three", 98), receipt("two", 96),
                receipt("old-revision", 95, revision="old"), receipt("one", 94),
                receipt("passed", 93, passed=True), receipt("before-success", 92)]
    kwargs = dict(criterion="review", now=100, repository_revision="rev",
                  mutation_generation=1, valid_owners={"agent"})
    count = consecutive_failed_verifications(attempts, **kwargs)
    assert count == 3
    assert consecutive_failed_verifications([receipt("new-success", 100, passed=True), *attempts], **kwargs) == 0
    assert consecutive_failed_verifications(attempts, **{**kwargs, "mutation_generation": 2}) == 0
    assert consecutive_failed_verifications(attempts, **{**kwargs, "now": 1100}) == 0
    result = evidence_progress(created_at=90, now=100, active=True, complete=False,
                               observed_receipt_times=[], repeated_failure_count=count)
    assert result["status"] == "repeated_failed_verification"
    assert result["consecutive_failed_verifications"] == 3
    assert evidence_progress(created_at=90, now=100, active=True, complete=True,
                             observed_receipt_times=[], repeated_failure_count=count)["status"] == "recent_or_not_active"


def test_verified_execution_seeded_graph_benchmark():
    from tools.benchmark_verified_execution import run_benchmark

    result = run_benchmark(seed=17, trials=8, obligations=64)
    graph = result["metrics"]["graph"]
    baseline = result["metrics"]["receipt_only"]
    assert graph["false_positive"] == graph["false_negative"] == 0
    assert graph["recall_ppm"] == graph["precision_ppm"] == 1_000_000
    assert baseline["false_negative"] > 0
    assert result["compact_resume_estimated_tokens"] < result["full_contract_estimated_tokens"]
    assert result["graph_projection_seconds"] >= 0


def test_verified_execution_checkpoint_pattern_is_bounded_and_resets_on_evidence():
    from types import SimpleNamespace
    from local_ai_hub.execution_progress import (
        PROGRESS_STATE_KEY, observe_checkpoint, repeated_checkpoint_count,
    )
    from local_ai_hub.verified_execution import evidence_progress

    task = SimpleNamespace(owner="agent", verification_receipts={},
                           checkpoint=SimpleNamespace(state_data={"contract_revision": 1}))
    checkpoint = SimpleNamespace(phase="review", next_action="a", affected_paths=("a.py",),
                                 evidence_ids=(), blockers=())
    for i in range(8):
        checkpoint.next_action = "a" if i % 2 else "b"
        task.checkpoint.state_data[PROGRESS_STATE_KEY] = observe_checkpoint(
            task, checkpoint, now=100 + i, idempotency_key=str(i),
        )
    assert repeated_checkpoint_count(task, now=108) == 4
    assert evidence_progress(created_at=100, now=108, active=True, complete=False,
                             observed_receipt_times=[], repeated_checkpoint_count=4)["status"] == "repeated_checkpoint_pattern"
    replay = observe_checkpoint(task, checkpoint, now=109, idempotency_key="7")
    assert len(replay["samples"]) == 8
    assert replay == task.checkpoint.state_data[PROGRESS_STATE_KEY]
    assert repeated_checkpoint_count(task, now=2000) == 0
    task.verification_receipts["a"] = "new-receipt"
    assert repeated_checkpoint_count(task, now=109) == 0
    new_epoch = observe_checkpoint(task, checkpoint, now=110)
    assert len(new_epoch["samples"]) == 1


def test_verified_execution_graph_steering_rejects_weakening_and_confirmation_cycles():
    from local_ai_hub.execution_problems import record_problem
    from local_ai_hub.execution_steering import revise_graph, revision_proof_cutoffs

    contract = GoalContract("review", acceptance_criteria=("a", "b", "c"),
                            slo_profile={"verified_execution": {"units": {
                                "c": {"depends_on": ["b"], "evidence_type": "source_review"},
                            }}})
    registry = record_problem({}, {"id": "problem", "title": "problem", "criterion": "a",
                                   "resolution_criterion": "b"},
                              criteria=contract.acceptance_criteria, receipt_ids={},
                              reporter="agent", now=1)
    for patch in (
        {"units": {"a": {"depends_on": ["c"]}}},
        {"units": {"c": {"depends_on": []}}},
        {"add_criteria": ["a"]},
        {"units": {"missing": {"priority": 1}}},
    ):
        with pytest.raises(ValueError):
            revise_graph(contract, patch, problems=registry)
    revised, retired = revise_graph(contract, {"add_criteria": ["d"],
                                                "units": {"a": {"depends_on": ["d"]}}},
                                    problems=registry)
    assert revised.acceptance_criteria == ("a", "b", "c", "d")
    assert retired == {"a", "b", "c", "d"}
    _, retired = revise_graph(contract, {"units": {"a": {"priority": 90}}}, problems=registry)
    assert not retired
    assert revision_proof_cutoffs([
        {"recorded_at": 10, "retired_criteria": ["a", "b"]},
        {"recorded_at": 20, "retired_criteria": ["a", "c"]},
        {"recorded_at": 30},
    ]) == {"a": 20.0, "b": 10.0, "c": 20.0}


@pytest.mark.parametrize(("field", "value"), [("dimension", "security"), ("evidence_type", "test")])
def test_graph_metadata_change_retires_only_changed_obligation_and_dependents(field: str, value: str):
    from local_ai_hub.execution_steering import revise_graph

    contract = GoalContract("review", acceptance_criteria=("a", "b", "c"),
                            slo_profile={"verified_execution": {"units": {
                                "b": {"dimension": "general", "evidence_type": "source_review"},
                                "c": {"depends_on": ["b"]},
                            }}})

    revised, retired = revise_graph(
        contract, {"units": {"b": {field: value}}}, problems={},
    )

    assert revised.slo_profile["verified_execution"]["units"]["b"][field] == value
    assert retired == {"b", "c"}


def test_inventory_check_metadata_amendment_preserves_scope_and_retires_generated_obligations():
    from local_ai_hub.execution_steering import revise_graph

    criteria = ("inspect: a.py", "inspect: b.py")
    contract = GoalContract("review inventory", acceptance_criteria=criteria,
                            slo_profile={"verified_execution": {"inventory": {
                                "resources": ["a.py", "b.py"],
                                "checks": [{"name": "inspect", "evidence_type": "source_review"}],
                            }}})

    revised, retired = revise_graph(
        contract,
        {"checks": {"inspect": {"dimension": "security", "evidence_type": "test"}}},
        problems={},
    )

    config = revised.slo_profile["verified_execution"]
    assert config["inventory"]["resources"] == ["a.py", "b.py"]
    assert config["inventory"]["checks"][0]["evidence_type"] == "test"
    assert config["units"]["inspect: a.py"]["dimension"] == "security"
    assert config["units"]["inspect: b.py"]["dimension"] == "security"
    assert retired == set(criteria)

    with pytest.raises(ValueError, match="exact inventory checks"):
        revise_graph(contract, {"checks": {"missing": {"dimension": "security"}}}, problems={})
    with pytest.raises(ValueError, match="invalid execution graph amendment"):
        revise_graph(contract, {"inventory": {"resources": ["changed.py"]}}, problems={})


def test_ci_provider_assets_cleanup_rejects_changed_or_added_assets(tmp_path):
    from tools.ci_provider_assets import cleanup, snapshot

    generated = tmp_path / "generated"
    generated.mkdir()
    (generated / ".gitkeep").touch()
    asset = generated / "instructions.md"
    asset.write_text("expected", encoding="utf-8")
    baseline = snapshot(tmp_path)
    asset.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="changed during tests"):
        cleanup(tmp_path, baseline)
    assert asset.exists()
    asset.write_text("expected", encoding="utf-8")
    extra = generated / "unexpected.json"
    extra.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="changed during tests"):
        cleanup(tmp_path, baseline)
    assert extra.exists() and asset.exists()
    extra.unlink()
    cleanup(tmp_path, baseline)
    assert not asset.exists()
    assert (generated / ".gitkeep").exists()


def test_verified_execution_knowledge_guard_detects_contradiction_and_partial_inventory(tmp_path):
    import hashlib
    import json
    import subprocess

    from local_ai_hub.execution_knowledge_guard import knowledge_consistency
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_state import RepoStateTracker

    project = "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb"
    folder = tmp_path / ".local-ai-hub"
    folder.mkdir()
    (folder / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": project, "mode": "shared",
    }), encoding="utf-8")
    source = tmp_path / "order.py"
    source.write_bytes(b"paid = True\n")
    (tmp_path / ".gitignore").write_text(".local-ai-hub/local/\n", encoding="utf-8")
    subprocess.check_call(["git", "-C", str(tmp_path), "init"])
    subprocess.check_call(["git", "-C", str(tmp_path), "config", "user.name", "VEE Test"])
    subprocess.check_call(["git", "-C", str(tmp_path), "config", "user.email", "vee-test@example.invalid"])
    subprocess.check_call(["git", "-C", str(tmp_path), "add", ".gitignore", "order.py"])
    subprocess.check_call(["git", "-C", str(tmp_path), "commit", "-m", "seed knowledge guard inputs"])
    store = RepoKnowledgeStore(tmp_path)
    evidence = [{"schema_version": 1, "path": "order.py",
                 "content_digest": hashlib.sha256(source.read_bytes()).hexdigest(),
                 "start_line": 1, "end_line": 1}]

    def save(kind, record_id, layer, value):
        record = {"schema_version": 1, "project_id": project, "kind": kind, "id": record_id,
                  "payload": {"title": "Paid order", "statement": "Paid order state",
                              "layer": layer, "claim_key": "order.paid", "claim_value": value},
                  "provenance": {"origin_kind": "manual"}, "evidence": evidence, "relations": []}
        return store.save(record, expected_revision="", owner="operator",
                          idempotency_key=record_id, authorize_write=lambda: True)

    def revision():
        return RepoStateTracker({}).fingerprint(str(tmp_path), force=True)["fingerprint"]

    # Track the inputs so Git fingerprints account for changes in nested files.
    save("business_rule", "intended", "intended", True)
    subprocess.check_call(["git", "-C", str(tmp_path), "add", "."])
    clean = knowledge_consistency(str(tmp_path), revision())
    assert clean["complete"] and clean["status"] == "consistent"
    save("observation", "observed", "observed", False)
    subprocess.check_call(["git", "-C", str(tmp_path), "add", "."])
    result = knowledge_consistency(str(tmp_path), revision())
    assert not result["complete"] and result["blocking_count"] == 1
    assert result["findings_preview"][0]["type"] == "declared_claim_conflict"
    assert not knowledge_consistency(str(tmp_path), "wrong-revision")["complete"]
    (folder / "knowledge/observations/invalid.json").write_text("not JSON", encoding="utf-8")
    subprocess.check_call(["git", "-C", str(tmp_path), "add", "."])
    assert knowledge_consistency(str(tmp_path), revision())["status"] == "partial_inventory"


def test_verified_execution_knowledge_guard_is_strict_opt_in():
    assert normalize_execution(("a",), {"knowledge_guard": True})["knowledge_guard"] is True
    assert "knowledge_guard" not in normalize_execution(("a",), {})
    with pytest.raises(ValueError, match="knowledge_guard"):
        normalize_execution(("a",), {"knowledge_guard": "true"})
