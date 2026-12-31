"""Wire-only page scope and continuation tests, no real backend."""
from local_ai_hub import mcp_server
from local_ai_hub.mcp_wire import _mcp_budget_payload, _mcp_wire_view
from local_ai_hub.token_accounting import json_tokens

SUMMARY = {
    "status_counts": {"waiting": 1},
    "queue_summary": {"scope":"page","registered_projects":1,"queued_projects":0,"running_slots":0,"waiting_projects":1,"waiting_indicator_projects":1,"paused_projects":0,"error_projects":0,"retry_cooldown_projects":0,"recheck_scheduled_projects":0},
    "registered_content_summary": {"scope":"page","registered_projects":1,"checkout_candidates":1,"metadata_only_projects":0,"missing_projects":0,"uninspectable_projects":0,"configured_phases_complete":0,"inventory_known_empty":0,"inventory_known_nonempty":0,"inventory_unknown":1,"observed_inventory_files":None,"observed_inventory_projects":0,"observed_file_totals_scope":"known_inventory_only","content_coverage_state":"not_measured","source_index_current_files":None,"linked_current_card_files":None,"content_ready_projects":None},
    "content_ready_projects": 0, "empty_projects": 0, "metadata_only_aliases": 0,
    "activity_snapshot": {"state":"unknown","sampled_at":None,"executing_projects":None,"reserved_projects":None},
}
def page(n, *, offset=0, total=10, row_text=20):
    rows = [{"root":f"C:/example/{i}", "status":"waiting","phase":"rag","active_detail":"waiting for capacity "*row_text,
             "phase_progress_counts":None,
             "content_coverage":{"preprocessing_eligibility":"checkout_candidate","inventory_state":"unknown","content_coverage_state":"not_measured"}}
            for i in range(offset,offset+n)]
    import copy
    summary = copy.deepcopy(SUMMARY)
    summary["status_counts"]["waiting"] = n
    summary["queue_summary"]["registered_projects"] = n
    summary["registered_content_summary"]["registered_projects"] = n
    return {"success":True,"scope":"all_projects","summary_scope":"page","inventory_revision":"a"*64,
            "revision_scope":"registered_roots","registered_count":total,"invalid_count":0,"total_projects":total,
            "offset":offset,"next_offset":offset+n if offset+n<total else None,"projects":rows,**summary}

def invoke(value,budget):
    contents,result=_mcp_budget_payload("local_ai_repo",{"action":"preprocess_status","mode":"all_projects",
                                 "max_response_tokens":budget,"response_profile":"minimal"},value)
    wire={"content":[c.model_dump(mode="json",exclude_none=True) for c in contents],"structuredContent":result,"isError":False}
    assert json_tokens(wire)<=budget
    return result

def test_interrupted_page_keeps_explicit_unknown_status_on_every_wire_prefix():
    source = page(8, total=8)
    source.update(status_read_complete=False, status_counts={"unknown": 8},
                  queue_summary={"scope": "page"})
    for key in ("registered_content_summary", "content_ready_projects", "empty_projects", "metadata_only_aliases"):
        source.pop(key)
    source["projects"] = [
        {"root": f"C:/projects/example-{i}", "status": "unknown", "status_read_complete": False}
        for i in range(8)
    ]
    for budget in (500, 600, 700, 1100):
        result = invoke(source, budget)
        assert result["success"] is True and result["status_read_complete"] is False
        count = len(result["projects"])
        assert count > 0 and result["projects"] == source["projects"][:count]
        assert result["next_offset"] == (count if count < 8 else None)


def test_full_page_retains_truthful_server_summary():
    source=page(2)
    result=invoke(source,4000)
    assert result["projects"]==source["projects"]
    assert result["summary_scope"]=="page"
    assert result["registered_content_summary"]==source["registered_content_summary"]
    assert result["next_offset"]==2
    assert "summary_omitted" not in result

def test_shortened_page_does_not_count_undelivered_rows():
    source=page(4)
    result=invoke(source,1100)
    assert result["success"] is True
    assert 0<len(result["projects"])<4
    assert result["projects"]==source["projects"][:len(result["projects"])]
    assert result["next_offset"]==len(result["projects"])
    assert result["inventory_revision"]==source["inventory_revision"]
    assert result["summary_scope"]=="omitted_for_wire_budget" and result["summary_omitted"] is True
    assert not set(SUMMARY).intersection(result)
    assert source["summary_scope"]=="page" and source["status_counts"]["waiting"]==4

def test_complete_single_row_survives_summary_budget():
    source=page(1)
    result=invoke(source,720)
    assert result["success"] is True
    assert result["projects"]==source["projects"]
    assert result["next_offset"]==1
    assert result["summary_omitted"] is True and not set(SUMMARY).intersection(result)

def test_local_compact_fallback_preserves_row_identity_and_marks_omitted_detail():
    source=page(1,row_text=200)
    result=invoke(source,512)
    assert result["success"] is True and result["next_offset"]==1
    assert result["inventory_revision"]==source["inventory_revision"]
    assert result["project_detail_level"]=="summary" and result["truncated"] is True
    assert result["summary_omitted"] is True
    assert not set(SUMMARY).intersection(result)
    row=result["projects"][0]
    assert all(row[field]==source["projects"][0][field] for field in ("root","status","phase"))
    assert len(row.get("active_detail",""))<=256
    assert source["projects"][0]["active_detail"]=="waiting for capacity "*200


def test_single_mandatory_row_identity_rejection_requires_larger_budget_not_smaller_page():
    source=page(1)
    source["projects"][0]["root"]="C:/"+"nested/"*650
    result=invoke(source,512)
    assert result["success"] is False
    assert result["status_code"]==413 and result["error_code"]=="response_budget_too_small"
    assert result["next_action"]=="request_larger_response_budget"
    assert result["required_tokens"]>512
    recovered=invoke(source,result["required_tokens"])
    assert recovered["success"] is True and recovered["next_offset"]==1
    assert recovered["inventory_revision"]==source["inventory_revision"]
    assert all(recovered["projects"][0][field]==source["projects"][0][field]
               for field in ("root","status","phase"))
    assert recovered["project_detail_level"]=="summary"
    assert recovered["summary_omitted"] is True

def test_empty_page_and_repeat_projection_preserve_truth():
    empty=invoke(page(0, total=0),4000)
    assert empty["projects"]==[] and empty["next_offset"] is None
    assert empty["summary_scope"]=="page" and empty["status_counts"]=={"waiting":0}
    source=page(4)
    first=invoke(source,1100)
    again=invoke(first,1100)
    assert again["projects"]==first["projects"] and again["next_offset"]==first["next_offset"]
    assert again["summary_scope"]=="omitted_for_wire_budget" and again["summary_omitted"] is True
