"""Retained workspace roster must match before per-workspace access or admission."""
from unittest.mock import Mock

import pytest

from tests import test_nomic_shadow_api as fixture


def _service():
    rows = [{"workspace": fixture.WORKSPACE, "root": "C:/first"},
            {"workspace": "second-workspace", "root": "C:/second"}]
    return fixture.ShadowServiceTests()._service(
        {"status": "verified", "count": 0, "receipts": []}, project_rows=rows)


@pytest.mark.parametrize("fault", ["extra", "missing_first", "missing_second"])
def test_retained_file_roster_must_match_before_workspace_access(fault):
    service = _service()
    store = service.rag
    connect = store._connect
    if fault == "extra":
        store.extra_roster_rows.append(("files", "private-unregistered"))
    else:
        missing = fixture.WORKSPACE if fault == "missing_first" else "second-workspace"

        def without_workspace():
            con = connect()
            con.execute("DELETE FROM files WHERE workspace=?", (missing,))
            con.commit()
            return con

        store._connect = without_workspace
    store.require_workspace_root = Mock(wraps=store.require_workspace_root)
    store.list_original_document_source_receipts = Mock(wraps=store.list_original_document_source_receipts)
    service._run_embedding_route = Mock()
    result = fixture.ShadowServiceTests()._call(service)
    assert result["error_code"] == "nomic_shadow_retained_roster_mismatch", result
    assert result["operation_not_started"] is True
    assert "private-unregistered" not in repr(result)
    store.require_workspace_root.assert_not_called()
    store.list_original_document_source_receipts.assert_not_called()
    service._run_embedding_route.assert_not_called()


def test_retained_roster_changed_during_inventory_never_dispatches():
    service = _service()
    store = service.rag
    inventory = store.list_original_document_source_receipts

    def changed(workspace, *, standalone_only):
        result = inventory(workspace, standalone_only=standalone_only)
        if not store.extra_roster_rows:
            store.extra_roster_rows.append(("files", "private-unregistered"))
        return result

    store.list_original_document_source_receipts = changed
    service._run_embedding_route = Mock()
    result = fixture.ShadowServiceTests()._call(service)
    assert result["error_code"] == "nomic_shadow_retained_roster_mismatch", result
    assert result["operation_not_started"] is True
    assert "private-unregistered" not in repr(result)
    service._run_embedding_route.assert_not_called()
