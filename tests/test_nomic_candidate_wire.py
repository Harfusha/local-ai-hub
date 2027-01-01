"""Synthetic retained-owner wire comparison; no model, device or network."""
from contextlib import contextmanager, nullcontext
import base64
import hashlib
import json
import math
import struct
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from local_ai_hub import nomic_managed_owner as m
from local_ai_hub.nomic_candidate_observer import RetainedCandidateMeasurement, candidate_input_digest
from local_ai_hub.nomic_candidate_measurements import MeasurementHold
from local_ai_hub.nomic_managed_preset import NomicManagedPreset
from local_ai_hub.nomic_contract import NOMIC_V2_MOE_MODEL, nomic_input_protocol_id, truncate_and_normalize_vector
from local_ai_hub.nomic_retrieval_config import nomic_cuda_runtime_fingerprint


def _fixture(wire, mode=None):
    owner = object.__new__(m.NomicManagedOwner)
    owner._lock = threading.RLock()
    owner.preset = NomicManagedPreset(NOMIC_V2_MOE_MODEL, "synthetic", "http://127.0.0.1:12675")
    owner._api_key = "synthetic"
    owner._session_guard_active = True
    owner._session_thread = threading.get_ident()
    owner._session_deadline = time.monotonic() + 10
    owner._capacity_bound = True
    job = object()
    owner._owned_job = job
    owner._managed_process = SimpleNamespace(_local_ai_job_handle=job, poll=lambda: None)
    owner._current = lambda *_: None
    owner._active = lambda *_: None
    owner._bound_operation = lambda deadline, stop: (deadline, stop, None)
    owner._receipt = {"model": NOMIC_V2_MOE_MODEL, "alias": owner.preset.alias, "device": "CUDA0",
        "model_digest": m.NOMIC_Q5_SHA256, "engine_sha256": m.NOMIC_CUDA_ENGINE_SHA256,
        "build_info": "stock " + m.NOMIC_CUDA_BUILD,
        "runtime_fingerprint": nomic_cuda_runtime_fingerprint(), "gpu_identity": "1"*64,
        "native_process_identity": (20, 91), "reservation_generation": "2"*32,
        "embedding_execution_protocol": m.NOMIC_OWNED_EXECUTION_PROTOCOL,
        "embedding_input_protocol": nomic_input_protocol_id(256),
        "embedding_dimension": 256, "embedding_normalized": True}
    observed = RetainedCandidateMeasurement(owner, wire_encoding=wire)
    owner._candidate_measurement = observed
    observed.ready()
    # Full-width synthetic vectors in reversed response index order.
    raw = [[1.0, -0.5] + [0.0]*766, [0.25, 1.0] + [0.0]*766]
    raw_bytes = [struct.pack("<768f", *row) for row in raw]
    actual_bytes = []
    sends = []
    @contextmanager
    def opened(request, *args, before_send, **kwargs):
        before_send(request.full_url, ("127.0.0.1", 12675))
        data = json.loads(request.data)
        if request.full_url.endswith("/tokenize"):
            body = json.dumps({"tokens":[0,1,2]}).encode()
        else:
            assert request.full_url.endswith("/v1/embeddings")
            sends.append(data["encoding_format"])
            vals = ([base64.b64encode(x).decode("ascii") for x in raw_bytes]
                    if data["encoding_format"] == "base64" else raw)
            if mode == "wrong_format":
                vals = raw if data["encoding_format"] == "base64" else [base64.b64encode(x).decode("ascii") for x in raw_bytes]
            if mode == "invalid_b64":
                vals[1] = vals[1][:-1] + "!"
            rows = [{"object":"embedding", "index":i, "embedding":vals[i]} for i in (1,0)]
            body = json.dumps({"model":owner.preset.alias, "object":"list", "data":rows}).encode()
            actual_bytes.append(len(body))
        yield body
    texts = ["synthetic first", "synthetic second"]
    plan = {"request_id":"3"*64, "role":"document", "language":"en", "item_count":2,
            "input_sha256":candidate_input_digest(owner.preset,texts,query=False)}
    with (patch.object(m, "_open_interruptible_response", opened),
          patch.object(m, "_cancel_response_on_stop", lambda *_: nullcontext()),
          patch.object(m, "_read_response_body", lambda body,*args,**kw: body)):
        if mode is not None:
            with pytest.raises(m.NomicOwnerError):
                observed.embed(texts,query=False,language="en",plan=plan,deadline=time.monotonic()+5)
            assert len(sends) == 1 and not observed._wire_rows and observed._failure is not None
            return sends
        result = observed.embed(texts,query=False,language="en",plan=plan,deadline=time.monotonic()+5)
    assert result["embeddings"] == [truncate_and_normalize_vector(row,256) for row in raw]
    assert sends == [wire or "float"]
    if wire is None:
        assert not observed._wire_rows
        return None
    row = observed._wire_rows[0]
    assert row["response_body_bytes"] == actual_bytes[0]
    assert row["raw768_f32le_sha256"] == hashlib.sha256(b"".join(raw_bytes)).hexdigest()
    assert row["normalized256_f32le_sha256"] == hashlib.sha256(b"".join(
        struct.pack("<256f",*v) for v in result["embeddings"])).hexdigest()
    assert set(row) == {"request_id","input_sha256","item_count","response_body_bytes",
                        "raw768_f32le_sha256","normalized256_f32le_sha256"}
    with pytest.raises(MeasurementHold):
        observed.wire_comparison_fields()  # No positive terminal receipt yet.
    return row


def test_canonical_base64_and_float_ordered_parity():
    baseline = _fixture("float")
    candidate = _fixture("base64")
    for key in ("request_id","input_sha256","item_count","raw768_f32le_sha256","normalized256_f32le_sha256"):
        assert baseline[key] == candidate[key]
    assert _fixture(None) is None  # Legacy measured float receives no sidecar.
    assert _fixture("base64","wrong_format") == ["base64"]
    assert _fixture("base64","invalid_b64") == ["base64"]
    assert _fixture(None,"wrong_format") == ["float"]


def test_base64_decoder_exact_dimensions_finite_and_canonical():
    good = base64.b64encode(struct.pack("<768f",*([0.125]*768))).decode("ascii")
    assert m._decode_nomic_base64_vector(good) == [0.125]*768
    bad = [None, [], good[:-1], good+"=", good[:-1]+"!", good[:-1]+" ", good[:-1]+"é",
           base64.b64encode(struct.pack("<767f",*([1.0]*767))).decode("ascii"),
           base64.b64encode(struct.pack("<768f",float("nan"),*([1.0]*767))).decode("ascii"),
           base64.b64encode(struct.pack("<768f",float("inf"),*([1.0]*767))).decode("ascii")]
    for value in bad:
        with pytest.raises(m.NomicOwnerError):
            m._decode_nomic_base64_vector(value)
    for value in (True,"auto","Base64",{},1):
        with pytest.raises(MeasurementHold):
            RetainedCandidateMeasurement(None,wire_encoding=value)

def test_wire_comparison_terminal_separates_runtime_fingerprint(monkeypatch):
    from datetime import datetime, timezone, timedelta
    from local_ai_hub import nomic_candidate_workload as w, nomic_candidate_measurements as adapter
    from local_ai_hub import nomic_terminal_evidence as terminal, model_capability_matrix as matrix
    from local_ai_hub.nomic_retrieval_config import nomic_cuda_runtime_fingerprint

    now = datetime.now(timezone.utc)
    monkeypatch.setattr(terminal,"windows_host_identity",lambda:"4"*64)
    monkeypatch.setattr(matrix,"host_fingerprint",lambda _:"5"*64)
    done = threading.Event();done.set()
    owner = SimpleNamespace(cleanup_event=done,_capacity_lease=None,_managed_process=None,
                            _owned_job=None,_job_closed=True,_marker_cleaned=True,config={"_hardware":{}})
    store = SimpleNamespace(status_snapshot=lambda:(None,False,None,[],None))
    outputs = {}
    for wire in (None,"float","base64"):
        workload = object.__new__(w.NomicMeasuredWorkload)
        workload.wire_encoding = wire
        workload.wire_comparison = None
        workload.host_fingerprint = "5"*64
        workload.run_id = "a"*32
        workload.valid_until = (now+timedelta(minutes=1)).isoformat()
        workload.started_at = (now-timedelta(seconds=10)).isoformat()
        receipt = {"model":NOMIC_V2_MOE_MODEL,"alias":"synthetic","device":"CUDA0",
            "model_digest":m.NOMIC_Q5_SHA256,"engine_sha256":m.NOMIC_CUDA_ENGINE_SHA256,
            "build_info":"stock "+m.NOMIC_CUDA_BUILD,"runtime_fingerprint":nomic_cuda_runtime_fingerprint(),
            "gpu_identity":"6"*64,
            "native_process_identity":(20,91),"reservation_generation":"7"*32,
            "embedding_execution_protocol":m.NOMIC_OWNED_EXECUTION_PROTOCOL,
            "embedding_input_protocol":nomic_input_protocol_id(256),"embedding_dimension":256,
            "embedding_normalized":True}
        workload.plans = [{"request_id":f"{i:064x}","input_sha256":"8"*64,"role":"query",
                           "language":"en","item_count":1} for i in range(80)]
        fields = {"owner_identity_sha256":adapter.canonical_digest(adapter.owner_identity(receipt)),
                  "requests":[dict(row) for row in workload.plans]}
        durable = {"host_identity_sha256":"4"*64,"gpu_identity":"6"*64,"requested_bytes":100,
                   "job_active_processes":0}
        workload.resources = [{"gpu_identity":"6"*64,"requested_model_budget_bytes":100} for _ in range(3)]
        workload.loaded = [[],[]]
        workload.placement = {"offloaded_layers":13,"total_offloadable_layers":13,"cuda0_model_buffer_mib":1.0}
        workload.snapshot_digest = "9"*64
        fragment = {"owner_observation_fields":fields,"owner_receipt":receipt,"peak_observed_ns":1}
        wire_rows = [{"request_id":row["request_id"],"input_sha256":row["input_sha256"],
                      "item_count":1,"response_body_bytes":100,"raw768_f32le_sha256":"a"*64,
                      "normalized256_f32le_sha256":"b"*64} for row in workload.plans]
        measured = SimpleNamespace(observation_fields=lambda:fragment,durable_terminal_fields=lambda:durable,
                                   wire_comparison_fields=lambda:{"encoding_format":wire,"requests":wire_rows})
        assert workload.owner_finished(owner,measured)["success"] is True
        output = workload.parent_finished(store,("d"*64,"7"*32),owner)
        assert not output["production_authorized"] and not output["activation_allowed"]
        assert output["terminal"]["owner_trace_sha256"] == adapter.canonical_digest(output["owner_trace"])
        if wire is None:
            assert "wire_comparison" not in output
        else:
            report = output["wire_comparison"]
            assert report["encoding_format"] == wire
            assert report["runtime_fingerprint"] == output["observation"]["runtime_fingerprint"]
            assert adapter.canonical_digest(report) == output["wire_comparison_sha256"] == output["owner_trace"]["wire_comparison_sha256"]
        outputs[wire] = output["observation"]["runtime_fingerprint"]
    assert outputs[None] == outputs["float"] == nomic_cuda_runtime_fingerprint()
    assert outputs["base64"] != outputs["float"]
