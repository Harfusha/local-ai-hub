from local_ai_hub.http_server import _http_mode_policy
from local_ai_hub.mcp_server import _classify_mcp_operation
from local_ai_hub.operational_mode import scoped_plan_board_read


def test_default_board_query_is_bounded_read():
    payload = {"plan_id": "plan_example", "root": "C:/example"}
    assert scoped_plan_board_read(payload)
    assert _http_mode_policy("POST", "/api/coord/plan_board_view", payload) == "gaming_read"
    assert _classify_mcp_operation("local_ai_coord", {"action": "plan_board_view", **payload}) == (
        "plan_board_view", False)
    assert not scoped_plan_board_read({**payload, "query": "free text"})
    assert _classify_mcp_operation("local_ai_coord", {"action": "plan_task_edit", **payload})[1]
