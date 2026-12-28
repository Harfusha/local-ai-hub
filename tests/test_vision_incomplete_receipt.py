"""Actual specialist vision service and synthetic provider receipts."""
import json
import pytest

from local_ai_hub.operation_contracts import validate_operation_output
from test_vision_service import _services


@pytest.mark.parametrize("flag",["output_truncated","partial","timed_out","preempted","cancelled"])
def test_complete_looking_vision_json_never_overrides_incomplete_physical_receipt(tmp_path,flag):
    services,runtime,image=_services(tmp_path)
    raw=json.dumps({"summary":"synthetic valid structured result","findings":[],"unknowns":[],"recommended_checks":[]})
    receipt={"success":True,"response":raw,"done":True,flag:True}
    runtime.request.return_value=receipt
    actual=services.vision({"image":str(image)})
    print({"flag":flag,"success":actual.get("success"),"complete":actual.get("complete"),"retryable":actual.get("retryable")})
    assert actual["success"] is False and actual["complete"] is False
    assert actual["retryable"] is False and actual[flag] is True
    assert "review" not in actual and "response" not in actual and "raw_output_artifact_id" not in actual
    assert not any(call.kwargs.get("kind")=="vision-output" for call in services.artifacts.put.call_args_list)
    assert validate_operation_output("local_ai_task","vision",actual) is None
    assert [call.args[0] for call in runtime.request.call_args_list]==["/api/show","/api/generate"]


def test_predispatch_scheduler_wait_receipt_preserves_authorized_retry(tmp_path):
    services,runtime,image=_services(tmp_path)
    runtime.request.return_value={"success":False,"error":"synthetic scheduler waiting",
        "error_code":"scheduler_timeout","operation_not_started":True,"request_not_sent":True,
        "scheduler_state":"wait_timeout","timed_out":True,"terminal":False,"retryable":True}
    actual=services.vision({"image":str(image)})
    assert actual["success"] is False and actual["retryable"] is True
    assert actual["terminal"] is False and actual["operation_not_started"] and actual["request_not_sent"]
    assert actual["timed_out"] and actual["scheduler_state"]=="wait_timeout"
    assert [call.args[0] for call in runtime.request.call_args_list]==["/api/show","/api/generate"]


def test_false_incomplete_flags_preserve_ordinary_success(tmp_path):
    services,runtime,image=_services(tmp_path)
    raw=json.dumps({"summary":"synthetic valid result","findings":[],"unknowns":[],"recommended_checks":[]})
    runtime.request.return_value={"response":raw,"done":True,"output_truncated":False,"partial":False,"timed_out":False}
    result=services.vision({"image":str(image)})
    assert result["success"] is True and result["review"]["summary"]=="synthetic valid result"


def test_unknown_physical_receipt_cannot_expose_provider_payload_or_claim_not_started(tmp_path):
    services,runtime,image=_services(tmp_path)
    runtime.request.return_value={"error":"synthetic private raw provider payload","error_code":"native_outcome_unknown",
        "outcome_unknown":True,"cleanup_unconfirmed":True,"in_progress":True,"terminal":False,
        "retryable":True,"operation_not_started":True,"request_not_sent":True}
    actual=services.vision({"image":str(image)})
    assert actual["success"] is False and actual["complete"] is False
    assert actual["outcome_unknown"] and actual["cleanup_unconfirmed"] and actual["in_progress"]
    assert not actual["retryable"] and not actual["terminal"]
    assert "private raw provider payload" not in str(actual)
    assert not actual.get("operation_not_started") and not actual.get("request_not_sent")
    assert actual["error_code"]=="native_outcome_unknown"
    assert validate_operation_output("local_ai_task","vision",actual) is None


def test_malformed_incomplete_receipt_never_makes_success_or_raw_label(tmp_path):
    services,runtime,image=_services(tmp_path)
    raw=json.dumps({"summary":"synthetic valid result","findings":[],"unknowns":[],"recommended_checks":[]})
    runtime.request.return_value={"response":raw,"done":True,"partial":None,"error_code":"private://synthetic"}
    actual=services.vision({"image":str(image)})
    assert actual["success"] is False and actual["complete"] is False and not actual["retryable"]
    assert "partial" not in actual and "error_code" not in actual
    assert "private://synthetic" not in str(actual)
    assert validate_operation_output("local_ai_task","vision",actual) is None


@pytest.mark.parametrize("incomplete",[False,True])
def test_vision_budget_does_not_refund_partial_physical_receipt(tmp_path,incomplete):
    from local_ai_hub.request_budget import ExecutionBudget,execution_budget_scope
    services,runtime,image=_services(tmp_path)
    raw=json.dumps({"summary":"synthetic valid result","findings":[],"unknowns":[],"recommended_checks":[]})
    receipt={"response":raw,"done":True,"prompt_eval_count":1,"eval_count":1}
    if incomplete:receipt["output_truncated"]=True
    runtime.request.return_value=receipt
    budget=ExecutionBudget.from_request(services.config,{},action="vision")
    with execution_budget_scope(budget):
        result=services.vision({"image":str(image)})
    calls=[call for call in runtime.request.call_args_list if call.args[0]=="/api/generate"]
    assert len(calls)==1
    reserved=calls[0].args[1]["options"]["num_predict"]
    usage=budget.snapshot()["usage"]
    assert result["success"] is not incomplete
    assert usage["physical_calls"]==1
    assert usage["physical_output_tokens"]==(reserved if incomplete else 1)
