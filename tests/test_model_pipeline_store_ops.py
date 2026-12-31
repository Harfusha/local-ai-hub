from __future__ import annotations

import pytest

from local_ai_hub.model_pipeline import ModelPipelineStore


def _sample(index: int, *tasks: str) -> dict:
    return {
        "task_types": list(tasks or ("decision",)),
        "role": "context_budget",
        "input": {"typed": {"size": index}},
        "allowed_options": ["safe", "expanded"],
        "contract_version": "decision.v1",
        "model_version": "baseline.v1",
        "group_id": f"repository-{index}",
        "provenance": {"source": "authorized-local-fixture", "source_id": f"fixture-{index}"},
        "quality": {"status": "unreviewed"},
    }


def test_summary_counts_stages_and_shared_task_types_without_sample_payload(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    first = store.record(_sample(1, "decision", "retrieval"), capture_authorized=True)
    second = store.record(_sample(2, "decision"), capture_authorized=True)
    store.transition(first["record_id"], "normalized", {"normalizer": "fixture-v1"})

    assert store.summary() == {
        "example_count": 2,
        "by_stage": {"raw": 1, "normalized": 1, "candidate": 0, "approved": 0, "rejected": 0},
        "by_task_type": {"decision": 2, "retrieval": 1},
        "teacher_queue_count": 0,
        "teacher_queue_by_status": {"queued": 0, "running": 0, "paused": 0,
                                    "verified": 0, "abstained": 0, "cancelled": 0},
        "training_job_count": 0,
        "training_jobs_by_status": {"cancelled": 0, "complete": 0, "failed": 0,
                                    "paused": 0, "queued": 0, "running": 0},
    }
    assert "sample" not in store.summary()
    assert second["record_id"] != first["record_id"]


def test_get_record_requires_authorization_and_returns_exact_event_history(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    inserted = store.record(_sample(3), capture_authorized=True)
    store.transition(inserted["record_id"], "normalized", {"normalizer": "fixture-v1"})
    with pytest.raises(PermissionError, match="authorized local retrieval"):
        store.get_record(inserted["record_id"], retrieval_authorized=False)
    with pytest.raises(ValueError, match="exact pipeline record identifier"):
        store.get_record("../" + inserted["record_id"], retrieval_authorized=True)

    record = store.get_record(inserted["record_id"], retrieval_authorized=True)
    assert record is not None
    assert record["sample"] == _sample(3)
    assert [event["stage"] for event in record["events"]] == ["raw", "normalized"]
    assert record["events"][1]["normalizer"] == "fixture-v1"


def test_delete_removes_exact_record_and_events_and_is_idempotent(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    first = store.record({**_sample(4), "role": "decision"}, capture_authorized=True)
    queued = store.enqueue_teacher(first["record_id"], "decision", capture_authorized=True)
    second = store.record(_sample(5), capture_authorized=True)
    with pytest.raises(PermissionError, match="authorized local deletion"):
        store.delete_record(first["record_id"], deletion_authorized=False)
    with pytest.raises(ValueError, match="exact pipeline record identifier"):
        store.delete_record("fixture-4", deletion_authorized=True)

    assert store.delete_record(first["record_id"], deletion_authorized=True) is True
    assert store.delete_record(first["record_id"], deletion_authorized=True) is False
    assert store.get_record(first["record_id"], retrieval_authorized=True) is None
    assert store.get_teacher_job(queued["queue_id"], retrieval_authorized=True) is None
    assert store.get_record(second["record_id"], retrieval_authorized=True) is not None
    assert store.summary()["example_count"] == 1
    assert store.summary()["teacher_queue_count"] == 0


def test_list_records_is_authorized_metadata_only_and_filters_before_paging(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    first = store.record(_sample(6, "retrieval"), capture_authorized=True)
    store.record(_sample(7, "decision"), capture_authorized=True)
    third = store.record(_sample(8, "decision", "retrieval"), capture_authorized=True)
    with pytest.raises(PermissionError, match="authorized local retrieval"):
        store.list_records(retrieval_authorized=False)

    all_rows = store.list_records(retrieval_authorized=True, task_type="retrieval", limit=10)
    rows = store.list_records(retrieval_authorized=True, task_type="retrieval", limit=1, offset=1)
    assert {row["record_id"] for row in all_rows} == {first["record_id"], third["record_id"]}
    assert len(rows) == 1 and rows[0]["record_id"] == all_rows[1]["record_id"]
    assert set(rows[0]) == {"record_id", "group_id", "task_types", "stage", "created_at", "updated_at"}


@pytest.mark.parametrize("limit", [0, 501, True])
def test_list_records_rejects_unbounded_or_ambiguous_paging(tmp_path, limit):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    with pytest.raises(ValueError, match="limit"):
        store.list_records(retrieval_authorized=True, limit=limit)


def test_capture_reset_requires_exact_preview_and_removes_linked_rows(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    inserted = store.record(_sample(9), capture_authorized=True)
    store.transition(inserted["record_id"], "normalized", {"normalizer": "fixture-v1"})
    queued = store.enqueue_teacher(inserted["record_id"], "decision", capture_authorized=True)
    plan = store.capture_reset_plan()

    assert plan["counts"] == {
        "examples": 1, "example_events": 2, "teacher_queue": 1, "teacher_queue_events": 1, "jobs": 0,
    }
    assert plan["active_teacher_jobs"] == 0
    with pytest.raises(PermissionError, match="authorized local deletion"):
        store.reset_captured_data(plan["plan_fingerprint"], deletion_authorized=False)
    with pytest.raises(ValueError, match="plan changed"):
        store.reset_captured_data("0" * 64, deletion_authorized=True)
    assert store.get_record(inserted["record_id"], retrieval_authorized=True) is not None

    reset = store.reset_captured_data(plan["plan_fingerprint"], deletion_authorized=True)
    assert reset["deleted"] == {
        table: count for table, count in plan["counts"].items() if table != "jobs"
    }
    assert reset["managed_dataset_exports_deleted"] == 0
    assert reset["custom_exports_out_of_scope"] is True
    assert store.get_record(inserted["record_id"], retrieval_authorized=True) is None
    assert store.get_teacher_job(queued["queue_id"], retrieval_authorized=True) is None


def test_capture_reset_rejects_changed_plan_and_active_teacher_lease(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    first_plan = store.capture_reset_plan()
    store.record(_sample(10), capture_authorized=True)
    with pytest.raises(ValueError, match="plan changed"):
        store.reset_captured_data(first_plan["plan_fingerprint"], deletion_authorized=True)

    record_id = store.list_records(retrieval_authorized=True)[0]["record_id"]
    queued = store.enqueue_teacher(record_id, "decision", capture_authorized=True)
    claim = store.claim_teacher_job(queued["queue_id"], "fixture-worker", lease_seconds=300)
    assert claim["status"] == "running"
    active_plan = store.capture_reset_plan()
    assert active_plan["active_teacher_jobs"] == 1
    with pytest.raises(ValueError, match="running teacher jobs"):
        store.reset_captured_data(active_plan["plan_fingerprint"], deletion_authorized=True)
    assert store.get_record(record_id, retrieval_authorized=True) is not None


def test_capture_reset_rejects_open_training_jobs(tmp_path):
    store = ModelPipelineStore(tmp_path / "pipeline.sqlite")
    store.save_job("training-1", {"recipe": "synthetic"}, "a" * 64, "queued")

    plan = store.capture_reset_plan()
    assert plan["open_training_jobs"] == 1
    with pytest.raises(ValueError, match="training jobs must stop"):
        store.reset_captured_data(plan["plan_fingerprint"], deletion_authorized=True)


def test_capture_reset_plan_binds_managed_export_bytes(tmp_path):
    store = ModelPipelineStore(tmp_path / "model_training" / "pipeline.sqlite")
    inserted = store.record(_sample(11), capture_authorized=True)
    dataset_dir = tmp_path / "model_training" / "datasets"
    dataset_dir.mkdir()
    export = dataset_dir / ("context_budget-" + "b" * 64 + ".json")
    export.write_text('{"label":"before"}', encoding="utf-8")
    plan = store.capture_reset_plan()

    export.write_text('{"label":"changed"}', encoding="utf-8")
    with pytest.raises(ValueError, match="plan changed"):
        store.reset_captured_data(plan["plan_fingerprint"], deletion_authorized=True)
    assert export.is_file()
    assert store.get_record(inserted["record_id"], retrieval_authorized=True) is not None


def test_capture_reset_rejects_managed_dataset_parent_swap_before_unlink(tmp_path, monkeypatch):
    import os

    def create_directory_link(link, target):
        if os.name != "nt":
            link.symlink_to(target, target_is_directory=True)
            return

        import ctypes
        import struct
        from ctypes import wintypes

        link.mkdir()
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel32.CreateFileW.restype = wintypes.HANDLE
        kernel32.DeviceIoControl.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
            wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID,
        ]
        kernel32.DeviceIoControl.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel32.CreateFileW(
            str(link), 0x40000000, 0, None, 3, 0x02000000 | 0x00200000, None,
        )
        handle_value = handle if isinstance(handle, int) else handle.value
        if handle_value == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_last_error(), "cannot open junction target")
        try:
            substitute = "\\??\\" + str(target.resolve())
            printed = str(target.resolve())
            substitute_bytes = substitute.encode("utf-16le")
            printed_bytes = printed.encode("utf-16le")
            path_buffer = substitute_bytes + b"\x00\x00" + printed_bytes + b"\x00\x00"
            reparse = struct.pack(
                "<IHHHHHH", 0xA0000003, 8 + len(path_buffer), 0,
                0, len(substitute_bytes), len(substitute_bytes) + 2, len(printed_bytes),
            ) + path_buffer
            data = ctypes.create_string_buffer(reparse)
            returned = wintypes.DWORD()
            if not kernel32.DeviceIoControl(
                handle, 0x000900A4, data, len(reparse), None, 0,
                ctypes.byref(returned), None,
            ):
                raise OSError(ctypes.get_last_error(), "cannot create test junction")
        finally:
            kernel32.CloseHandle(handle)

    store = ModelPipelineStore(tmp_path / "model_training" / "pipeline.sqlite")
    inserted = store.record(_sample(12), capture_authorized=True)
    dataset_dir = tmp_path / "model_training" / "datasets"
    dataset_dir.mkdir()
    export_name = "context_budget-" + "c" * 64 + ".json"
    (dataset_dir / export_name).write_text('{"label":"managed"}', encoding="utf-8")
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_export = outside / export_name
    outside_export.write_text('{"label":"managed"}', encoding="utf-8")
    plan = store.capture_reset_plan()

    original_scan = store._managed_dataset_exports
    displaced = dataset_dir.with_name("datasets-before-swap")

    def scan_then_swap_parent():
        identity, files = original_scan()
        dataset_dir.rename(displaced)
        try:
            create_directory_link(dataset_dir, outside)
        except OSError as exc:
            if dataset_dir.exists():
                dataset_dir.rmdir()
            displaced.rename(dataset_dir)
            pytest.skip(f"directory links are unavailable: {exc}")
        return identity, files

    monkeypatch.setattr(store, "_managed_dataset_exports", scan_then_swap_parent)
    try:
        with pytest.raises(ValueError, match="directory"):
            store.reset_captured_data(plan["plan_fingerprint"], deletion_authorized=True)
        assert outside_export.read_text(encoding="utf-8") == '{"label":"managed"}'
        assert (displaced / export_name).is_file()
        assert store.get_record(inserted["record_id"], retrieval_authorized=True) is not None
    finally:
        is_junction = getattr(dataset_dir, "is_junction", None)
        if dataset_dir.is_symlink() or (callable(is_junction) and is_junction()):
            dataset_dir.rmdir() if os.name == "nt" else dataset_dir.unlink()
        if displaced.exists():
            displaced.rename(dataset_dir)
