import pytest

from local_ai_hub.plan_execution import partition_coverage


def config(index, digest="a" * 64, checks=None):
    return {"inventory": {"checks": checks or ["review"], "partition": {
        "manifest_sha256": digest, "size": 10, "total": 3, "index": index,
    }}}


def test_partitions_require_full_disjoint_manifest():
    assert partition_coverage([config(0), config(1), config(2)])[0]["complete"]
    result = partition_coverage([config(0), config(2), config(2)])[0]
    assert not result["complete"]
    assert result["missing_preview"] == [1]
    assert result["duplicate_count"] == 1


@pytest.mark.parametrize(("task_offset", "task_limit"), [
    (-1, 1), (0, 0), (0, 129), (True, 1), (0, False),
])
def test_execution_page_rejects_invalid_bounds(task_offset, task_limit):
    from local_ai_hub.plan_execution import plan_execution_preview

    with pytest.raises(ValueError, match="task page"):
        plan_execution_preview(None, "plan", None, None, None,
                               task_offset=task_offset, task_limit=task_limit)


def test_partitions_never_combine_different_checks_or_manifests():
    groups = partition_coverage([config(0), config(1, checks=["test"]),
                                 config(2, digest="b" * 64)])
    assert len(groups) == 3
    assert not any(group["complete"] for group in groups)


def test_partitions_never_combine_different_exclusion_reasons():
    first, second, third = config(0), config(1), config(2)
    for item in (first, second):
        item["inventory"]["exclusions"] = [{"path": "a.py", "reason": "generated"}]
    third["inventory"]["exclusions"] = [{"path": "a.py", "reason": "out of scope"}]
    groups = partition_coverage([first, second, third])
    assert len(groups) == 2
    assert not any(group["complete"] for group in groups)


def test_partitions_never_combine_different_static_import_policies():
    first, second, third = config(0), config(1), config(2)
    first["inventory"]["include_python_imports"] = True
    second["inventory"]["include_python_imports"] = True
    groups = partition_coverage([first, second, third])
    assert len(groups) == 2
    assert not any(group["complete"] for group in groups)


def test_partitions_never_combine_different_execution_policy_metadata():
    variants = (
        ("include_language_imports", True, False),
        ("include_semantic_impact", True, False),
        ("exclusion_policy_sha256", "a" * 64, "b" * 64),
        ("language_import_impact", {"status": "conservative_full_repository"}, None),
        ("semantic_impact", {"status": "conservative_full_repository", "candidate_paths": []}, None),
    )
    for field, accepted, changed in variants:
        first, second, third = config(0), config(1), config(2)
        for item in (first, second):
            item["inventory"][field] = accepted
        third["inventory"][field] = changed

        groups = partition_coverage([first, second, third])

        assert len(groups) == 2, field
        assert not any(group["complete"] for group in groups), field


def test_partition_presence_does_not_imply_verified_coverage():
    configs = [config(0), config(1), config(2)]
    result = partition_coverage(configs, verified=[True, False, True])[0]
    assert result["complete"]
    assert not result["verified_complete"]
    assert result["verified_partitions"] == 2
    assert result["unverified_preview"] == [1]
    assert partition_coverage(configs, verified=[True] * 3)[0]["verified_complete"]


def test_duplicate_verified_partitions_do_not_complete_manifest():
    result = partition_coverage([config(0), config(1), config(2), config(2)],
                                verified=[True] * 4)[0]
    assert result["verified_partitions"] == 3
    assert not result["verified_complete"]


def test_plan_preview_aggregates_only_available_obligation_coverage(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import agent_tasks, verification_rules
    from local_ai_hub.repo_plan import agent_bridge
    from local_ai_hub.plan_execution import plan_execution_preview

    root = str(tmp_path)
    specs = {
        "a": {"title": "Inspect consumers", "description": "Review API callers.",
              "acceptance_criteria": ["inspect"], "work_status": "done",
              "depends_on": [{"plan_id": "plan", "task_id": "b"}]},
        "b": {"title": "Review API", "description": "Check contract.",
              "acceptance_criteria": ["inspect"], "work_status": "done", "depends_on": []},
    }
    snapshot = {"plan": {"tasks": specs}, "file_revision": "plan-rev",
                "rel_path": "plan.json"}
    workspace = SimpleNamespace(repo_root=tmp_path, get_plan=lambda _: snapshot)
    task = SimpleNamespace(
        contract=SimpleNamespace(acceptance_criteria=("inspect",), slo_profile={"verified_execution": {"version": 1, }}),
        context=SimpleNamespace(session_id="session"), checkpoint=SimpleNamespace(state_data={}),
        status=SimpleNamespace(value="completed"),
    )
    binding = SimpleNamespace(plan_task_id="a", task_id="task-a", bound_at=1,
                              plan_rel_path="plan.json", session_id="session", contract_revision=1)
    monkeypatch.setattr(agent_tasks, "_task_scope_root", lambda _: root)
    monkeypatch.setattr(agent_bridge, "TaskBindingManager",
                        lambda _: SimpleNamespace(bindings_for_plan=lambda _: [binding]))
    monkeypatch.setattr(verification_rules, "evaluate_project_completion",
                        lambda *args, **kwargs: SimpleNamespace(complete=True, execution={
                            "coverage": {"total": 1, "verified": 1},
                            "dimensions": {"general": {"total": 1, "verified": 1}},
                        }))
    store = SimpleNamespace(get=lambda key: task if key == "task-a" else None)
    verifier = SimpleNamespace(state_store=SimpleNamespace(db_path=tmp_path / "state.sqlite"))
    tracker = SimpleNamespace(fingerprint=lambda *args, **kwargs: {"fingerprint": "repo-rev"})
    result = plan_execution_preview(workspace, "plan", store, verifier, tracker)
    assert not result["complete"]
    assert result["counts"] == {"dependency_unverified": 1, "unbound": 1}
    aggregate = result["obligation_coverage"]
    assert aggregate["partial"]
    assert aggregate["tasks_with_coverage"] == 1
    assert aggregate["counts"]["verified"] == aggregate["counts"]["total"] == 1
    assert aggregate["dimensions"] == {"general": {"total": 1, "verified": 1}}
    rows = {row["plan_task_id"]: row for row in result["tasks"]}
    assert rows["a"]["title"] == "Inspect consumers"
    assert rows["a"]["description"] == "Review API callers."
    assert rows["a"]["work_status"] == "done"
    assert rows["a"]["depends_on"] == [{"plan_id": "plan", "task_id": "b"}]


def test_plan_preview_aggregates_full_supported_task_limit(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import agent_tasks, verification_rules
    from local_ai_hub.repo_plan import agent_bridge
    from local_ai_hub.plan_execution import plan_execution_preview

    root = str(tmp_path)
    specs = {
        f"task-{index:03}": {"acceptance_criteria": ["inspect"], "work_status": "done"}
        for index in range(1000)
    }
    snapshot = {"plan": {"tasks": specs}, "file_revision": "plan-rev", "rel_path": "plan.json"}
    tasks = {}
    bindings = []
    for plan_task_id in specs:
        task_id = f"bound-{plan_task_id}"
        tasks[task_id] = SimpleNamespace(
            contract=SimpleNamespace(acceptance_criteria=("inspect",), slo_profile={"verified_execution": {"version": 1, }}),
            context=SimpleNamespace(session_id="session"), checkpoint=SimpleNamespace(state_data={}),
            status=SimpleNamespace(value="completed"),
        )
        bindings.append(SimpleNamespace(
            plan_task_id=plan_task_id, task_id=task_id, bound_at=1,
            plan_rel_path="plan.json", session_id="session", contract_revision=1,
        ))

    monkeypatch.setattr(agent_tasks, "_task_scope_root", lambda _: root)
    monkeypatch.setattr(agent_bridge, "TaskBindingManager",
                        lambda _: SimpleNamespace(bindings_for_plan=lambda _: bindings))
    monkeypatch.setattr(verification_rules, "evaluate_project_completion",
                        lambda *args, **kwargs: SimpleNamespace(complete=True, execution={
                            "coverage": {"total": 1, "verified": 1},
                            "dimensions": {"general": {"total": 1, "verified": 1}},
                        }))
    store = SimpleNamespace(get=tasks.get)
    verifier = SimpleNamespace(state_store=SimpleNamespace(db_path=tmp_path / "state.sqlite"))
    tracker = SimpleNamespace(fingerprint=lambda *args, **kwargs: {"fingerprint": "repo-rev"})

    result = plan_execution_preview(
        SimpleNamespace(repo_root=tmp_path, get_plan=lambda _: snapshot), "plan", store, verifier, tracker,
        task_offset=0, task_limit=24,
    )

    assert result["complete"]
    assert result["scanned_tasks"] == result["total_tasks"] == 1000
    assert result["counts"] == {"verified": 1000}
    assert len(result["tasks"]) == 24
    assert result["task_page"] == {
        "offset": 0, "limit": 24, "total": 1000, "next_offset": 24, "has_more": True,
    }
    assert result["obligation_coverage"]["partial"] is False
    assert result["obligation_coverage"]["counts"] == {
        "total": 1000, "verified": 1000, "unverified": 0, "stale": 0, "dependency_blocked": 0,
    }

    next_page = plan_execution_preview(
        SimpleNamespace(repo_root=tmp_path, get_plan=lambda _: snapshot), "plan", store, verifier, tracker,
        task_offset=24, task_limit=24,
    )
    assert next_page["complete"]
    assert next_page["execution_snapshot_id"] == result["execution_snapshot_id"]
    assert [row["plan_task_id"] for row in result["tasks"] + next_page["tasks"]] == [
        f"task-{index:03}" for index in range(48)
    ]
    assert next_page["task_page"]["next_offset"] == 48


def test_verified_dependency_closure_scales_linearly_for_large_graphs():
    from local_ai_hub.plan_execution import verified_dependency_closure

    class CountedSpecs(dict):
        lookups = 0

        def get(self, key, default=None):
            self.lookups += 1
            return super().get(key, default)

        def __contains__(self, key):
            self.lookups += 1
            return super().__contains__(key)

        def __getitem__(self, key):
            self.lookups += 1
            return super().__getitem__(key)

    size = 512
    candidates = {("plan", f"task-{index}") for index in range(size)}
    specs = CountedSpecs({
        ("plan", f"task-{index}"): {
            "depends_on": ([{"plan_id": "plan", "task_id": f"task-{index - 1}"}]
                           if index else []),
        }
        for index in range(size)
    })

    assert verified_dependency_closure(specs, candidates) == candidates
    assert specs.lookups <= 3 * size


def test_plan_actionability_requires_verified_local_dependencies_and_defers_external():
    from local_ai_hub.plan_execution import plan_actionability

    tasks = {
        "api": {"depends_on": [], "work_status": "done"},
        "consumer": {"depends_on": [{"plan_id": "p", "task_id": "api"}]},
        "integration": {"depends_on": [{"plan_id": "p", "task_id": "consumer"}]},
        "external": {"depends_on": [{"plan_id": "other", "task_id": "done"}]},
        "blocked": {"depends_on": [], "work_status": "blocked"},
        "conflict": {"depends_on": []},
        "cancelled": {"depends_on": [], "work_status": "cancelled"},
    }
    statuses = {"api": "verified", "consumer": "incomplete", "conflict": "binding_conflict"}
    rows = [{"plan_task_id": key, "status": statuses.get(key, "unbound")} for key in tasks]
    result = plan_actionability("p", tasks, rows)
    assert result["ready_count"] == 1
    assert result["next_plan_task"]["plan_task_id"] == "consumer"
    assert result["waiting_count"] == 4
    waiting = {row["plan_task_id"]: row for row in result["waiting_preview"]}
    assert waiting["external"]["waiting_preview"][0]["reason"] == "external_plan_unchecked"
    assert waiting["integration"]["waiting_preview"][0]["reason"] == "local_dependency_unverified"
    assert waiting["conflict"]["reason"] == "task_blocked_or_binding_conflict"
    rows[0]["status"] = "incomplete"
    assert plan_actionability("p", tasks, rows)["next_plan_task"]["plan_task_id"] == "api"


def test_verified_plan_rows_require_transitive_prerequisites():
    from local_ai_hub.plan_execution import reconcile_plan_dependencies

    def spec(*deps):
        return {"depends_on": [{"plan_id": plan, "task_id": task} for plan, task in deps]}

    tasks = {
        "root": spec(),
        "mid": spec(("p", "root")),
        "leaf": spec(("p", "mid")),
        "other": spec(),
        "external": spec(("external", "done")),
        "cycle1": spec(("p", "cycle2")),
        "cycle2": spec(("p", "cycle1")),
    }
    rows = [{"plan_task_id": name, "status": "incomplete" if name == "root" else "verified"}
            for name in tasks]
    result = {row["plan_task_id"]: row for row in reconcile_plan_dependencies("p", tasks, rows)}
    assert result["root"]["status"] == "incomplete"
    assert result["other"]["status"] == "verified"
    for task in ("mid", "leaf", "external", "cycle1", "cycle2"):
        assert result[task]["status"] == "dependency_unverified"
        assert result[task]["receipt_status"] == "verified"
    rows[0]["status"] = "verified"
    result = {row["plan_task_id"]: row for row in reconcile_plan_dependencies("p", tasks, rows)}
    assert result["leaf"]["status"] == "verified"
    assert result["cycle1"]["status"] == "dependency_unverified"


def test_cross_plan_preview_resolves_only_current_canonical_prerequisites(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import agent_tasks, verification_rules
    from local_ai_hub.repo_plan import agent_bridge
    from local_ai_hub.plan_execution import plan_execution_preview

    root = str(tmp_path)

    def spec(*deps):
        return {"acceptance_criteria": ["inspect"], "work_status": "done",
                "depends_on": [{"plan_id": p, "task_id": t} for p, t in deps]}

    chain = [f"p{index:02}" for index in range(32)]
    snapshots = {
        "a": {"plan": {"tasks": {"leaf": spec((chain[0], "root"))}},
              "file_revision": "a-rev", "rel_path": "a.json"},
    }
    for index, plan in enumerate(chain):
        dependency = ((chain[index + 1], "root"),) if index + 1 < len(chain) else ()
        snapshots[plan] = {
            "plan": {"tasks": {"root": spec(*dependency)}},
            "file_revision": f"{plan}-rev", "rel_path": f"{plan}.json",
        }
    tasks = {}
    bindings = {}
    plan_tasks = [("a", "leaf"), *((plan, "root") for plan in chain)]
    for plan, task in plan_tasks:
        key = f"{plan}-{task}"
        tasks[key] = SimpleNamespace(
            contract=SimpleNamespace(acceptance_criteria=("inspect",),
                                     slo_profile={"verified_execution": {"version": 1, }}),
            context=SimpleNamespace(session_id="session"), checkpoint=SimpleNamespace(state_data={}),
            status=SimpleNamespace(value="completed"),
        )
        bindings[plan] = [SimpleNamespace(plan_task_id=task, task_id=key, bound_at=1,
                                          plan_rel_path=f"{plan}.json", session_id="session", contract_revision=1)]
    monkeypatch.setattr(agent_tasks, "_task_scope_root", lambda _: root)
    monkeypatch.setattr(agent_bridge, "TaskBindingManager",
                        lambda _: SimpleNamespace(bindings_for_plan=lambda plan: bindings[plan]))
    invalid = set()
    evaluated = []

    def verify(_store, task_id, **kwargs):
        evaluated.append(task_id)
        assert kwargs["current_revision"] == "repo-rev"
        return SimpleNamespace(complete=task_id not in invalid, execution={
            "coverage": {"total": 1, "verified": 1, "unverified": 0,
                         "stale": 0, "dependency_blocked": 0},
            "dimensions": {"general": {"total": 1, "verified": 1}},
        })

    monkeypatch.setattr(verification_rules, "evaluate_project_completion", verify)
    workspace = SimpleNamespace(repo_root=tmp_path, get_plan=snapshots.__getitem__)
    store = SimpleNamespace(get=tasks.get)
    verifier = SimpleNamespace(state_store=SimpleNamespace(db_path=tmp_path / "state.sqlite"))
    tracker = SimpleNamespace(fingerprint=lambda *args, **kwargs: {"fingerprint": "repo-rev"})
    result = plan_execution_preview(workspace, "a", store, verifier, tracker)
    assert result["complete"]
    assert result["referenced_dependencies"]["verified_tasks"] == 32
    assert result["graph_tasks"] == 33
    assert result["task_page"]["total"] == 33
    assert result["obligation_coverage"]["counts"]["total"] == 33
    assert result["obligation_coverage"]["tasks_with_coverage"] == 33
    assert evaluated == ["a-leaf", *(f"{plan}-root" for plan in chain)]
    invalid.add(f"{chain[-1]}-root")
    result = plan_execution_preview(workspace, "a", store, verifier, tracker)
    assert not result["complete"]
    assert result["counts"] == {"dependency_unverified": 1}
    assert result["referenced_dependencies"]["unresolved_count"] == 32
    hierarchy = {(row["plan_id"], row["plan_task_id"]): row for row in result["tasks"]}
    assert hierarchy[(chain[-2], "root")]["status"] == "dependency_unverified"
    assert hierarchy[(chain[-2], "root")]["receipt_status"] == "verified"
    assert result["actionability"]["waiting_preview"][0]["waiting_preview"][0]["reason"] == "external_dependency_unverified"
    invalid.clear()
    snapshots[chain[-1]]["plan"]["tasks"]["root"] = spec(("a", "leaf"))
    result = plan_execution_preview(workspace, "a", store, verifier, tracker)
    assert not result["complete"]
    assert result["referenced_dependencies"]["verified_tasks"] == 0


def test_cross_plan_preview_aggregates_beyond_single_plan_task_limit(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from local_ai_hub import agent_tasks, verification_rules
    from local_ai_hub.repo_plan import agent_bridge
    from local_ai_hub.plan_execution import plan_execution_preview

    root = str(tmp_path)
    dependency_count = 1001
    dependencies = [
        {"plan_id": f"child-{index // 1000}", "task_id": f"task-{index:04}"}
        for index in range(dependency_count)
    ]
    task_spec = {"acceptance_criteria": ["inspect"], "work_status": "done", "depends_on": []}
    snapshots = {
        "root": {"plan": {"tasks": {"root-task": {
            "acceptance_criteria": ["inspect"], "work_status": "done", "depends_on": dependencies,
        }}}, "file_revision": "root-rev", "rel_path": "root.json"},
        "child-0": {"plan": {"tasks": {}}, "file_revision": "child-0-rev", "rel_path": "child-0.json"},
        "child-1": {"plan": {"tasks": {}}, "file_revision": "child-1-rev", "rel_path": "child-1.json"},
    }
    tasks = {}
    bindings = {"root": [], "child-0": [], "child-1": []}
    for plan_id, task_id in [("root", "root-task"), *[(item["plan_id"], item["task_id"]) for item in dependencies]]:
        key = f"{plan_id}-{task_id}"
        tasks[key] = SimpleNamespace(
            contract=SimpleNamespace(
                acceptance_criteria=("inspect",),
                slo_profile={"verified_execution": {"version": 1}},
            ),
            context=SimpleNamespace(session_id="session"),
            checkpoint=SimpleNamespace(state_data={}),
            status=SimpleNamespace(value="completed"),
        )
        if plan_id != "root":
            snapshots[plan_id]["plan"]["tasks"][task_id] = task_spec
        bindings[plan_id].append(SimpleNamespace(
            plan_task_id=task_id, task_id=key, bound_at=1,
            plan_rel_path=snapshots[plan_id]["rel_path"], session_id="session", contract_revision=1,
        ))

    monkeypatch.setattr(agent_tasks, "_task_scope_root", lambda _: root)
    monkeypatch.setattr(agent_bridge, "TaskBindingManager",
                        lambda _: SimpleNamespace(bindings_for_plan=lambda plan: bindings[plan]))
    monkeypatch.setattr(verification_rules, "evaluate_project_completion",
                        lambda *args, **kwargs: SimpleNamespace(complete=True, execution={
                            "coverage": {"total": 1, "verified": 1, "unverified": 0,
                                         "stale": 0, "dependency_blocked": 0},
                            "dimensions": {"general": {"total": 1, "verified": 1}},
                        }))
    workspace = SimpleNamespace(repo_root=tmp_path, get_plan=snapshots.__getitem__)
    store = SimpleNamespace(get=tasks.get)
    verifier = SimpleNamespace(state_store=SimpleNamespace(db_path=tmp_path / "state.sqlite"))
    tracker = SimpleNamespace(fingerprint=lambda *args, **kwargs: {"fingerprint": "repo-rev"})

    result = plan_execution_preview(workspace, "root", store, verifier, tracker, task_limit=2)

    assert result["complete"]
    assert result["graph_tasks"] == dependency_count + 1
    assert result["referenced_dependencies"]["scanned_references"] == dependency_count
    assert result["referenced_dependencies"]["verified_tasks"] == dependency_count
    assert result["truncated"] is False
    assert result["task_page"]["total"] == dependency_count + 1
    assert result["task_page"]["has_more"] is True
    assert result["obligation_coverage"]["counts"]["verified"] == dependency_count + 1


@pytest.mark.parametrize(
    ("dependency_count", "clock_values", "expected_scanned", "expected_omitted", "expected_truncated"),
    [(65, None, 65, 0, False), (4097, None, 4096, 1, True), (1, (0.0, 16.0), 0, 0, True)],
)
def test_cross_plan_preview_bounds_dependency_traversal(
        tmp_path, monkeypatch, dependency_count, clock_values, expected_scanned, expected_omitted,
        expected_truncated):
    from types import SimpleNamespace

    from local_ai_hub.repo_plan import agent_bridge
    from local_ai_hub import plan_execution as plan_execution_module
    from local_ai_hub.plan_execution import plan_execution_preview

    dependencies = [
        {"plan_id": f"external-{index // 900:02}", "task_id": f"task-{index:04}"}
        for index in range(dependency_count)
    ]
    snapshots = {"root": {"plan": {"tasks": {"root-task": {"depends_on": dependencies}}},
                          "file_revision": "root-rev", "rel_path": "root.json"}}
    for index in range(dependency_count):
        plan_id = f"external-{index // 900:02}"
        tasks = snapshots.setdefault(plan_id, {
            "plan": {"tasks": {}}, "file_revision": f"{plan_id}-rev", "rel_path": f"{plan_id}.json",
        })["plan"]["tasks"]
        tasks[f"task-{index:04}"] = {"depends_on": []}
    workspace = SimpleNamespace(repo_root=tmp_path, get_plan=snapshots.__getitem__)
    monkeypatch.setattr(agent_bridge, "TaskBindingManager",
                        lambda _: SimpleNamespace(bindings_for_plan=lambda _: []))
    if clock_values is not None:
        clock = iter(clock_values)
        monkeypatch.setattr(
            plan_execution_module, "time",
            SimpleNamespace(monotonic=lambda: next(clock, 16.0)), raising=False,
        )

    result = plan_execution_preview(
        workspace, "root", SimpleNamespace(get=lambda _: None),
        SimpleNamespace(state_store=SimpleNamespace(db_path=tmp_path / "state.sqlite")),
        SimpleNamespace(fingerprint=lambda *args, **kwargs: {"fingerprint": "repo-rev"}),
    )

    assert result["referenced_dependencies"]["scanned_tasks"] == expected_scanned
    assert result["referenced_dependencies"]["scanned_references"] == expected_scanned
    assert result["referenced_dependencies"]["unresolved_count"] == dependency_count
    assert result["referenced_dependencies"]["limits"] == {
        "cross_plan_task_references": 4096,
        "pending_dependency_edges": 4096,
        "evaluation_seconds": 15.0,
    }
    assert result["referenced_dependencies"]["truncated"] is expected_truncated
    assert result["referenced_dependencies"]["omitted_dependency_edges"] == expected_omitted
    if dependency_count == 65:
        assert result["referenced_dependencies"]["pending_preview"] == []
    if dependency_count == 4097:
        assert result["referenced_dependencies"]["omitted_dependency_preview"] == [
            {"plan_id": "external-04", "task_id": "task-4096"}
        ]
    assert result["complete"] is False
    assert result["obligation_coverage"]["partial"] is True
    assert result["truncated"] is expected_truncated
    if expected_truncated:
        assert result["actionability"]["status"] == "partial_or_changed_snapshot"
    else:
        assert result["actionability"]["next_plan_task"] is None
