from copy import deepcopy
import json

import pytest

from tools.audit_preprocess_inventory import reconcile_pages


def _pages(root):
    projects = [
        {"root": str(root / ws), "workspace": ws, "root_available": ws != "c",
         "status": "complete", "content_state": state}
        for ws, state in (("a", "indexed"), ("b", "metadata_only_alias"),
                          ("c", "unavailable"), ("d", "empty"))
    ]
    rag = [
        {"workspace_id": ws, "registration_status": "registered", "root": str(root / ws),
         "root_available": ws != "c", "files": 1, "chunks": 2}
        for ws in ("a", "b", "c")
    ] + [{"workspace_id": "z", "registration_status": "unregistered", "files": 1, "chunks": 1}]
    projects[1]["private_note"] = "private-fixture-content"
    rag[1]["private_note"] = "private-fixture-content"
    pp, rp = [], []
    for offset in (0, 2):
        pp.append({"success": True, "scope": "all_projects", "summary_scope": "page",
                   "revision_scope": "authorized_registered_roots", "inventory_revision": "a" * 64,
                   "total_projects": 4, "registered_count": 4, "invalid_count": 0,
                   "offset": offset, "next_offset": offset + 2 if offset < 2 else None,
                   "projects": projects[offset:offset + 2]})
        rp.append({"success": True, "total": 4, "count": 2, "offset": offset,
                   "next_offset": offset + 2 if offset < 2 else None,
                   "has_more": offset < 2, "truncated": False, "workspaces": rag[offset:offset + 2]})
    return pp, rp


def test_reconcile_complete_pages_preserves_metadata_only_and_missing_records(tmp_path):
    pp, rp = _pages(tmp_path)
    before = deepcopy((pp, rp))
    report = reconcile_pages(pp, rp)
    assert report["registered_count"] == 4 and report["rag_workspace_count"] == 4
    assert report["metadata_only"] == ["b"]
    assert report["missing_roots"] == ["c"]
    assert report["registered_without_rag"] == ["d"]
    assert report["unregistered_rag"] == ["z"]
    assert report["unavailable_with_rag"] == ["c"]
    assert report["metadata_only_with_rag"] == ["b"]
    assert report["retained_counts"] == {
        "b": {"files": 1, "chunks": 2}, "c": {"files": 1, "chunks": 2},
        "z": {"files": 1, "chunks": 1},
    }
    assert str(tmp_path) not in json.dumps(report)
    assert report["activation_allowed"] is report["coverage_verified"] is report["atomic_snapshot"] is False
    assert "private-fixture-content" not in json.dumps(report)
    assert (pp, rp) == before


def test_reconcile_known_zero():
    pp = [{"success": True, "scope": "all_projects", "summary_scope": "page",
           "revision_scope": "authorized_registered_roots", "inventory_revision": "a" * 64,
           "total_projects": 0, "registered_count": 0, "invalid_count": 0,
           "offset": 0, "next_offset": None, "projects": []}]
    rp = [{"success": True, "total": 0, "count": 0, "offset": 0, "next_offset": None,
           "has_more": False, "truncated": False, "workspaces": []}]
    report = reconcile_pages(pp, rp)
    assert report["registered_count"] == report["rag_workspace_count"] == 0
    assert all(report[key] == [] for key in ("metadata_only", "missing_roots",
               "registered_without_rag", "unregistered_rag", "unavailable_with_rag"))
    assert report["activation_allowed"] is report["coverage_verified"] is report["atomic_snapshot"] is False


@pytest.mark.parametrize("damage", [
    "missing_project_page", "missing_rag_page", "duplicate_project", "duplicate_rag",
    "root_mismatch", "revision_drift", "project_total", "rag_total", "bool_total",
    "bad_offset", "bad_next", "truncated", "unknown_registration", "failed_page",
])
def test_reconcile_rejects_incomplete_or_contradictory_pages(tmp_path, damage):
    pp, rp = _pages(tmp_path)
    if damage == "missing_project_page":
        pp.pop()
    elif damage == "missing_rag_page":
        rp.pop()
    elif damage == "duplicate_project":
        pp[1]["projects"][0] = deepcopy(pp[0]["projects"][0])
    elif damage == "duplicate_rag":
        rp[1]["workspaces"][0] = deepcopy(rp[0]["workspaces"][0])
    elif damage == "root_mismatch":
        rp[0]["workspaces"][0]["root"] = str(tmp_path / "different")
    elif damage == "revision_drift":
        pp[1]["inventory_revision"] = "b" * 64
    elif damage == "project_total":
        pp[1]["total_projects"] = 5
    elif damage == "rag_total":
        rp[1]["total"] = 5
    elif damage == "bool_total":
        rp[0]["total"] = True
    elif damage == "bad_offset":
        rp[1]["offset"] = 1
    elif damage == "bad_next":
        pp[0]["next_offset"] = 1
    elif damage == "truncated":
        rp[0]["truncated"] = True
    elif damage == "unknown_registration":
        rp[0]["workspaces"][0]["registration_status"] = "unknown"
    else:
        pp[1]["success"] = False
    with pytest.raises(ValueError):
        reconcile_pages(pp, rp)


def test_cli_accepts_summary_pages_and_keeps_unknown_availability_separate(tmp_path, monkeypatch, capsys):
    import io
    import sys

    from tools.audit_preprocess_inventory import main

    pp, rp = _pages(tmp_path)
    for page in pp:
        page.update(truncated=True, project_detail_level="summary")
    pp[0]["projects"][0]["root_available"] = rp[0]["workspaces"][0]["root_available"] = None
    data = json.dumps({"project_pages": pp, "rag_pages": rp}).encode()
    monkeypatch.setattr(sys, "argv", ["audit_preprocess_inventory", "--reconcile-pages"])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data)))
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["uninspectable_roots"] == ["a"]
    assert result["unavailable_with_rag"] == ["a", "c"]
    assert result["missing_roots"] == ["c"]


@pytest.mark.parametrize("damage", ["duplicate", "availability", "truncated", "partial", "scope", "pending"])
def test_cli_rejects_bad_envelopes_without_exposing_inputs(tmp_path, damage, monkeypatch, capsys):
    import io
    import sys

    from tools.audit_preprocess_inventory import main

    pp, rp = _pages(tmp_path)
    if damage == "availability":
        rp[0]["workspaces"][0]["root_available"] = False
    elif damage == "truncated":
        pp[0]["truncated"] = True
    elif damage == "partial":
        pp[1]["projects"][1]["status_read_complete"] = False
    elif damage == "scope":
        pp[1]["revision_scope"] = "page"
    elif damage == "pending":
        rp[1]["in_progress"] = True
    data = json.dumps({"project_pages": pp, "rag_pages": rp})
    if damage == "duplicate":
        data = '{"rag_pages": [],' + data[1:]
    monkeypatch.setattr(sys, "argv", ["audit_preprocess_inventory", "--reconcile-pages"])
    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(data.encode())))
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    captured = capsys.readouterr()
    assert not captured.out and "Invalid or incomplete inventory pages" in captured.err
    assert "private-fixture-content" not in captured.err
