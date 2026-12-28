"""Cancellation without retrieval metadata has no invented trace pointer."""
from types import SimpleNamespace

from local_ai_hub.retrieval_observability import emit_detail
from local_ai_hub.retrieval_trace import current_retrieval_trace, retrieval_operation


def _cancelled():
    return {"success":False,"cancelled":True,"reason":"cancelled","context":"","evidence":[]}


def test_empty_cancellation_does_not_create_public_trace_pointer():
    @retrieval_operation
    def operation():
        assert current_retrieval_trace()
        return _cancelled()
    assert operation()==_cancelled()
    assert current_retrieval_trace()==""


def test_cancellation_after_actual_metadata_emission_retains_correlation():
    emitted=[]
    telemetry=SimpleNamespace(record_snapshot=lambda name,fields: emitted.append((name,fields)))
    @retrieval_operation
    def operation():
        emit_detail(telemetry,"rag","used",duration_ms=1,evidence_count=1)
        return _cancelled()
    result=operation()
    assert {k:v for k,v in result.items() if k!="retrieval_trace_id"}==_cancelled()
    assert emitted[0][0]=="retrieval_detail"
    assert emitted[0][1]["trace_id"]==result["retrieval_trace_id"]
    assert emitted[0][1]["sequence"]==1
    assert len(emitted)==1
    assert current_retrieval_trace()==""


def test_nested_cancellation_keeps_prior_shared_correlation_and_next_scope_resets():
    emitted=[]
    telemetry=SimpleNamespace(record_snapshot=lambda name,fields: emitted.append(fields))
    @retrieval_operation
    def nested():
        return _cancelled()
    @retrieval_operation
    def outer():
        emit_detail(telemetry,"rag","used")
        result=nested()
        assert result["retrieval_trace_id"]==current_retrieval_trace()
        return result
    outer_result=outer()
    assert outer_result["retrieval_trace_id"]==emitted[0]["trace_id"]
    assert nested()==_cancelled()
    assert len(emitted)==1 and current_retrieval_trace()==""


def test_cancelled_disabled_telemetry_and_ordinary_result_contract():
    emitted=[]
    telemetry=SimpleNamespace(mode="off",record_snapshot=lambda *args: emitted.append(args))
    @retrieval_operation
    def cancelled():
        emit_detail(telemetry,"rag","used")
        return _cancelled()
    assert cancelled()==_cancelled()
    assert emitted==[]
    @retrieval_operation
    def ordinary(success):
        return {"success":success}
    good,bad=ordinary(True),ordinary(False)
    assert good["success"] is True and bad["success"] is False
    assert good["retrieval_trace_id"]!=bad["retrieval_trace_id"]
    assert len(good["retrieval_trace_id"])==len(bad["retrieval_trace_id"])==32
