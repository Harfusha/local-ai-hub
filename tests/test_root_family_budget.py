from local_ai_hub.budget import RootFamilyBudget, estimate_tokens
from local_ai_hub import mcp_server


def test_root_family_budget_rejects_new_work_with_actionable_reason():
    budget = RootFamilyBudget()
    budget.reserve("woodbound", input_tokens=100, limit=100, owner="execution-a")
    result = budget.reserve("woodbound", input_tokens=1, limit=100, owner="execution-b")
    assert result["status"] == "rejected"
    assert result["reason"] == "root_family_budget_exceeded"


def test_duplicate_scope_is_coalesced_and_fanout_is_bounded():
    budget = RootFamilyBudget(max_active_scopes=1)
    first = budget.reserve("family", input_tokens=1, scope="src/a.py", owner="execution-a")
    duplicate = budget.reserve("family", input_tokens=1, scope="src/a.py", owner="execution-b")
    second = budget.reserve("family", input_tokens=1, scope="src/b.py", owner="execution-c")
    assert first["status"] == "accepted"
    assert duplicate["status"] == "coalesced"
    assert duplicate["reservation_id"] == first["reservation_id"]
    assert second["status"] == "rejected"
    assert second["reason"] == "fanout_scope_limit_exceeded"


def test_coalesced_caller_cannot_release_another_execution_reservation():
    budget = RootFamilyBudget()
    first = budget.reserve("family", input_tokens=7, scope="task/action", owner="execution-a")
    duplicate = budget.reserve("family", input_tokens=9, scope="task/action", owner="execution-b")

    refused = budget.release(duplicate["reservation_id"], owner="execution-b")
    assert refused["status"] == "owner_mismatch"
    assert budget.used_tokens("family") == 7

    released = budget.release(first["reservation_id"], owner="execution-a")
    assert released["status"] == "released"
    assert budget.used_tokens("family") == 0


def test_release_is_idempotent_and_unknown_ids_do_not_change_budget():
    budget = RootFamilyBudget()
    reservation = budget.reserve("family", input_tokens=7, owner="execution-a")

    assert budget.release("wrong-id", owner="execution-a")["status"] == "not_found"
    assert budget.used_tokens("family") == 7
    assert budget.release(reservation["reservation_id"], owner="wrong-owner")["status"] == "owner_mismatch"
    assert budget.used_tokens("family") == 7
    assert budget.release(reservation["reservation_id"], owner="execution-a")["status"] == "released"
    assert budget.release(reservation["reservation_id"], owner="execution-a")["status"] == "not_found"
    assert budget.used_tokens("family") == 0


def test_reset_discards_old_reservations_before_new_budget_usage():
    budget = RootFamilyBudget()
    old = budget.reserve("family", input_tokens=7, scope="old", owner="old-run")

    budget.reset("family")
    current = budget.reserve("family", input_tokens=5, scope="current", owner="new-run")

    assert budget.release(old["reservation_id"], owner="old-run")["status"] == "not_found"
    assert budget.used_tokens("family") == 5
    assert budget.release(current["reservation_id"], owner="new-run")["status"] == "released"
    assert budget.used_tokens("family") == 0


def test_reservation_requires_explicit_owner():
    result = RootFamilyBudget().reserve("family", input_tokens=7)

    assert result["status"] == "rejected"
    assert result["reason"] == "reservation_owner_required"


def test_nested_mcp_wrapper_does_not_release_parent_context(monkeypatch):
    budget = RootFamilyBudget()
    parent = budget.reserve("family", input_tokens=5, owner="parent-execution")
    monkeypatch.setattr(mcp_server, "ROOT_FAMILY_BUDGET", budget)
    reservation = {"reservation_id": parent["reservation_id"], "owner": "parent-execution"}
    token = mcp_server._CURRENT_ROOT_FAMILY_RESERVATION.set(reservation)
    try:
        child = mcp_server._release_root_family_on_exit(lambda: "child-result")

        assert child() == "child-result"
        assert mcp_server._CURRENT_ROOT_FAMILY_RESERVATION.get() == reservation
        assert budget.used_tokens("family") == 5
    finally:
        mcp_server._release_root_family_reservation()
        mcp_server._CURRENT_ROOT_FAMILY_RESERVATION.reset(token)


def test_coalesced_task_action_returns_in_progress_without_calling_backend(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.mcp_tools_task import local_ai_task

    root = str(tmp_path)
    task_id = "task-1"
    family = mcp_server.hashlib.sha1(
        mcp_server._client_root(root).encode("utf-8", "replace"), usedforsecurity=False
    ).hexdigest()[:16]
    budget = RootFamilyBudget(default_limit=1000)
    budget.reserve(family, input_tokens=128, scope=f"{task_id}:compress", owner="first-call")
    monkeypatch.setattr("local_ai_hub.mcp_tools_task._task_reservation_scope",
                        lambda task, action, _inputs: f"{task}:{action}")
    monkeypatch.setattr(mcp_server, "ROOT_FAMILY_BUDGET", budget)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(tasks=True, has_any_model=lambda: True))
    monkeypatch.setattr(mcp_server, "_load_task_context", lambda **_kwargs: ("", {"success": True}))

    def backend_must_not_run(*_args, **_kwargs):
        raise AssertionError("coalesced admission must not dispatch another backend request")

    monkeypatch.setattr(mcp_server.CLIENT, "post", backend_must_not_run)

    result = local_ai_task(
        action="compress", text="short input", max_tokens=128, task_id=task_id, root=root,
    )

    assert result["success"] is False
    assert result["coalesced"] is True
    assert result["in_progress"] is True
    assert result["operation_not_started"] is True
    assert result["request_not_sent"] is True
    assert result["retryable"] is False
    assert result["terminal"] is False
    assert result["budget"]["status"] == "coalesced"


def test_root_family_budget_counts_prompt_and_output_allowance(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from local_ai_hub.mcp_tools_task import local_ai_task

    root = str(tmp_path)
    budget = RootFamilyBudget(default_limit=400)
    monkeypatch.setattr(mcp_server, "ROOT_FAMILY_BUDGET", budget)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "operational_mode_gate_error", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(mcp_server, "configured_state_dir", lambda *_args, **_kwargs: "")
    monkeypatch.setattr(mcp_server, "FEATURES", SimpleNamespace(tasks=True, has_any_model=lambda: True))
    monkeypatch.setattr(mcp_server, "_load_task_context", lambda **_kwargs: ("", {"success": True}))
    family = mcp_server.hashlib.sha1(
        mcp_server._client_root(root).encode("utf-8", "replace"), usedforsecurity=False
    ).hexdigest()[:16]
    admitted_usage = []

    def backend(*_args, **_kwargs):
        admitted_usage.append(budget.used_tokens(family))
        return {"success": True, "text": "compressed"}

    monkeypatch.setattr(mcp_server.CLIENT, "post", backend)
    budgeted_call = mcp_server._release_root_family_on_exit(local_ai_task)

    result = budgeted_call(
        action="compress", text="x" * 2000, max_tokens=128, task_id="task-large", root=root,
    )

    assert result["success"] is False
    assert result["budget"]["reason"] == "root_family_budget_exceeded"
    assert result["budget"]["used"] == 0

    budgeted_call(action="compress", text="small", max_tokens=128, task_id="task-small", root=root)
    assert admitted_usage == [estimate_tokens("small") + 128]


def test_shipped_defaults_leave_task_fanout_to_runtime():
    import tomllib
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    for path in (root / "defaults.toml", root / "src/local_ai_hub/defaults.toml"):
        with path.open("rb") as stream:
            workflow = tomllib.load(stream)["workflow"]
        assert workflow["root_family_token_budget"] == 0
