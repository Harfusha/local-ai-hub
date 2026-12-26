from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from local_ai_hub.agent_task_models import GoalContract
from local_ai_hub.verified_execution import (
    _order, execution_projection as _execution_projection, mutation_affected_criteria, normalize_execution,
)


def execution_projection(criteria, config, **kwargs):
    """Declare source-review proof in graph-only fixtures unless a test says otherwise."""
    typed = copy.deepcopy(config)
    typed.setdefault("version", 1)
    units = typed.setdefault("units", {})
    if isinstance(units, dict):
        for criterion in criteria:
            metadata = units.setdefault(criterion, {})
            if isinstance(metadata, dict):
                metadata.setdefault("evidence_type", "source_review")
    inventory = typed.get("inventory")
    if isinstance(inventory, dict):
        for check in inventory.get("checks", []):
            if isinstance(check, dict):
                check.setdefault("evidence_type", "source_review")
    if "receipt_observed_at" not in kwargs:
        normalized = normalize_execution(criteria, typed)
        kwargs["receipt_observed_at"] = {
            criterion: index + 1 for index, criterion in enumerate(_order(criteria, normalized["units"]))
        }
    return _execution_projection(criteria, typed, **kwargs)


def _project(*, satisfied=(), unsatisfied=(), stale=(), blockers=(), complete=False):
    return execution_projection(
        ("api", "consumer", "docs"),
        {"profile": "implementation", "units": {
            "api": {"dimension": "contract", "evidence_type": "source_review"},
            "consumer": {"dimension": "integration", "depends_on": ["api"], "priority": 90,
                         "evidence_type": "source_review"},
            "docs": {"dimension": "documentation", "evidence_type": "source_review"},
        }},
        satisfied=satisfied, unsatisfied=unsatisfied, stale=stale,
        receipt_ids={"consumer": "receipt-consumer", "api": "receipt-api"},
        receipt_gate_complete=complete, blockers=blockers,
    )


def test_inventory_projection_uses_canonical_empty_exclusions():
    result = execution_projection(
        ("inspect: src.py",),
        {"profile": "test", "inventory": {
            "resources": ["src.py"], "checks": [{"name": "inspect"}],
        }},
        satisfied=(), unsatisfied=(), stale=(), receipt_ids={}, receipt_gate_complete=False,
    )

    assert result["inventory"]["excluded_count"] == 0
    assert result["inventory"]["exclusions_preview"] == []


def test_inventory_projection_reports_explicit_exclusions():
    result = execution_projection(
        ("inspect: src.py",),
        {"profile": "test", "inventory": {
            "scope": "changes", "base_revision": "a" * 40,
            "resources": ["src.py"], "checks": [{"name": "inspect"}],
            "exclusions": [{"path": "generated.py", "reason": "generated separately"}],
            "exclusion_policy_sha256": "b" * 64,
        }},
        satisfied=(), unsatisfied=(), stale=(), receipt_ids={}, receipt_gate_complete=False,
    )

    assert result["inventory"]["excluded_count"] == 1
    assert result["inventory"]["exclusions_preview"] == [
        {"path": "generated.py", "reason": "generated separately"},
    ]


def test_inventory_projection_exposes_semantic_impact_as_bounded_unverified_candidates():
    links = [
        {
            "path": f"src/{index}.py", "relation": "likely_dependent", "symbols": ["run"], "count": index,
            "edge_kinds": ["calls"],
            "edge_evidence": [{"kind": "calls", "source": "main", "target": "run", "line": index + 1}],
        }
        for index in range(15)
    ]
    resources = ["src/main.py", *(link["path"] for link in links)]
    result = execution_projection(
        ("inspect: src/main.py", *(f"inspect: {link['path']}" for link in links)),
        {"profile": "test", "inventory": {
            "scope": "changes", "resources": resources,
            "checks": [{"name": "inspect"}], "include_semantic_impact": True,
            "semantic_impact": {
                "status": "conservative_full_repository", "candidate_paths": sorted(link["path"] for link in links),
                "candidate_links": links,
                "analysis": {"status": "candidate_scan", "coverage_complete": False,
                    "dependency_graph_complete": False, "truncated": False, "confidence": 0.4,
                    "freshness": {"status": "not_checked", "checked_paths": 0,
                        "verified_count": 0, "stale_count": 0, "unknown_count": 0}},
            },
        }},
        satisfied=(), unsatisfied=(), stale=(), receipt_ids={}, receipt_gate_complete=False,
    )

    impact = result["inventory"]["semantic_impact"]
    assert impact["status"] == "candidate_only"
    assert impact["coverage"] == "conservative_full_repository"
    assert impact["analysis"]["dependency_graph_complete"] is False
    assert impact["candidate_count"] == 15
    assert len(impact["candidate_links_preview"]) == 12
    assert impact["candidate_links_preview"][0]["edge_evidence"][0]["kind"] == "calls"
    assert impact["preview_truncated"] is True


def test_obligation_pages_include_full_hierarchy_and_stable_snapshot_identity():
    criteria = ("root", "child", "leaf", "done")
    config = {"profile": "release", "units": {
        "root": {"dimension": "contract"},
        "child": {"dimension": "integration", "parent": "root"},
        "leaf": {"dimension": "docs", "parent": "root"},
        "done": {"dimension": "tests"},
    }}

    def page(offset, units=config["units"]):
        return execution_projection(
            criteria, {"profile": "release", "units": units},
            satisfied=("done",), unsatisfied=(), stale=(),
            receipt_ids={"done": "receipt-done"}, receipt_gate_complete=False,
            obligation_offset=offset, obligation_limit=2,
        )

    first, second = page(0), page(2)
    assert first["obligation_page"]["offset"] == 0
    assert first["obligation_page"]["limit"] == 2
    assert first["obligation_page"]["total"] == 4
    assert first["obligation_page"]["next_offset"] == 2
    assert first["obligation_page"]["has_more"] is True
    assert [row["criterion"] for row in first["obligations_preview"]] == ["child", "leaf"]
    assert all(row["parent"] == "root" and row["status"] == "unverified"
               for row in first["obligations_preview"])
    assert second["obligation_page"]["has_more"] is False
    assert second["obligations_preview"][0]["status"] == "verified"
    assert second["obligations_preview"][0]["verified_receipt_id"] == "receipt-done"
    assert second["obligations_preview"][1]["depends_on"] == ["child", "leaf"]
    assert first["obligation_page"]["snapshot_id"] == second["obligation_page"]["snapshot_id"]

    changed_units = {**config["units"], "leaf": {"dimension": "docs", "parent": "child"}}
    assert page(0, changed_units)["obligation_page"]["snapshot_id"] != first["obligation_page"]["snapshot_id"]


def test_contract_round_trip_and_no_aliasing():
    raw = {"verified_execution": {"version": 1, "units": {
        "a": {"evidence_type": "source_review"},
        "b": {"depends_on": ["a"], "evidence_type": "source_review"},
    }}}
    contract = GoalContract("implement", acceptance_criteria=("a", "b"), slo_profile=raw)
    raw["verified_execution"]["units"]["b"]["depends_on"].clear()
    restored = GoalContract.from_dict(contract.to_dict())
    assert restored == contract
    assert restored.slo_profile["verified_execution"]["units"]["b"]["depends_on"] == ["a"]


def test_verified_execution_requires_explicit_evidence_type_for_every_criterion():
    with pytest.raises(ValueError, match="every criterion requires an explicit evidence_type"):
        GoalContract(
            "implement", acceptance_criteria=("tests",),
            slo_profile={"verified_execution": {"version": 1, "profile": "test"}},
        )


def test_mutation_impact_is_transitive_and_fail_closed_for_unknown_inputs():
    criteria = ("review: a.md", "review: b.md", "review: c.md", "review: d.md")
    config = {
        "version": 1,
        "units": {
            "review: a.md": {"evidence_type": "source_review"},
            "review: b.md": {"depends_on": ["review: a.md"], "evidence_type": "source_review"},
            "review: c.md": {"depends_on": ["review: b.md"], "evidence_type": "source_review"},
            "review: d.md": {"evidence_type": "source_review"},
        },
        "inventory": {
            "scope": "repository",
            "resources": ["a.md", "b.md", "c.md", "d.md"],
            "checks": [{"name": "review", "evidence_type": "source_review"}],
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


def test_mutation_impact_tracks_ruby_importers(tmp_path):
    from local_ai_hub.verified_execution import mutation_affected_criteria

    (tmp_path / ".ruby-version").write_text("3.3.0\n", encoding="utf-8")
    (tmp_path / "Gemfile").write_text('source "https://rubygems.org"\n', encoding="utf-8")
    (tmp_path / "Rakefile").write_text("task :test\n", encoding="utf-8")
    (tmp_path / "app.rb").write_text('require_relative "models/user"\n', encoding="utf-8")
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "user.rb").write_text("class User; end\n", encoding="utf-8")
    resources = [".ruby-version", "Gemfile", "Rakefile", "app.rb", "models/user.rb"]
    criteria = tuple(f"review: {path}" for path in resources)
    config = {
        "version": 1,
        "inventory": {
            "scope": "repository",
            "resources": resources,
            "include_language_imports": True,
            "checks": [{"name": "review", "evidence_type": "source_review"}],
        },
        "units": {criterion: {"evidence_type": "source_review"} for criterion in criteria},
    }

    assert mutation_affected_criteria(
        criteria, config, ["models/user.rb"], repository_root=str(tmp_path),
    ) == {"review: app.rb", "review: models/user.rb"}
    assert mutation_affected_criteria(
        criteria, config, ["Rakefile"], repository_root=str(tmp_path),
    ) is None


@pytest.mark.parametrize("config", [
    {"version": 1, "units": {"a": {"depends_on": ["b"]}, "b": {"depends_on": ["a"]}}},
    {"version": 1, "units": {"a": {"depends_on": ["missing"]}}},
    {"version": 1, "units": {"a": {"priority": True}}},
    {"version": 1, "units": {"a": {"verification_cost": True}}},
    {"version": 1, "units": {"a": {"verification_cost": 101}}},
    {"version": 1, "units": {"a": {"risk": True}}},
    {"version": 1, "units": {"a": {"risk": 0}}},
    {"version": 1, "units": {"a": {"risk": 101}}},
    {"version": 1, "units": {"a": {"depends_on": ["a"]}}},
    {"version": 1, "units": {"a": {"parent": "missing"}}},
    {"version": 1, "units": {"a": {"parent": "b"}, "b": {"parent": "a"}}},
    {"version": 1, "units": {"missing": {}}},
    {"version": 1, "required_dimensions": ["security"]},
    {"version": True},
    {"version": 1, "units": {"a": {"status": "verified"}}},
])
def test_reject_invalid_contract_graph(config):
    with pytest.raises(ValueError):
        normalize_execution(("a", "b"), config)


def test_reject_duplicate_or_empty_criteria():
    for criteria in ((), ("a", "a")):
        with pytest.raises(ValueError):
            normalize_execution(criteria, {"version": 1, "units": {key: {"evidence_type": "source_review"}
                                                      for key in criteria}})


def test_verified_execution_requires_explicit_schema_version():
    with pytest.raises(ValueError, match="version"):
        normalize_execution(("a",), {"units": {"a": {"evidence_type": "source_review"}}})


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


def test_next_obligation_uses_declared_verification_cost_after_priority_and_fanout():
    criteria = ("costly", "cheap", "higher priority", "unpriced", "high fanout", "dependent")
    config = normalize_execution(criteria, {"version": 1, "units": {
        "costly": {"evidence_type": "test", "priority": 10, "verification_cost": 90},
        "cheap": {"evidence_type": "test", "priority": 10, "verification_cost": 5},
        "higher priority": {"evidence_type": "test", "priority": 11, "verification_cost": 100},
        "unpriced": {"evidence_type": "test", "priority": 10},
        "high fanout": {"evidence_type": "test", "priority": 10, "verification_cost": 90},
        "dependent": {"evidence_type": "test", "depends_on": ["high fanout"]},
    }})

    result = execution_projection(criteria, config, satisfied=(), unsatisfied=criteria, stale=(),
                                  receipt_ids={}, receipt_gate_complete=False)

    assert result["next_obligation"]["criterion"] == "higher priority"
    after_priority = execution_projection(
        criteria, config, satisfied=("higher priority",),
        unsatisfied=("costly", "cheap", "unpriced", "high fanout", "dependent"),
        stale=(), receipt_ids={}, receipt_gate_complete=False,
    )
    assert after_priority["next_obligation"]["criterion"] == "high fanout"
    after_fanout = execution_projection(
        criteria, config, satisfied=("higher priority", "high fanout"),
        unsatisfied=("costly", "cheap", "unpriced", "dependent"),
        stale=(), receipt_ids={}, receipt_gate_complete=False,
    )
    assert after_fanout["next_obligation"]["criterion"] == "cheap"
    assert after_fanout["next_obligation"]["verification_cost"] == 5


def test_next_obligation_prioritizes_declared_risk_before_verification_cost():
    criteria = ("high risk", "low risk")
    config = normalize_execution(criteria, {"version": 1, "units": {
        "high risk": {"evidence_type": "test", "risk": 90, "verification_cost": 90},
        "low risk": {"evidence_type": "test", "risk": 10, "verification_cost": 1},
    }})

    result = execution_projection(criteria, config, satisfied=(), unsatisfied=criteria, stale=(),
                                  receipt_ids={}, receipt_gate_complete=False)

    assert result["next_obligation"]["criterion"] == "high risk"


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
    config = normalize_execution(criteria, {"version": 1, "units": {
        "project review": {"evidence_type": "source_review"},
        "api review": {"parent": "project review", "evidence_type": "source_review"},
        "desktop review": {"parent": "project review", "evidence_type": "source_review"},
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


def test_nested_obligations_aggregate_beyond_64_children():
    root = "project review"
    branches = tuple(f"package review {index:02}" for index in range(10))
    leaves = tuple(f"file check {index:03}" for index in range(150))
    criteria = (root, *branches, *leaves)
    units = {root: {"evidence_type": "source_review"}}
    units.update({branch: {"parent": root, "evidence_type": "source_review"} for branch in branches})
    units.update({
        leaf: {"parent": branches[index % len(branches)], "evidence_type": "source_review"}
        for index, leaf in enumerate(leaves)
    })
    config = normalize_execution(criteria, {"version": 1, "units": units})

    satisfied = (*criteria[:-1],)
    partial = execution_projection(
        criteria, config, satisfied=satisfied, unsatisfied=(leaves[-1],), stale=(),
        receipt_ids={criterion: f"receipt-{index}" for index, criterion in enumerate(satisfied)},
        receipt_gate_complete=False,
    )

    rows = {item["criterion"]: item for item in partial["remaining_preview"]}
    assert len(criteria) == 161
    assert rows[branches[-1]]["status"] == "dependency_blocked"
    assert rows[root]["status"] == "dependency_blocked"

    complete = execution_projection(
        criteria, config, satisfied=criteria, unsatisfied=(), stale=(),
        receipt_ids={criterion: f"receipt-{index}" for index, criterion in enumerate(criteria)},
        receipt_gate_complete=True,
    )
    assert complete["coverage"] == {
        "total": 161, "verified": 161, "unverified": 0, "stale": 0, "dependency_blocked": 0,
    }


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
    raw = normalize_execution(("a",), {"version": 1, "units": {"a": {
        "dimension": "audit", "evidence_type": "source_review",
    }}})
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
        slo_profile={"verified_execution": {"version": 1,
            "profile": "research",
        "units": {"final review": {"evidence_type": "source_review"}},
            "inventory": {
                "resources": ["article-a", "article-b"],
                "checks": [
                    {"name": "source review", "dimension": "quality", "priority": 50,
                     "evidence_type": "source_review"},
                    {"name": "verify citation", "dimension": "citations", "evidence_type": "test"},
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
        "authority": "declared", "resources": 2, "excluded_count": 0,
        "exclusions_preview": [], "checks": 2, "obligations": 4,
    }
    assert projection["next_obligation"]["criterion"] == "source review: article-a"


def test_inventory_cannot_be_silently_removed_by_criteria_only_update():
    from dataclasses import replace
    contract = GoalContract("review", slo_profile={"verified_execution": {"version": 1,
        "inventory": {"resources": ["a"], "checks": [{"name": "review", "evidence_type": "source_review"}]},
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
        GoalContract("review", slo_profile={"verified_execution": {"version": 1, "inventory": inventory}})


@pytest.mark.parametrize("risk", [True, 0, 101])
def test_inventory_check_rejects_invalid_declared_risk(risk):
    with pytest.raises(ValueError, match="risk"):
        GoalContract("review", slo_profile={"verified_execution": {"version": 1,
            "inventory": {"resources": ["a"], "checks": [{
                "name": "review", "evidence_type": "source_review", "risk": risk,
            }]},
        }})


def test_inventory_rejects_conflicting_generated_metadata():
    with pytest.raises(ValueError):
        GoalContract("review", slo_profile={"verified_execution": {"version": 1,
            "inventory": {"resources": ["a"], "checks": [{"name": "review", "dimension": "security"}]},
            "units": {"review: a": {"dimension": "general"}},
        }})


def test_inventory_check_dependencies_apply_per_resource():
    contract = GoalContract("review", slo_profile={"verified_execution": {"version": 1,
        "inventory": {"resources": ["a", "b"], "checks": [
            {"name": "inspect", "risk": 85, "verification_cost": 25, "evidence_type": "source_review"},
            {"name": "verify", "depends_on": ["inspect"], "priority": 90,
             "risk": 40, "verification_cost": 10, "evidence_type": "test"},
        ]},
    }})
    config = contract.slo_profile["verified_execution"]
    assert config["units"]["verify: a"]["depends_on"] == ["inspect: a"]
    assert config["units"]["inspect: a"]["verification_cost"] == 25
    assert config["units"]["verify: a"]["verification_cost"] == 10
    assert config["units"]["inspect: a"]["risk"] == 85
    assert config["units"]["verify: a"]["risk"] == 40
    assert config["units"]["verify: b"]["depends_on"] == ["inspect: b"]
    assert GoalContract.from_dict(contract.to_dict()) == contract
    result = execution_projection(contract.acceptance_criteria, config,
                                  satisfied=("inspect: a",), unsatisfied=("verify: a", "inspect: b", "verify: b"),
                                  stale=(), receipt_ids={}, receipt_gate_complete=False)
    assert result["coverage"]["dependency_blocked"] == 1
    assert result["next_obligation"]["criterion"] == "verify: a"


def test_inventory_symbol_targets_are_canonical_and_inventory_scoped():
    raw = {"version": 1, "inventory": {
        "scope": "changes", "resources": ["src/users.py"],
        "checks": [{"name": "review", "evidence_type": "source_review"}],
    }, "units": {"review: src/users.py": {
        "symbols": [
            {"path": "src/users.py", "name_path": "Users.route"},
            {"path": "src/users.py", "name_path": "Users"},
        ],
    }}}
    contract = GoalContract("review users", slo_profile={"verified_execution": raw})
    targets = contract.slo_profile["verified_execution"]["units"]["review: src/users.py"]["symbols"]
    assert targets == [
        {"path": "src/users.py", "name_path": "Users"},
        {"path": "src/users.py", "name_path": "Users.route"},
    ]

    raw["units"]["review: src/users.py"]["symbols"] = [
        {"path": "src/other.py", "name_path": "Users.route"},
    ]
    with pytest.raises(ValueError, match="declared inventory"):
        GoalContract("review users", slo_profile={"verified_execution": raw})


@pytest.mark.parametrize("checks", [
    [{"name": "inspect", "depends_on": ["missing"]}],
    [{"name": "a", "depends_on": ["b"]}, {"name": "b", "depends_on": ["a"]}],
])
def test_inventory_check_dependencies_reject_invalid_graph(checks):
    with pytest.raises(ValueError):
        GoalContract("review", slo_profile={"verified_execution": {"version": 1,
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


def test_evidence_progress_reports_checkpoint_blockers_before_stagnation():
    from local_ai_hub.verified_execution import evidence_progress

    result = evidence_progress(
        created_at=10, now=2000, active=True, complete=False,
        observed_receipt_times=[], checkpoint_blocker_count=1,
    )
    assert result["status"] == "checkpoint_blocked"
    assert result["checkpoint_blockers"] == 1
    assert "resolve the checkpoint blocker or wait" in result["recommended_action"].casefold()
    from local_ai_hub.verified_execution import execution_resume_summary
    summary = execution_resume_summary({"checkpoint_blocker_count": 1, "progress": result})
    assert "checkpoint blocker is recorded" in summary.casefold()


def test_resume_summary_routes_to_open_blocking_problem_before_next_obligation():
    from local_ai_hub.verified_execution import execution_resume_summary

    summary = execution_resume_summary({
        "coverage": {"verified": 1, "total": 2},
        "problems": {
            "blocking_open": 1,
            "open_preview": [{"id": "problem-1", "criterion": "API contract", "blocking": True}],
        },
        "next_obligation": {"criterion": "run integration tests"},
        "progress": {"status": "open_blocking_problem"},
    })

    assert "problem-1" in summary
    assert "API contract" in summary
    assert "resolve" in summary.casefold()
    assert "Next obligation: run integration tests" not in summary


def test_evidence_progress_distinguishes_task_bound_active_operations():
    from local_ai_hub.verified_execution import evidence_progress

    result = evidence_progress(
        created_at=10, now=2000, active=True, complete=False,
        observed_receipt_times=[], checkpoint_churn_count=6,
        active_operation_count=1,
    )
    assert result["status"] == "active_operation"
    assert result["active_operation_count"] == 1
    assert "wait" in result["recommended_action"].casefold()


def test_execution_resume_summary_explains_update_migration_recovery():
    from local_ai_hub.verified_execution import execution_resume_summary

    summary = execution_resume_summary({
        "checkpoint_blocker_count": 1,
        "migration_recovery": {
            "required": True,
            "reason": "The update migrated this task with placeholder evidence types.",
            "action": "The task owner must explicitly review every evidence_type.",
        },
    })
    assert "update migration requires owner review" in summary.casefold()
    assert "task owner must explicitly review" in summary.casefold()


def test_evidence_progress_surfaces_open_problems_scope_and_knowledge_gaps():
    from local_ai_hub.verified_execution import evidence_progress

    base = dict(created_at=10, now=2000, active=True, complete=False,
                observed_receipt_times=[])
    problem = evidence_progress(**base, blocking_problem_count=1)
    assert problem["status"] == "open_blocking_problem"
    assert "authorized signed disposition" in problem["recommended_action"]
    assert evidence_progress(**base, scope_incomplete=True)["status"] == "scope_incomplete"
    drift = evidence_progress(**base, scope_drift=True, scope_incomplete=True)
    assert drift["status"] == "scope_drift"
    assert "reconcile" in drift["recommended_action"].casefold()
    assert evidence_progress(**base, knowledge_incomplete=True)["status"] == "knowledge_incomplete"


def test_completion_attempts_are_durable_and_scoped_to_current_evidence(tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.agent_events import AgentStateStore
    from local_ai_hub.execution_progress import (
        record_completion_attempt, repeated_completion_attempt_count,
    )

    task = SimpleNamespace(
        task_id="task-progress", owner="agent-1", verification_receipts={},
        checkpoint=SimpleNamespace(state_data={"contract_revision": 2, "mutation_generation": 3}),
    )
    store = AgentStateStore(tmp_path / "state.sqlite3")
    for key in ("attempt-1", "attempt-2", "attempt-3"):
        assert record_completion_attempt(
            store, task, repository_revision="rev-a", actor="agent-1",
            idempotency_key=key, now=100,
        ).succeeded()

    assert repeated_completion_attempt_count(
        store, task, repository_revision="rev-a", now=100,
    ) == 3
    assert repeated_completion_attempt_count(
        store, task, repository_revision="rev-b", now=100,
    ) == 0
    task.verification_receipts["criterion"] = "receipt-1"
    assert repeated_completion_attempt_count(
        store, task, repository_revision="rev-a", now=100,
    ) == 0


def test_inventory_projection_preserves_exact_resource_and_check_identity():
    from local_ai_hub.verified_execution import execution_resume_summary

    contract = GoalContract("review", slo_profile={"verified_execution": {
        "version": 1, "inventory": {"resources": ["module: detail.py"], "checks": [
            {"name": "inspect", "evidence_type": "source_review", "risk": 70,
             "verification_cost": 20},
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
    assert unit["risk"] == 70
    assert unit["verification_cost"] == 20
    assert "Declared resource: module: detail.py; check: inspect" in execution_resume_summary(result)
    assert "Required evidence: source_review" in execution_resume_summary(result)
    assert "Declared risk score: 70/100" in execution_resume_summary(result)
    assert "Declared verification cost estimate: 20/100" in execution_resume_summary(result)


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
    contract = GoalContract("review collection", slo_profile={"verified_execution": {"version": 1,
        "inventory": {"resources": resources, "checks": [
            {"name": "inspect", "evidence_type": "source_review"},
            {"name": "verify", "depends_on": ["inspect"], "evidence_type": "test"},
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
    config["units"].update({key: {**config["units"].get(key, {}), "evidence_type": "source_review"}
                            for key in criteria})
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


def test_blocking_problem_prioritizes_its_confirmation_dependencies():
    criteria = ("unrelated", "confirmation", "blocked")
    config = {"units": {key: {"evidence_type": "source_review"} for key in criteria}}
    result = execution_projection(
        criteria, config, satisfied=(), unsatisfied=criteria, stale=(),
        receipt_ids={}, receipt_gate_complete=False,
        confirmation_dependencies={"blocked": ["confirmation"]}, blocking_criteria=["blocked"],
    )
    assert result["next_obligation"]["criterion"] == "confirmation"


@pytest.mark.parametrize("times", [None, {"api": 20, "consumer": 20}])
def test_dependency_requires_strictly_later_observation(times):
    criteria = ("api", "consumer")
    config = {"units": {"api": {"evidence_type": "source_review"},
                        "consumer": {"evidence_type": "test", "depends_on": ["api"]}}}
    result = execution_projection(
        criteria, config, satisfied=criteria, unsatisfied=(), stale=(),
        receipt_ids={key: key for key in criteria}, receipt_gate_complete=True,
        receipt_observed_at=times,
    )
    assert result["dependency_stale_criteria"] == ["consumer"]
    assert not result["ready_for_completion_attempt"]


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


def test_verified_execution_benchmark_cli_resolves_source_checkout_without_pythonpath():
    root = Path(__file__).resolve().parents[2]
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    result = subprocess.run(
        [sys.executable, "tools/benchmark_verified_execution.py", "--seed", "17",
         "--trials", "1", "--obligations", "4"],
        cwd=root, env=env, text=True, capture_output=True, timeout=30, check=False,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["benchmark"] == "synthetic_graph_invalidity_v1"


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


def test_checkpoint_claim_ids_do_not_count_as_verified_progress_and_churn_is_detected():
    from types import SimpleNamespace
    from local_ai_hub.execution_progress import (
        PROGRESS_STATE_KEY, checkpoint_churn_count, observe_checkpoint, progress_epoch,
        repeated_checkpoint_count,
    )
    from local_ai_hub.verified_execution import evidence_progress

    state = {"contract_revision": 1}
    task = SimpleNamespace(owner="agent", verification_receipts={},
                           checkpoint=SimpleNamespace(state_data=state))
    checkpoint = SimpleNamespace(phase="review", next_action="inspect", affected_paths=(),
                                 blockers=(), evidence_ids=("claim-1",))
    state[PROGRESS_STATE_KEY] = observe_checkpoint(task, checkpoint, now=100)
    checkpoint.evidence_ids = ("claim-2",)
    state[PROGRESS_STATE_KEY] = observe_checkpoint(task, checkpoint, now=101)
    assert repeated_checkpoint_count(task, now=101) == 2

    for index in range(2, 8):
        checkpoint.next_action = f"unverified step {index}"
        checkpoint.evidence_ids = (f"claim-{index}",)
        state[PROGRESS_STATE_KEY] = observe_checkpoint(task, checkpoint, now=100 + index)
    assert checkpoint_churn_count(task, now=108) == 8
    progress = evidence_progress(
        created_at=100, now=108, active=True, complete=False, observed_receipt_times=[],
        checkpoint_churn_count=8,
    )
    assert progress["status"] == "checkpoint_churn_without_evidence"
    assert "long-running operation" in progress["recommended_action"]
    assert checkpoint_churn_count(task, now=2000) == 0
    state["mutation_generation"] = 1
    assert checkpoint_churn_count(task, now=108) == 0
    state[PROGRESS_STATE_KEY] = {
        "epoch": progress_epoch(task),
        "samples": [{"digest": "a" * 64, "time": 107, "request": ""}],
    }
    reset = observe_checkpoint(task, checkpoint, now=108)
    assert reset["version"] == 2
    assert len(reset["samples"]) == 1


def test_verified_execution_checkpoint_cycle_is_reported_with_recovery_step():
    from types import SimpleNamespace
    from local_ai_hub.execution_progress import (
        PROGRESS_STATE_KEY, observe_checkpoint, repeated_checkpoint_cycle_count,
    )
    from local_ai_hub.verified_execution import evidence_progress

    task = SimpleNamespace(owner="agent", verification_receipts={},
                           checkpoint=SimpleNamespace(state_data={"contract_revision": 1}))
    checkpoint = SimpleNamespace(phase="verify", next_action="inspect A", affected_paths=("a.py",),
                                 evidence_ids=(), blockers=())
    for i, action in enumerate(("inspect A", "inspect B", "inspect A", "inspect B")):
        checkpoint.next_action = action
        task.checkpoint.state_data[PROGRESS_STATE_KEY] = observe_checkpoint(
            task, checkpoint, now=100 + i, idempotency_key=str(i),
        )

    assert repeated_checkpoint_cycle_count(task, now=104) == 4
    progress = evidence_progress(
        created_at=100, now=104, active=True, complete=False, observed_receipt_times=[],
        repeated_checkpoint_cycle_count=4,
    )
    assert progress["status"] == "checkpoint_cycle"
    assert "Stop alternating steps" in progress["recommended_action"]

    task.verification_receipts["a"] = "new-receipt"
    assert repeated_checkpoint_cycle_count(task, now=105) == 0


def test_verified_execution_graph_steering_rejects_weakening_and_confirmation_cycles():
    from local_ai_hub.execution_problems import record_problem
    from local_ai_hub.execution_steering import revise_graph, revision_proof_cutoffs

    contract = GoalContract("review", acceptance_criteria=("a", "b", "c"),
                            slo_profile={"verified_execution": {"version": 1, "units": {
                                "a": {"evidence_type": "source_review"},
                                "c": {"depends_on": ["b"], "evidence_type": "source_review"},
                                "b": {"evidence_type": "source_review"},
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
                                                "units": {"d": {"evidence_type": "source_review"},
                                                          "a": {"depends_on": ["d"]}}},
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
                            slo_profile={"verified_execution": {"version": 1, "units": {
                                "a": {"evidence_type": "source_review"},
                                "b": {"dimension": "general", "evidence_type": "source_review"},
                                "c": {"depends_on": ["b"], "evidence_type": "source_review"},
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
                            slo_profile={"verified_execution": {"version": 1, "inventory": {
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


def test_ci_provider_assets_restores_instructions_and_cleans_generated(tmp_path):
    from tools.ci_provider_assets import INSTRUCTION_PATHS, capture, cleanup, prepare

    for relative in INSTRUCTION_PATHS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"local working-copy edit")

    generated = tmp_path / "generated"
    generated.mkdir()
    (generated / ".gitkeep").touch()
    preexisting = generated / "operator.json"
    preexisting.write_bytes(b"preexisting generated-tree data")
    prepared = prepare(tmp_path)
    asset = generated / "instructions.md"
    asset.write_bytes(b"expected")
    for relative in INSTRUCTION_PATHS:
        (tmp_path / relative).write_bytes(b"generated")
    baseline = capture(tmp_path, prepared)
    cleanup(tmp_path, baseline)
    assert not asset.exists()
    assert (generated / ".gitkeep").exists()
    assert preexisting.read_bytes() == b"preexisting generated-tree data"
    assert all((tmp_path / relative).read_bytes() == b"local working-copy edit" for relative in INSTRUCTION_PATHS)


def test_ci_provider_assets_rejects_instruction_mutation_without_cleanup(tmp_path):
    from tools.ci_provider_assets import INSTRUCTION_PATHS, capture, cleanup, prepare

    for relative in INSTRUCTION_PATHS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"original")
    generated = tmp_path / "generated"
    generated.mkdir()
    prepared = prepare(tmp_path)
    asset = generated / "instructions.md"
    asset.write_bytes(b"expected")
    for relative in INSTRUCTION_PATHS:
        (tmp_path / relative).write_bytes(b"generated")
    baseline = capture(tmp_path, prepared)
    (tmp_path / INSTRUCTION_PATHS[0]).write_bytes(b"test mutation")
    with pytest.raises(ValueError, match="provider instruction changed during tests"):
        cleanup(tmp_path, baseline)
    assert asset.exists()
    assert (tmp_path / INSTRUCTION_PATHS[0]).read_bytes() == b"test mutation"


def test_ci_provider_assets_cleanup_rejects_changed_or_added_assets(tmp_path):
    from tools.ci_provider_assets import INSTRUCTION_PATHS, capture, cleanup, prepare

    for relative in INSTRUCTION_PATHS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"original")
    generated = tmp_path / "generated"
    generated.mkdir()
    (generated / ".gitkeep").touch()
    prepared = prepare(tmp_path)
    asset = generated / "instructions.md"
    asset.write_bytes(b"expected")
    for relative in INSTRUCTION_PATHS:
        (tmp_path / relative).write_bytes(b"generated")
    baseline = capture(tmp_path, prepared)
    asset.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="changed during tests"):
        cleanup(tmp_path, baseline)
    assert asset.exists()
    asset.write_bytes(b"expected")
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
    unit = {"version": 1, "units": {"a": {"evidence_type": "source_review"}}}
    assert normalize_execution(("a",) , {**unit, "knowledge_guard": True})["knowledge_guard"] is True
    assert "knowledge_guard" not in normalize_execution(("a",), unit)
    with pytest.raises(ValueError, match="knowledge_guard"):
        normalize_execution(("a",), {"version": 1, "knowledge_guard": "true"})


def test_verified_execution_independent_critic_is_strict_opt_in():
    unit = {"version": 1, "units": {"a": {"evidence_type": "source_review"}}}
    assert normalize_execution(("a",), {**unit, "require_independent_critic": True})[
        "require_independent_critic"
    ] is True
    assert "require_independent_critic" not in normalize_execution(("a",), unit)
    with pytest.raises(ValueError, match="require_independent_critic"):
        normalize_execution(("a",), {"version": 1, "require_independent_critic": "true"})
