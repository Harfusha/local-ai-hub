from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from tools import desktop
from tools.desktop_dispatch import dispatch


def test_architecture_graph_explicit_scope_and_legacy(tmp_path):
    a, b = tmp_path / "alpha", tmp_path / "beta"
    a.mkdir(); b.mkdir()
    roots = [str(a.resolve()), str(b.resolve())]
    result = {"success": True, "nodes": [{"root": root} for root in roots],
              "edges": [{"from": roots[0], "to": roots[1], "type": "shared_package", "label": "sqlite"}]}
    client = Mock()
    client._online.return_value = True
    client.get.return_value = result
    control = SimpleNamespace(_client=lambda: client)
    request = {"op": "architecture_graph", "args": {"roots": roots}}
    assert dispatch(desktop, control, request) == result
    path = client.get.call_args.args[0]
    assert urlsplit(path).path == "/api/cross_project_graph"
    assert parse_qs(urlsplit(path).query) == {"roots": roots}
    assert client.get.call_args.kwargs == {"timeout": 15.0, "requires_heavy_work": False}
    client.close.assert_called_once()
    # Additive coverage must be scoped; legacy absent receipt does not fabricate coverage.
    result["coverage"] = {"roots": [{"root": root} for root in roots]}
    assert dispatch(desktop, control, request) == result
    result["coverage"]["roots"][1]["root"] = "foreign"
    with pytest.raises(RuntimeError, match="coverage"):
        dispatch(desktop, control, request)
    del result["coverage"]
    result["edges"][0]["to"] = "foreign"
    with pytest.raises(RuntimeError, match="evidence"):
        dispatch(desktop, control, request)
    result["edges"] = []
    result["nodes"][1]["root"] = roots[0]
    with pytest.raises(RuntimeError, match="scope"):
        dispatch(desktop, control, request)


def test_architecture_graph_rejects_rootless_duplicate_and_extra_fields(tmp_path):
    client = Mock()
    control = SimpleNamespace(_client=client)
    root = str(tmp_path.resolve())
    for args in ({}, {"roots": [root]}, {"roots": [root, root]},
                 {"roots": [root, root + "\\."], "path": "/api/other"}):
        with pytest.raises(ValueError):
            dispatch(desktop, control, {"op": "architecture_graph", "args": args})
    client.assert_not_called()
