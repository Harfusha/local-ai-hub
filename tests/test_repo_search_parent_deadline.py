import time
from contextlib import nullcontext
from types import SimpleNamespace

from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.service_repo_search import _repo_rag_search


def service_with_available_scheduler(rag):
    scheduler = SimpleNamespace(auxiliary_foreground=lambda _deadline: nullcontext(True))
    return SimpleNamespace(rag=rag, config={}, scheduler=scheduler)


class StoppedRag:
    def __init__(self):
        self.deadline = None
        self.calls = 0

    def workspace_id(self, root):
        self.calls += 1
        return root

    def require_workspace_root(self, **kwargs):
        pass

    def has_workspace_chunks(self, **kwargs):
        return True

    def search(self, query, **kwargs):
        self.deadline = kwargs["deadline"]
        return {"success": False, "timed_out": True, "terminal": True, "retryable": False}


def test_rag_respects_parent_deadline(tmp_path):
    rag = StoppedRag()
    service = service_with_available_scheduler(rag)
    before = time.perf_counter()
    with deadline_scope(MonotonicDeadline(0.5)):
        _, meta = _repo_rag_search(service, str(tmp_path), "query", 2)
    assert meta["timed_out"]
    assert before < rag.deadline <= before + 0.6


def test_expired_parent_does_not_dispatch(tmp_path):
    rag = StoppedRag()
    service = service_with_available_scheduler(rag)
    with deadline_scope(MonotonicDeadline(0)):
        results, meta = _repo_rag_search(service, str(tmp_path), "query", 2)
    assert results == []
    assert meta["operation_not_started"] and meta["request_not_sent"]
    assert rag.calls == 0
