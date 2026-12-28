"""Project configuration saves must invalidate registered preprocessing."""

import json
from urllib.request import Request, urlopen

from tests.test_http_route_operation_acceptance import running_http_hub
from tests.test_preprocess_behavioral_bindings import indexed_project


def test_http_project_config_save_requeues_without_watcher(indexed_project, monkeypatch):
    root, base, pre, _index = indexed_project
    monkeypatch.setattr(pre, "_yield", lambda: False)
    assert pre.register(str(root))["success"]
    assert pre._step_inventory(dict(pre._project_row(str(root))))
    pre._set_project(str(root), status="complete", phase="complete")
    before = pre._project_row(str(root))["inventory_request_generation"]

    request = Request(
        base + "/api/project/config",
        data=json.dumps({"root": str(root), "confirmed": True, "expected_revision": "missing",
                         "patch": {"exclude_paths": ["orders.py"]}}).encode(),
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urlopen(request, timeout=15) as response:
        result = json.load(response)
    assert result["success"] and result["changed"]
    assert result["inventory_refresh"] == "accepted"
    row = pre._project_row(str(root))
    assert row["phase"] == "inventory"
    assert row["inventory_request_generation"] > before
    assert pre._step_inventory(dict(row))
    from contextlib import closing
    with closing(pre._connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM file_refs WHERE root=?", (str(root),)).fetchone()[0] == 0
