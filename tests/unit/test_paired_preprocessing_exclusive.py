"""Portable exclusive qualification boundaries. No native device or local fixture."""
from __future__ import annotations

import copy
import json
from types import SimpleNamespace

import pytest

from local_ai_hub import paired_preprocessing_exclusive as pair
from local_ai_hub.background_gpu import IdleGPUWorker
from local_ai_hub.scheduler import AffinityScheduler


def _result():
    allocation = {"scope": "owned_native_logged_buffer_events_not_peak_or_total",
                  "resource_upper_bound_verified": False, "full_offload": {"target": [33, 33], "draft": [7, 7]},
                  "unclassified_buffer_event_count": 0, "events": [{"phase": "draft"}]}
    ctx = {"n_seq_max": 1, "n_ctx": 65536, "n_ctx_seq": 65536, "n_batch": 512, "n_ubatch": 512}
    rows = [{"label": label, "exact": True, "schema_valid": True, "completed": True, "finish": "stop",
             "draft_attempted": 5, "draft_accepted": 3, "usage": {"completion_tokens": 4},
             "timings": {"predicted_ms": 10}} for label in ("A_cold", "A_warm", "B_suffix", "B_cold")]
    return {"schema": "qwen4b-dflash2-long-owned-resource-v1", "status": "native_pair_screen_complete",
            "failure": None, "native_dispatch_attempts": 4, "row_attempts": 4, "lock_released": True,
            "production_qualified": False,
            "qualification": {"complete": True, "native_pair_screen_pass": True, "native_draft_proven": True,
                              "runtime_candidate": False, "production_qualified": False,
                              "resource_upper_bound_verified": False},
            "artifact_pins": {"model_sha256": pair.TARGET_SHA, "draft_sha256": pair.DRAFT_SHA,
                             "runtime_revision": pair.REVISION, "runtime_files": 27},
            "arms": [{"arm": "b512_draftq4", "port": pair.PORT, "error": None, "launch": True,
                      "launch_attempted": True, "stop_confirmed": True, "monitor_stopped": True,
                      "listener_closed": True, "model_readback": True,
                      "effective_contexts": {"source": "owned_trace", "sha256": "a"*64, "target": ctx,
                                             "draft": ctx, "allocation": allocation},
                      "final_allocation": copy.deepcopy(allocation), "rows": rows,
                      "resource_samples": [{"ram": 4000, "commit": 4000, "vram": 4000, "gpu_total": 16303,
                                            "owned_peak_working_set_bytes": 100,
                                            "owned_current_private_bytes": 200}]}]}


def test_paired_screen_is_not_shared_fit_or_promotion():
    observed = pair._projection(json.dumps(_result()).encode())
    assert observed["decode_tokens_per_sec"] == 400
    assert observed["draft_accepted"] == 12
    assert observed["native_observed_peak_working_set_bytes"] == 100
    assert not observed["runnable"] and not observed["production_qualified"]
    assert not observed["resource_upper_bound_verified"]


@pytest.mark.parametrize("kind", ["fallback", "truncated", "upper_bound", "context", "cleanup", "foreign_resource"])
def test_paired_screen_rejects_partial_or_wrong_evidence(kind):
    value = _result(); arm = value["arms"][0]
    if kind == "fallback":
        arm["final_allocation"]["full_offload"]["draft"] = [6, 7]
    elif kind == "truncated":
        arm["rows"][0]["finish"] = "length"
    elif kind == "upper_bound":
        value["qualification"]["resource_upper_bound_verified"] = True
    elif kind == "context":
        arm["effective_contexts"]["draft"] = {**arm["effective_contexts"]["draft"], "n_ctx": 4096}
    elif kind == "cleanup":
        value["lock_released"] = False
    else:
        arm["resource_samples"][0]["ram"] = 100
    with pytest.raises(pair.ExclusivePairHold):
        pair._projection(json.dumps(value).encode())


def test_ordinary_runtime_cannot_clear_uncertain_direct_job():
    assert IdleGPUWorker._stop_and_release_gpu(SimpleNamespace(_exclusive_pair_cleanup_hold=True)) is False


def test_new_exclusive_generation_cannot_borrow_or_release_foreign():
    import threading
    worker = SimpleNamespace(_cond=threading.Condition(), _background_gpu_lease=True,
        _external_gpu_reserved=lambda: False, _capacity_sharing_active=lambda: False,
        _internal_gpu_uncertain=False, _owned_internal_gpu_digest=lambda: "a"*64)
    assert AffinityScheduler.acquire_background_gpu(worker, 0) is True
    assert AffinityScheduler.acquire_background_gpu(worker, 0, require_new=True) is False
    assert AffinityScheduler.release_background_gpu(worker, expected_internal_digest="b"*64) is False
    assert worker._background_gpu_lease is True
