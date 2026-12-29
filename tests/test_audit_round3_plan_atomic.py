"""Regression coverage for paired plan reads during actual journaled writes."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from local_ai_hub.repo_plan.storage import RepoPlanStorage


def test_paired_reader_waits_for_journaled_publication(tmp_path, monkeypatch):
    writer = RepoPlanStorage(tmp_path)
    reader = RepoPlanStorage(tmp_path, intents_dir=".local-ai-hub/other-intents")
    spec_path = "docs/spec.md"
    plan_path = ".local-ai-hub/plans/paired.plan.json"

    def plan(title):
        return {
            "schema_version": 1,
            "id": "plan_paired",
            "title": title,
            "description": "Paired publication",
            "lifecycle": "draft",
            "default_target_ref": "refs/heads/master",
            "spec_refs": [],
            "tasks": {},
        }

    initial = writer.save_spec_and_plan(spec_path, "before", plan_path, plan("Before"))
    spec_published = Event()
    continue_write = Event()
    reader_started = Event()
    original_write = writer._atomic_write_bytes

    def pause_after_spec(path, data):
        original_write(path, data)
        if path == tmp_path / spec_path:
            spec_published.set()
            if not continue_write.wait(5):
                raise TimeoutError("Paired writer was not released")

    def read_pair():
        reader_started.set()
        return reader.read_spec_and_plan(spec_path, plan_path)

    monkeypatch.setattr(writer, "_atomic_write_bytes", pause_after_spec)
    with ThreadPoolExecutor(max_workers=2) as executor:
        write = executor.submit(
            writer.save_spec_and_plan, spec_path, "after", plan_path, plan("After"),
            expected_spec_rev=initial["spec_revision"],
            expected_plan_rev=initial["plan_revision"],
        )
        try:
            assert spec_published.wait(5)
            read = executor.submit(read_pair)
            assert reader_started.wait(5)
            with pytest.raises(TimeoutError):
                read.result(timeout=0.1)
        finally:
            continue_write.set()
        result = write.result(timeout=5)
        snapshot = read.result(timeout=5)

    assert snapshot["spec_content"] == "after"
    assert snapshot["plan"]["title"] == "After"
    assert snapshot["spec_revision"] == result["spec_revision"]
    assert snapshot["plan_revision"] == result["plan_revision"]
