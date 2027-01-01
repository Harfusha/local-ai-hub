import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub.teacher_active_selection import _language_sampling_hint, select_teacher_candidates
from local_ai_hub.training_teacher_service import schedule_teacher_next_batch


def row(key, created, **sample):
    return {"queue_id": key * 32, "record_id": key, "task": "decision",
            "created_at": created, "sample": sample}


@pytest.mark.parametrize(("source", "expected"), [
    ({"query": "Jak se při změně rozhoduje, který zdroj je dostupný?"}, "cs"),
    ({"query": "How is the source selected and what is available?"}, "en"),
    ({"source": "How is the source selected and what is available?"}, "other"),
    ({"text": "```how is the source selected and what is available?```"}, "other"),
    ({"query": "the is and jak se při změně"}, "other"),
    ({"query": "x"}, "other"),
])
def test_language_sampling_hints_are_conservative(source, expected):
    assert _language_sampling_hint(source) == expected


def test_language_sampling_hint_is_not_a_label():
    rows = [row("a", 1), row("b", 2, input={"query": "Jak se při změně vybírá zdroj?"})]
    selected = select_teacher_candidates(rows, limit=2, now=10)
    assert selected[1]["signals"] == ["language_sampling_hint_cs"]
    assert set(selected[1]) == {"queue_id", "selection", "signals"}
    assert "Jak se" not in repr(selected)


def test_selection_limits_correlated_groups_without_exposing_identity():
    rows = [row("a", 1), row("b", 2, result={"status": "error"}), row("c", 3)]
    rows[0]["group_id"] = rows[1]["group_id"] = "private-project"
    rows[2]["group_id"] = "other-project"
    selected = select_teacher_candidates(rows, limit=3, now=10)
    assert [item["queue_id"] for item in selected] == ["a" * 32, "c" * 32]
    assert "private-project" not in repr(selected)
    assert select_teacher_candidates(list(reversed(rows)), limit=3, now=10) == selected
    rows[2]["group_id"] = []
    with pytest.raises(ValueError, match="group identity"):
        select_teacher_candidates(rows, limit=3, now=10)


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


def test_local_feedback_prioritizes_review_without_becoming_a_label():
    feedback = {"source_record_id": "d" * 32, "task": "decision", "reviewer": "fixture",
                "reason": "Synthetic correction", "correction": {"selected": "quality"}}
    rows = [row("a", 1, result={"suggestion": "fast"}),
            row("b", 2, result={"suggestion": "fast"}, feedback=feedback)]
    selected = select_teacher_candidates(rows, limit=1, now=10)
    assert selected[0]["queue_id"] == "b" * 32
    assert set(selected[0]["signals"]) == {"correction", "expected_mismatch"}
    assert "quality" not in repr(selected)
    rows[1]["sample"]["feedback"] = {**feedback, "task": "embedding"}
    assert select_teacher_candidates(rows, limit=1, now=10)[0]["signals"] == []


def test_selection_rejects_duplicate_and_future_rows():
    with pytest.raises(ValueError):
        select_teacher_candidates([row("a", 1), row("a", 2)], limit=1, now=10)
    with pytest.raises(ValueError):
        select_teacher_candidates([row("a", 11)], limit=1, now=10)


@pytest.mark.parametrize("language", [None, [], {}, 7, "", " " * 33])
def test_selection_rejects_malformed_language_metadata(language):
    with pytest.raises(ValueError, match="language"):
        select_teacher_candidates([row("a", 1, language=language)], limit=1, now=10)


def test_selection_normalizes_supported_language_metadata():
    chosen = select_teacher_candidates(
        [row("a", 1, language=" CS "), row("b", 2, language="EN-us")],
        limit=2,
        now=10,
    )
    assert [item["queue_id"] for item in chosen] == ["a" * 32, "b" * 32]


@pytest.mark.parametrize("task", [[], {}, 1, None])
def test_selection_rejects_unhashable_or_invalid_task_metadata(task):
    item = row("a", 1)
    item["task"] = task
    with pytest.raises(ValueError, match="task"):
        select_teacher_candidates([item], limit=1, now=10)


def test_mixed_batch_balances_roles_when_signals_are_equal():
    rows = [row(key, index + 1) for index, key in enumerate("abcd")]
    rows[-1]["task"] = "embedding"
    chosen = select_teacher_candidates(rows, limit=2, now=10)
    assert [item["queue_id"] for item in chosen] == ["a" * 32, "d" * 32]


def test_same_group_can_supply_distinct_roles_without_cross_role_starvation():
    first = row("a", 1)
    second = row("b", 2)
    first["group_id"] = second["group_id"] = "same-project"
    second["task"] = "embedding"

    selected = select_teacher_candidates([first, second], limit=2, now=10)

    assert [item["queue_id"] for item in selected] == ["a" * 32, "b" * 32]


def test_duplicate_record_in_same_role_gets_one_batch_slot():
    first = row("a", 1)
    duplicate = row("b", 2)
    independent = row("c", 3)
    duplicate["record_id"] = first["record_id"]

    selected = select_teacher_candidates([first, duplicate, independent], limit=3, now=10)

    assert [item["queue_id"] for item in selected] == ["a" * 32, "c" * 32]


def test_service_passes_stored_group_identity_to_selection(monkeypatch):
    from local_ai_hub import training_teacher_service

    rows = [row(key, time.time() - 10 + index) for index, key in enumerate("abc")]
    groups = {"a": "shared", "b": "shared", "c": "independent"}
    store = SimpleNamespace(
        list_teacher_queue=lambda *, status, limit, offset: rows[offset:offset + limit],
        get_record=lambda key, **_: {"sample": {}, "group_id": groups[key]},
    )
    app = SimpleNamespace(model_pipeline=store, config={"training_capture": {"teacher": {"enabled": True}}})
    scheduled = []
    def schedule(_app, ids):
        scheduled.extend(ids)
        return {"success": True, "scheduled_count": len(ids)}

    monkeypatch.setattr(training_teacher_service, "schedule_teacher_queue_batch", schedule)
    result = schedule_teacher_next_batch(app, limit=3)
    assert result["scheduled_count"] == 2
    assert scheduled == ["a" * 32, "c" * 32]


def test_role_selection_reaches_later_pages_without_loading_other_samples(monkeypatch):
    from local_ai_hub import training_teacher_service

    now = time.time() - 10
    rows = [{"queue_id": f"{i:032x}", "record_id": str(i), "created_at": now,
             "task": "embedding" if i == 150 else "decision"} for i in range(160)]
    loaded = []
    def get_record(key, **_):
        loaded.append(key)
        return {"sample": {}}
    store = SimpleNamespace(list_teacher_queue=lambda *, status, limit, offset: rows[offset:offset + limit],
                            get_record=get_record)
    app = SimpleNamespace(model_pipeline=store, config={"training_capture": {"teacher": {"enabled": True}}})
    monkeypatch.setattr(training_teacher_service, "schedule_teacher_queue_batch",
                        lambda _app, ids: {"success": True, "scheduled_count": len(ids)})
    result = schedule_teacher_next_batch(app, task="embedding")
    assert result["scheduled_count"] == 1
    assert result["selection"][0]["queue_id"] == f"{150:032x}"
    assert result["next_offset"] == 160 and loaded == ["150"]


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
        get_teacher_job=lambda *_args, **_kwargs: {"status": "queued", "task": "decision"},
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


def test_enqueue_once_rejects_recycled_store_identity():
    from local_ai_hub import training_teacher_service

    store = SimpleNamespace()
    stale_store = SimpleNamespace()
    queue_id = "f" * 32
    stale_job = SimpleNamespace(done=threading.Event())
    fresh_job = SimpleNamespace(done=threading.Event())
    stale_scheduler = SimpleNamespace()
    scheduler = SimpleNamespace(enqueue=lambda *_args, **_kwargs: fresh_job)
    key = (id(store), queue_id)
    previous = training_teacher_service._scheduled.get(key)
    training_teacher_service._scheduled[key] = (
        training_teacher_service._store_reference(stale_store), stale_scheduler, stale_job
    )
    try:
        result = training_teacher_service._enqueue_once(
            scheduler, store, queue_id, "fixture", lambda: None
        )
        assert result is fresh_job
        assert training_teacher_service._scheduled[key][0]() is store
    finally:
        if previous is None:
            training_teacher_service._scheduled.pop(key, None)
        else:
            training_teacher_service._scheduled[key] = previous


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
