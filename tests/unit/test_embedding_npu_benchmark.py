"""Synthetic receipt and workflow controls; no model, device or live index."""
import copy
import contextlib
import io
import json
import math
import os
import sys
import types
from pathlib import Path
from unittest.mock import patch

from tools import benchmark_embedding_npu as bench


TARGET = {
    "model": "intfloat/multilingual-e5-small",
    "revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
    "digest": "a" * 64,
    "device": "NPU.0",
    "dimension": 3,
    "max_seq_length": 512,
}


class FakeEmbedder:
    def __init__(self, *, mutation=None, wrong_quality=False, cleanup=True):
        self.calls = []
        self.mutation = mutation
        self.wrong_quality = wrong_quality
        self.cleanup = cleanup
        self.closed = False

    def encode_qualified(self, texts, **kwargs):
        self.calls.append((texts, kwargs))
        index = len(self.calls) - 1
        rows = bench._QUERIES if kwargs["query"] else bench._DOCUMENTS
        vectors = []
        for text in texts:
            row = next(row for row in rows if row[2] == text)
            topic = row[3] if kwargs["query"] else row[0].split("-")[0]
            coordinate = ["calendar", "backup", "printer"].index(topic)
            if kwargs["query"] and self.wrong_quality:
                coordinate = (coordinate + 1) % 3
            vectors.append([float(i == coordinate) for i in range(3)])
        value = {
            "success": True, "model": TARGET["model"], "backend": "openvino",
            "device": TARGET["device"], "model_digest": TARGET["digest"],
            "model_revision": None, "embedding_space_id": "b" * 64, "embedding_dimension": 3,
            "normalized": True, "degraded": False, "fallback": None,
            "computed": len(texts), "unique_computed": len(texts), "cache_hits": 0,
            "batch_deduplicated": 0, "embeddings": vectors,
        }
        if self.mutation:
            self.mutation(index, value)
        return value

    def close(self):
        self.closed = True
        return self.cleanup


def _run(fake):
    return bench.run_smoke(fake, **TARGET)


def test_all_eight_exact_uncached_batches_and_bilingual_retrieval():
    fake = FakeEmbedder()
    report = _run(fake)
    assert report["status"] == "complete"
    assert report["npu_runtime_evidence"] is True
    assert report["smoke_quality_pass"] is True
    assert report["qualification_receipt_issued"] is False
    assert report["activation_allowed"] is False
    assert len(report["attempts"]) == len(fake.calls) == report["expected_attempt_count"] == 8
    assert sum(row["computed"] for row in report["attempts"]) == 12
    assert report["retrieval"]["by_language"] == {
        "en": {"cases": 3, "top1_hits": 3, "mean_recall_at_2": 1.0},
        "cs": {"cases": 3, "top1_hits": 3, "mean_recall_at_2": 1.0},
    }
    assert len(report["synthetic_fixture_sha256"]) == 64
    for (texts, kwargs), row in zip(fake.calls, report["attempts"], strict=True):
        assert kwargs["expected_model_digest"] == TARGET["digest"]
        assert kwargs["expected_backend"] == "openvino"
        assert kwargs["expected_device"] == TARGET["device"]
        assert kwargs["query"] == (row["purpose"] == "query")
        assert kwargs["language"] == row["language"]
        assert 0 < kwargs["wait_timeout_seconds"] <= 30
        assert row["requested_count"] == len(texts)
        assert row["status"] == "complete"
        assert row["cache_hits"] == 0
        assert row["device"] == "NPU.0"
        assert row["model_revision"] is None  # not invented from configured revision


def test_wrong_quality_never_implies_candidate_promotion():
    report = _run(FakeEmbedder(wrong_quality=True))
    assert report["npu_runtime_evidence"] is True
    assert report["smoke_quality_pass"] is False
    assert report["activation_allowed"] is False
    assert report["retrieval"]["by_language"]["cs"]["top1_hits"] == 0


def test_intermediate_route_failure_does_not_disappear_or_retry():
    changes = (
        {"backend": "sentence-transformers", "device": "cpu"},
        {"device": "NPU.1"}, {"device": "NPU"},
        {"model": "other/model"}, {"model_digest": "e" * 64},
        {"model_revision": "e" * 40}, {"embedding_space_id": "e" * 64},
        {"degraded": True}, {"degraded": None}, {"fallback": "openvino"},
        {"timed_out": True}, {"outcome_unknown": True}, {"success": False},
    )
    for change in changes:
        def mutate(index, value):
            if index == 3:
                value.update(change)
        fake = FakeEmbedder(mutation=mutate)
        report = _run(fake)
        assert report["npu_runtime_evidence"] is False, change
        assert report["smoke_quality_pass"] is None, change
        assert report["retrieval"] is None, change
        assert len(fake.calls) == len(report["attempts"]) == 4, change
        assert report["attempts"][3]["status"] != "complete", change


def test_every_required_receipt_field_has_authority():
    for key in ("model", "backend", "device", "model_digest", "model_revision", "embedding_space_id",
                "embedding_dimension", "normalized", "degraded", "fallback", "computed", "cache_hits",
                "unique_computed", "batch_deduplicated", "embeddings"):
        def mutate(index, value):
            if index == 1:
                del value[key]
        fake = FakeEmbedder(mutation=mutate)
        report = _run(fake)
        assert report["npu_runtime_evidence"] is False, key
        assert report["retrieval"] is None, key
        assert len(fake.calls) == 2, key


def test_incomplete_cached_or_deduplicated_work_never_counts_as_physical_inference():
    for changes in ({"computed": 2}, {"computed": True}, {"cache_hits": 1},
                    {"unique_computed": 2}, {"batch_deduplicated": 1},
                    {"cache_hits": False}, {"unique_computed": "3"}):
        def mutate(index, value):
            if index == 0:
                value.update(changes)
        fake = FakeEmbedder(mutation=mutate)
        report = _run(fake)
        assert report["status"] == "uncached_computation_unverified", changes
        assert report["npu_runtime_evidence"] is False
        assert len(fake.calls) == 1


def test_invalid_vectors_are_rejected_before_quality_metrics():
    changes = (
        {"embeddings": []}, {"embedding_dimension": 4}, {"normalized": False},
        {"embeddings": [[1.0, 0.0, 0.0]] * 2},
        {"embeddings": [[0.0, 0.0, 0.0]] * 3},
        {"embeddings": [[0.5, 0.0, 0.0]] * 3},
        {"embeddings": [[math.nan, 0.0, 1.0]] * 3},
        {"embeddings": [[math.inf, 0.0, 1.0]] * 3},
        {"embeddings": [[True, 0, 0]] * 3},
        {"embeddings": [["1", 0, 0]] * 3},
        {"embeddings": [[10**1000, 0, 0]] * 3},
    )
    for change in changes:
        def mutate(index, value):
            if index == 0:
                value.update(copy.deepcopy(change))
        fake = FakeEmbedder(mutation=mutate)
        report = _run(fake)
        assert report["status"] == "vector_inventory_invalid", change.keys()
        assert report["retrieval"] is None
        assert len(fake.calls) == 1


def test_exception_or_deadline_is_visible_and_never_automatically_retried():
    def mutate(index, _value):
        if index == 0:
            raise TimeoutError("synthetic")
    fake = FakeEmbedder(mutation=mutate)
    assert _run(fake)["status"] == "request_exception"
    assert len(fake.calls) == 1

    fake = FakeEmbedder()
    with patch.object(bench.time, "monotonic", side_effect=[0.0, 0.0, 181.0]):
        report = _run(fake)
    assert report["status"] == "deadline_exceeded"
    assert len(fake.calls) == 1
    assert report["npu_runtime_evidence"] is False


def _wrapper(fake):
    configs = []
    def new_embedder(config):
        configs.append(config)
        assert Path(config["server"]["state_dir"]).is_dir()
        return fake
    embeddings = types.ModuleType("local_ai_hub.embeddings")
    embeddings.EmbeddingModel = new_embedder
    embeddings.embedding_runtime_identity = lambda backend, device: {
        "backend": backend, "device": device, "python": "fixture",
        "packages": {"openvino": "fixture"},
    }
    return configs, patch.dict(sys.modules, {"local_ai_hub.embeddings": embeddings})


def test_wrapper_uses_exact_named_e5_and_isolated_uncached_no_fallback_configuration():
    fake = FakeEmbedder()
    configs, provider = _wrapper(fake)
    with provider, patch.dict(os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}):
        report = bench.run_benchmark(**TARGET)
    assert len(configs) == 1
    config = configs[0]
    assert config["models"]["embedding"] == TARGET["model"]
    assert config["models"]["embedding_revision"] == TARGET["revision"]
    assert config["models"]["allow_hf_downloads"] is False
    assert config["models"]["embedding_dimension"] == 3
    assert config["models"]["embedding_device"] == "NPU.0"
    assert config["models"]["embedding_backend"] == "openvino"
    assert config["openvino"]["cpu_fallback"] is False
    assert config["cache"]["embeddings"] is False
    assert config["cpu_retrieval"]["embedding_trust_remote_code"] is False
    assert config["cpu_retrieval"]["embedding_max_seq_length"] == 512
    assert Path(config["openvino"]["cache_dir"]).parent == Path(config["server"]["state_dir"])
    assert not Path(config["server"]["state_dir"]).exists()
    assert fake.closed and report["cleanup_confirmed"] is True
    assert report["npu_runtime_evidence"] is True


def test_wrapper_never_claims_cleanup_or_npu_after_unconfirmed_cleanup():
    fake = FakeEmbedder(cleanup=False)
    configs, provider = _wrapper(fake)
    with provider, patch.dict(os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}):
        try:
            bench.run_benchmark(**TARGET)
        except RuntimeError as exc:
            assert "cleanup" in str(exc)
        else:
            assert False, "unconfirmed cleanup must not publish the report"
    assert fake.closed
    assert not Path(configs[0]["server"]["state_dir"]).exists()


def test_invalid_authority_and_offline_guard_precede_adapter_creation():
    fake = FakeEmbedder()
    configs, provider = _wrapper(fake)
    with provider, patch.dict(os.environ, {"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}):
        for changes in ({"device": "CPU"}, {"device": "AUTO"}, {"device": "NPUx"},
                        {"digest": "bad"}, {"revision": "main"}, {"model": "C:/Models/e5"},
                        {"model": "../escape"}, {"max_seq_length": True}, {"dimension": 0},
                        {"revision": "f" * 40},
                        {"model": "Harfusha/local-ai-hub-bge-small-en-v1-5-code"}):
            try:
                bench.run_benchmark(**(TARGET | changes))
            except ValueError:
                pass
            else:
                assert False, changes
    with provider, patch.dict(os.environ, {"HF_HUB_OFFLINE": "0", "TRANSFORMERS_OFFLINE": "1"}):
        try:
            bench.run_benchmark(**TARGET)
        except ValueError as exc:
            assert "offline" in str(exc)
        else:
            assert False
    assert not configs


def test_cli_receipt_exit_status_and_offline_environment():
    for quality, expected_exit in ((False, 0), (True, 1)):
        fake = FakeEmbedder(wrong_quality=quality)
        configs, provider = _wrapper(fake)
        argv = ["benchmark_embedding_npu", "--model", TARGET["model"], "--model-revision", TARGET["revision"],
                "--snapshot-sha256", TARGET["digest"], "--device", TARGET["device"],
                "--dimension", str(TARGET["dimension"]), "--max-seq-length", str(TARGET["max_seq_length"])]
        buffer = io.StringIO()
        with provider, patch.object(sys, "argv", argv), patch.dict(os.environ, {
            "HF_HUB_OFFLINE": "0", "TRANSFORMERS_OFFLINE": "0",
        }), contextlib.redirect_stdout(buffer):
            assert bench.main() == expected_exit
            assert os.environ["HF_HUB_OFFLINE"] == os.environ["TRANSFORMERS_OFFLINE"] == "1"
        value = json.loads(buffer.getvalue())
        assert len(configs) == 1
        assert value["npu_runtime_evidence"] is True
        assert value["smoke_quality_pass"] is (not quality)
        assert value["activation_allowed"] is False
        assert fake.closed
