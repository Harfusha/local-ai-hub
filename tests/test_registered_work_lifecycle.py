import json
import sqlite3
from contextlib import closing

from local_ai_hub.registered_operation_inventory import _page_rows, _query_fields, _project_row


def test_work_inventory_uses_visible_finalization_state():
    with closing(sqlite3.connect(":memory:")) as con:
        con.row_factory = sqlite3.Row
        con.execute("CREATE TABLE work_orders(root,work_id,state,created_at,updated_at,"
                    "cancel_requested,payload_json,result_json)")
        for work_id, state, barrier in (("a", "complete", "pending_finalization"),
                                        ("b", "complete", "released"),
                                        ("c", "executing", "pending_finalization")):
            con.execute("INSERT INTO work_orders VALUES(?,?,?,?,?,?,?,?)",
                        ("/root", work_id, state, 1, 2, 0, "{}", json.dumps({"task_barrier_status": barrier})))
        options = _query_fields({"kind": ["work_orders"], "state": ["finalizing"]})
        total, rows = _page_rows(con, ("/root",), options)
        assert total == 1
        assert _project_row("work_orders", rows[0], frozenset({"/root"}))["state"] == "finalizing"
        assert rows[0]["work_id"] == "a"
        options["state"] = "complete"
        total, rows = _page_rows(con, ("/root",), options)
        assert total == 1 and rows[0]["work_id"] == "b"
