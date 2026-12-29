"""Exact static NPU accounting; fake models/tokenizers, no accelerator load."""
from __future__ import annotations

import threading
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from local_ai_hub import embeddings as emb, gpu_sharing, npu_static_shapes as shapes
from local_ai_hub.auxiliary_execution import AuxiliaryAdmissionError, auxiliary_model_tokens


class Tokenizer:
    def __init__(self, *, unknown=False):
        self.unknown = unknown
        self.calls = []

    def encode(self, text, *, text_pair=None, add_special_tokens=True, truncation=False):
        self.calls.append((text, text_pair, add_special_tokens, truncation))
        assert add_special_tokens is True and truncation is False
        if self.unknown:
            return None
        return [1] * (len(text.split()) + len((text_pair or "").split()) + 2)


class FakeOV:
    def __init__(self):
        self.request = None
        self.events = []

    def clear_requests(self):
        self.request = None
        self.events.append("clear")

    def reshape(self, batch, width):
        assert self.request is None
        self.events.append((batch, width))

    def compile(self):
        self.events.append("compile")
        self.request = object()


class FakeModel:
    def __init__(self, tokenizer, shape=None):
        self.tokenizer = tokenizer
        self.max_seq_length = 512
        self._lah_npu_static_shape = shape
        self.predictions = []

    def encode(self, texts, **kwargs):
        self.predictions.append((list(texts), kwargs))
        return [[0.6, 0.8] for _ in texts]

    def predict(self, pairs, **kwargs):
        self.predictions.append((list(pairs), kwargs))
        return [0.5 for _ in pairs]


class _FakeCache:
    def __init__(self):
        self.values = {}

    def get_many(self, keys):
        return {key: self.values[key] for key in keys if key in self.values}

    def set_many(self, values):
        self.values.update(values)


def _shared(monkeypatch, module):
    charged = []
    def charge(**kwargs):
        charged.append(kwargs["input_tokens"])
        return nullcontext()
    monkeypatch.setattr(gpu_sharing, "ordinary_cuda_route_allowed", lambda *_args, **_kw: True)
    monkeypatch.setattr(module, "auxiliary_call", charge)
    monkeypatch.setattr(module, "auxiliary_timeout", lambda value: value)
    monkeypatch.setattr(module, "check_auxiliary_budget", lambda _stage: None)
    monkeypatch.setattr(module, "run_auxiliary_inference_attempt", lambda _telemetry, **kwargs: kwargs["operation"]())
    monkeypatch.setattr(module, "current_execution_budget", lambda: None)
    return charged


def _embedding(monkeypatch, *, bucket=True, device="NPU", unknown=False):
    charged = _shared(monkeypatch, emb)
    tokenizer = Tokenizer(unknown=unknown)
    ov = FakeOV()
    shape = shapes.NpuStaticShape(ov, max_length=512, batch_size=1) if bucket else None
    model = FakeModel(tokenizer, shape)
    runtime = object.__new__(emb.EmbeddingModel)
    runtime._model = model
    runtime.active_backend = runtime.backend = "openvino" if device == "NPU" else "sentence-transformers"
    runtime.active_device = runtime.device = device
    runtime._loaded_model_name = runtime.model_name = "synthetic-embedding"
    runtime._encoder_lock = threading.RLock()
    runtime._execution_local = threading.local()
    runtime._cpu_gate = SimpleNamespace(slot=lambda *_args, **_kw: nullcontext())
    runtime._snapshot_pin = None
    runtime.batch_size = 1
    runtime.max_seq_length = 512
    runtime._model_provenance = lambda _identity: {}
    runtime._embedding_load_generation = lambda _identity: "synthetic-generation"
    runtime._embedding_prompt = lambda query: "query: " if query else "passage: "
    runtime._embedding_input_protocol = lambda _identity: None
    runtime._ensure_st_model = lambda **_kwargs: False
    admitted = []
    runtime._admit_embedding_batch = lambda texts, **kwargs: admitted.append((list(texts), kwargs))
    def fake_native(owner, texts, **kwargs):
        width = kwargs.get("static_sequence_length")
        if shape is not None:
            shape.ensure(width)
        return owner.encode(texts, **kwargs)
    runtime._encode_static_npu_batch = fake_native
    return runtime, model, tokenizer, shape, admitted, charged


def test_exact_inventory_counts_all_semantic_inputs_or_none():
    tokenizer = Tokenizer()
    model = FakeModel(tokenizer)
    result = shapes.exact_token_inventory(model, ["query: hello", ("what now", "answer with context")])
    assert (result.total, result.maximum, result.last) == (11, 7, 7)
    assert tokenizer.calls == [("query: hello", None, True, False), ("what now", "answer with context", True, False)]
    assert shapes.exact_token_inventory(FakeModel(Tokenizer(unknown=True)), ["a"]) is None
    assert shapes.exact_token_inventory(model, []) is None
    assert shapes.exact_token_inventory(model, [("a", "b", "c")]) is None


def test_embedding_static_shape_and_admission_use_one_exact_prefix_tokenization(monkeypatch):
    runtime, model, tokenizer, shape, admitted, charged = _embedding(monkeypatch)
    for query, text in [(True, "word " * 125), (False, "word " * 126), (True, "short")]:
        vectors, backend = runtime._encode_st_batch([text], query=query, priority=3)
        assert vectors == [[0.6, 0.8]] and backend == "openvino"
    assert [row[1]["static_sequence_length"] for row in admitted] == [128, 512, 512]
    assert [row[1]["input_tokens"] for row in admitted] == charged == [128, 129, 4]
    assert len(tokenizer.calls) == 3
    assert tokenizer.calls[0][0].startswith("query: ") and tokenizer.calls[1][0].startswith("passage: ")
    assert shape.ov_model.events == ["clear", (1, 128), "compile", "clear", (1, 512), "compile"]
    assert len(model.predictions) == 3


def test_embedding_unknown_uses_existing_byte_admission_and_full_shape(monkeypatch):
    runtime, model, tokenizer, shape, admitted, charged = _embedding(monkeypatch, unknown=True)
    vectors, backend = runtime._encode_st_batch(["žlutý"], query=True, priority=3)
    expected = len("query: žlutý".encode("utf-8")) + 32
    assert backend == "openvino" and vectors == [[0.6, 0.8]]
    assert charged == [expected] and admitted[0][1]["input_tokens"] == expected
    assert admitted[0][1]["static_sequence_length"] == 512
    assert len(tokenizer.calls) == 2  # unknown shape and conservative existing admission
    assert shape.active_width == 512 and len(model.predictions) == 1


def test_embedding_known_overlength_keeps_typed_refusal_before_inference(monkeypatch):
    runtime, model, tokenizer, shape, admitted, charged = _embedding(monkeypatch)
    with pytest.raises(AuxiliaryAdmissionError) as caught:
        runtime._encode_st_batch(["word " * 512], query=True, priority=3)
    assert caught.value.result()["error_code"] == "invalid_auxiliary_input"
    assert caught.value.result()["operation_not_started"] is True
    assert not charged and not admitted and not model.predictions and shape.active_width is None
    assert len(tokenizer.calls) == 1


@pytest.mark.parametrize("device", ["NPU", "cpu"])
def test_embedding_nonbucket_path_keeps_existing_one_pass(monkeypatch, device):
    runtime, model, tokenizer, _shape, admitted, charged = _embedding(monkeypatch, bucket=False, device=device)
    vectors, backend = runtime._encode_st_batch(["short"], query=False, priority=3)
    assert vectors == [[0.6, 0.8]] and backend == runtime.backend
    assert charged == [4] and admitted[0][1]["input_tokens"] == 4
    assert "static_sequence_length" not in admitted[0][1]
    assert len(tokenizer.calls) == 1 and len(model.predictions) == 1


def test_existing_auxiliary_limit_error_and_cpu_counts_unchanged():
    model = FakeModel(Tokenizer())
    assert auxiliary_model_tokens(model, [("q", "one")], max_length=4) == 4
    with pytest.raises(AuxiliaryAdmissionError) as caught:
        auxiliary_model_tokens(model, [("q", "one")], max_length=3)
    assert caught.value.result() == {
        "success": False, "terminal": True, "retryable": False, "operation_not_started": True,
        "error_code": "invalid_auxiliary_input",
        "error": "The final auxiliary input would be truncated by its tokenizer or model.",
    }
