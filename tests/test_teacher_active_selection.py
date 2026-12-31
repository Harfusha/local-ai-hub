import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.teacher_active_selection import select_teacher_candidates
from local_ai_hub.training_teacher_service import schedule_teacher_next_batch


def row(key, created, **sample):
    return {"queue_id": key * 32, "record_id": key, "task": "decision",
            "created_at": created, "sample": sample}


def test_selection_reserves_oldest_and_prioritizes_observed_errors():
    rows = [row("a", 1, language="en"),
            row("b", 2, language="en", result={"suggestion": "common"}),
            row("c", 3, language="cs", result={"status": "error", "suggestion": "rare"},
                quality={"confidence": .2}, input={"private": "do not return"})]
    chosen = select_teacher_candidates(rows, limit=2, now=10)
    assert [r["queue_id"] for r in chosen] == ["a" * 32, "c" * 32]
    assert chosen[0]["selection"] == "oldest"
    assert set(chosen[1]["signals"]) == {"error", "low_confidence"}
    assert "private" not in repr(chosen)
    assert select_teacher_candidates(list(reversed(rows)), limit=2, now=10) == chosen


@pytest.mark.parametrize("limit,now", [(0, 10), (17, 10), (True, 10), (1, float("nan"))])
def test_selection_rejects_invalid_bounds(limit, now):
    with pytest.raises(ValueError):
        select_teacher_candidates([], limit=limit, now=now)


def test_selection_uses_runtime_reason_codes():
    rows = [row("a", 1, result={"status": "success", "reason_codes": ["EVIDENCE_SUFFICIENT"]}),
            row("b", 2, result={"status": "success", "reason_codes": ["LOW_SIGNAL"]}),
            row("c", 3, result={"status": "abstain", "reason_codes": ["INVALID_OUTPUT"]})]
    chosen = select_teacher_candidates(rows, limit=1, now=10)
    assert chosen[0]["queue_id"] == "c" * 32
    assert "error" in chosen[0]["signals"]


def test_selection_uses_long_context_and_explicit_mismatch_as_signals():
    rows = [row("a", 1, input={"source": "```" + "x" * 4096},
                result={"suggestion": "one"}, feedback={"expected_option": "two"}),
            row("b", 2, input={"text": "short"})]
    selected = select_teacher_candidates(rows, limit=1, now=10)
    assert selected[0]["queue_id"] == "a" * 32
    assert set(selected[0]["signals"]) == {"expected_mismatch", "long_context"}


def test_selection_rejects_duplicate_and_future_rows():
    with pytest.raises(ValueError):
        select_teacher_candidates([row("a", 1), row("a", 2)], limit=1, now=10)
    with pytest.raises(ValueError):
        select_teacher_candidates([row("a", 11)], limit=1, now=10)


def test_next_batch_skips_live_jobs_and_respects_disabled_teacher():
    rows = [row(key, time.time() - 10) for key in "abcd"]
    jobs = []

    def enqueue(_model, **kwargs):
        job = SimpleNamespace(id=len(jobs), done=threading.Event())
        jobs.append(job)
        assert kwargs["background"] is True
        return job

    store = SimpleNamespace(
        list_teacher_queue=lambda **_: rows,
        get_record=lambda key, **_: {"sample": next(r["sample"] for r in rows if r["record_id"] == key)},
        get_teacher_job=lambda *_args, **_kwargs: {"status": "queued"},
    )
    app = SimpleNamespace(model_pipeline=store, scheduler=SimpleNamespace(enqueue=enqueue),
        runtime=SimpleNamespace(chat=lambda *_: None),
        config={"training_capture": {"teacher": {"enabled": True, "model": "fixture", "revision": "r1"}}})
    try:
        first = schedule_teacher_next_batch(app, limit=2)
        second = schedule_teacher_next_batch(app, limit=2)
        assert first["scheduled_count"] == second["scheduled_count"] == 2
        assert {r["queue_id"] for r in first["selection"]}.isdisjoint(
            r["queue_id"] for r in second["selection"])
        assert schedule_teacher_next_batch(app)["status"] == "empty"
        app.config = {}
        with pytest.raises(PermissionError):
            schedule_teacher_next_batch(app)
    finally:
        for job in jobs:
            job.done.set()


def test_http_selection_validates_exclusive_action(monkeypatch):
    from local_ai_hub import http_api_post, training_teacher_service

    calls = []
    app = object()
    monkeypatch.setattr(http_api_post, "services_module", SimpleNamespace(APP=app))
    monkeypatch.setattr(training_teacher_service, "schedule_teacher_next_batch",
                        lambda actual, **kwargs: calls.append((actual, kwargs)) or
                        {"success": True, "scheduled_count": 0})
    handler = http_api_post.HttpPostHelpersMixin()
    responses = []
    handler._send = lambda code, body: responses.append((code, body))
    handler._handle_post_model_training_teacher_run({"action": "schedule_next", "limit": 3, "task": "decision"})
    assert responses[-1][0] == 202
    assert calls == [(app, {"limit": 3, "offset": 0, "task": "decision"})]
    for payload in ({"action": "schedule_next", "queue_id": "a"},
                    {"action": "unknown"}, {"action": "schedule_next", "extra": 1}):
        handler._handle_post_model_training_teacher_run(payload)
        assert responses[-1][0] == 400
    assert len(calls) == 1
