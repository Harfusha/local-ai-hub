from types import SimpleNamespace

from local_ai_hub.operational_mode import scoped_plan_board_read
from local_ai_hub.operation_contracts import validate_operation_arguments
from local_ai_hub.repo_plan import workspace as workspace_module
from local_ai_hub.repo_plan.workspace import RepoPlanWorkspace


def test_board_continues_past_search_window(tmp_path, monkeypatch):
    plans = tmp_path / "plans"
    plans.mkdir()
    for i in range(3):
        (plans / f"plan_{i}.plan.json").touch()

    def read_plan(path):
        index = int(path.split("_")[1].split(".")[0])
        return ({"id": f"plan_{index}", "tasks": {
            f"task_{index}_{n}": {"title": "Task"} for n in range(1000)
        }}, "revision")

    board = object.__new__(RepoPlanWorkspace)
    board.repo_root = tmp_path
    board.plans_dir = plans
    board.storage = SimpleNamespace(read_plan_file=read_plan)
    monkeypatch.setattr(workspace_module, "get_git_context", lambda _: (None, None))
    result = board.get_board_view(offset=2048, limit=100)
    assert result["total_items"] == 3000
    assert result["next_offset"] == 2148
    assert len(result["columns"]["planned"]) == 100


def test_briefing_counts_all_tasks_and_separates_cancelled(tmp_path, monkeypatch):
    from local_ai_hub.service_coordination import ServiceCoordinationMixin

    board = object.__new__(RepoPlanWorkspace)
    board.repo_root = tmp_path
    board.plans_dir = tmp_path
    (tmp_path / "example.plan.json").touch()
    tasks = {f"task_{i}": {"work_status": "done"} for i in range(50)}
    tasks["withdrawn"] = {"work_status": "cancelled"}
    tasks["waiting"] = {"work_status": "blocked"}
    board.storage = SimpleNamespace(read_plan_file=lambda _: ({"id": "plan_example", "tasks": tasks}, "rev"))
    monkeypatch.setattr(workspace_module, "get_git_context", lambda _: (None, None))
    service = SimpleNamespace(_plan_workspace=lambda *_: board)
    briefing = ServiceCoordinationMixin.session_briefing(service, str(tmp_path), ["board"])
    counts = briefing["board_summary"]
    assert counts["total"] == 52
    assert counts["blocked"] == counts["cancelled"] == 1
    assert counts["planned"] == 0
    assert briefing["partial"] is True
    assert board.get_board_view(offset=50)["columns"]["cancelled"][0]["task_id"] == "withdrawn"


def test_board_contract_and_scoped_read_accept_late_page(tmp_path):
    args = {"root": str(tmp_path), "plan_id": "plan_example", "offset": 2048, "limit": 100}
    assert scoped_plan_board_read(args)
    assert validate_operation_arguments("local_ai_coord", "plan_board_view", args) is None
