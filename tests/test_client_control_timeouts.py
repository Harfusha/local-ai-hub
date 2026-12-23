from unittest.mock import patch

from local_ai_hub.client import HubClient


def test_short_control_calls_use_control_timeout():
    client = HubClient.__new__(HubClient)
    with patch.object(client, "post", return_value={"success": True}) as post:
        client.get_task("task", root="C:/project")
        client.list_tasks(root="C:/project")
        client.find_memory(root="C:/project")
        client.cancel_job("job")
        client.coord("task_get", task_id="task", root="C:/project")
        client.coord("task_list", root="C:/project")
        client.coord("memory_find", root="C:/project")
    assert post.call_count == 7
    assert all(call.kwargs["timeout"] == 15.0 for call in post.call_args_list)
