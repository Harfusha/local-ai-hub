from __future__ import annotations

import hashlib
import io
import json
import math
import sys
import tomllib
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from local_ai_hub.embeddings import EmbeddingModel
from local_ai_hub.features import FeatureSet
from local_ai_hub.hardware import PROFILE_OVERRIDES
from local_ai_hub.http_route_registry import POST_ROUTE_REGISTRY
from local_ai_hub.hybrid_fusion import (
    classify_query_intent,
    compute_deterministic_boost,
    deduplicate_candidates,
    split_identifier_tokens,
)
from local_ai_hub.nomic_contract import (
    NOMIC_DOCUMENT_PREFIX,
    NOMIC_QUERY_PREFIX,
    NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
    NOMIC_V2_MOE_MODEL,
    apply_nomic_prefix,
    build_embedding_space_migration_plan,
    is_nomic_v2_moe_model,
    nomic_input_protocol_id,
    per_hardware_export_matrix,
    truncate_and_normalize_vector,
    verify_gguf_artifact,
)
from local_ai_hub.rag import RAGStore
from local_ai_hub.rag_chunking import _markdown_heading_chunks
from local_ai_hub.rag_search_helpers import fts_expanded_query_terms, fts_query_terms
from tools.benchmark_embedding_hybrid import compute_ranking_metrics, evaluate_corpus
from tools.model_training.train_nomic_v2_moe import (
    build_training_manifest,
    validate_disjoint_partitions,
)


def _deterministic_vec(text: str, dim: int = 768) -> list[float]:
    raw = [0.0] * dim
    for token in split_identifier_tokens(text, include_original=True, min_len=2):
        h = int(hashlib.sha256(token.casefold().encode("utf-8")).hexdigest()[:8], 16)
        raw[h % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in raw)) or 1.0
    return [v / norm for v in raw]


def test_nomic_model_matching_and_prefixing():
    assert is_nomic_v2_moe_model(NOMIC_V2_MOE_MODEL)
    assert is_nomic_v2_moe_model("C:/AI/models/research/moe-20261222/nomic-embed-text-v2-moe.Q5_K_M.gguf")
    assert not is_nomic_v2_moe_model("Harfusha/local-ai-hub-bge-small-en-v1-5-code")
    assert not is_nomic_v2_moe_model("nomic-embed-text:latest")

    assert apply_nomic_prefix("find auth", query=True) == f"{NOMIC_QUERY_PREFIX}find auth"
    assert apply_nomic_prefix(f"{NOMIC_QUERY_PREFIX}find auth", query=True) == f"{NOMIC_QUERY_PREFIX}find auth"
    assert apply_nomic_prefix("doc body", query=False) == f"{NOMIC_DOCUMENT_PREFIX}doc body"
    assert apply_nomic_prefix(f"{NOMIC_DOCUMENT_PREFIX}doc body", query=False) == f"{NOMIC_DOCUMENT_PREFIX}doc body"


def test_matryoshka_truncation_and_l2_normalization():
    vec = [float(i + 1) for i in range(768)]
    out = truncate_and_normalize_vector(vec, 256)
    assert len(out) == 256
    assert math.isclose(math.sqrt(sum(v * v for v in out)), 1.0, rel_tol=1e-9)

    with pytest.raises(ValueError):
        truncate_and_normalize_vector([1.0, 2.0], 256)
    with pytest.raises(ValueError):
        truncate_and_normalize_vector([0.0] * 256, 256)
    with pytest.raises(ValueError):
        truncate_and_normalize_vector([float("nan")] * 256, 256)


def test_verify_gguf_artifact_magic_and_sha256(tmp_path: Path):
    good = tmp_path / "nomic-embed-text-v2-moe.Q5_K_M.gguf"
    payload = b"GGUF" + b"\x00" * 32
    good.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()

    info = verify_gguf_artifact(good, expected_sha256=digest)
    assert info["format"] == "gguf"
    assert info["sha256"] == digest

    bad = tmp_path / "bad.gguf"
    bad.write_bytes(b"NOPE" + b"\x00" * 32)
    with pytest.raises(ValueError, match="bad magic"):
        verify_gguf_artifact(bad)


def test_export_matrix_never_marks_cuda_gguf_as_npu_format():
    targets = per_hardware_export_matrix(256)
    assert all(not target.gguf_npu_supported for target in targets)
    npu = [t for t in targets if t.backend == "openvino"][0]
    assert npu.target_id == "intel_npu_openvino_ir"
    assert npu.artifact_format == "openvino_ir"
    assert "Unqualified NPU-only" in npu.notes
    assert "source_gguf_sha256" in npu.verification_requirements
    assert "derived_graph_sha256" in npu.verification_requirements
    assert "npu_cosine_parity_vs_q5_cpu>=0.99" in npu.verification_requirements
    assert "same_space_retrieval_parity" in npu.verification_requirements
    cpu = next(target for target in targets if target.target_id == "cpu_gguf_q5_k_m")
    assert cpu.artifact_format == "gguf" and cpu.quantization == "Q5_K_M"
    assert "integrated" in cpu.hardware_profiles and "CPU-only" in cpu.notes
    assert not any("vulkan" in target.target_id.lower() or "CPU/Vulkan" in target.notes for target in targets)
    assert all(target.matryoshka_dim == 256 for target in targets)


def test_safe_migration_plan_preserves_existing_index_on_space_change():
    plan = build_embedding_space_migration_plan(
        workspace="ws-repo",
        old_embedding_space="bge-384-space",
        new_embedding_space="nomic-v2-moe-256-space",
        old_dimension=384,
        new_dimension=256,
        old_chunker_version="v3",
        new_chunker_version="v4",
        old_vector_count=1200,
    )
    assert plan.requires_reindex is True
    assert plan.preserve_existing_until_swapped is True
    assert plan.strategy == "shadow_build_then_atomic_swap"
    assert "embedding_space_changed" in plan.reasons
    assert "embedding_dimension_changed" in plan.reasons
    assert plan.shadow_workspace.startswith("ws-repo__reindex_")

    noop = build_embedding_space_migration_plan(
        workspace="ws-repo",
        old_embedding_space="same",
        new_embedding_space="same",
        old_dimension=256,
        new_dimension=256,
        old_vector_count=50,
    )
    assert noop.requires_reindex is False
    assert noop.strategy == "reuse_existing_index"


def test_embeddings_nomic_protocol_cache_separation_and_llama_cpp_backend(tmp_path: Path):
    base_cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {
            "embedding": NOMIC_V2_MOE_MODEL,
            "embedding_backend": "llama_cpp",
            "embedding_device": "cuda",
            "embedding_dimension": 256,
            "embedding_url": "http://127.0.0.1:12440",
        },
        "cache": {"embeddings": False},
        "features": {"rag": True},
    }
    emb_256 = EmbeddingModel(base_cfg)
    assert emb_256._embedding_input_protocol("llama_cpp:cuda:nomic") == nomic_input_protocol_id(256)
    assert emb_256._embedding_prompt(True) == NOMIC_QUERY_PREFIX
    assert emb_256._embedding_prompt(False) == NOMIC_DOCUMENT_PREFIX
    assert emb_256._embedding_normalized("llama_cpp:cuda:nomic") is True

    cfg_768 = json.loads(json.dumps(base_cfg))
    cfg_768["models"]["embedding_dimension"] = 768
    emb_768 = EmbeddingModel(cfg_768)
    assert emb_256.embedding_space_id() != emb_768.embedding_space_id()

    captured: list[dict] = []

    class _FakeResp:
        def __init__(self, body: bytes) -> None:
            self._buf = io.BytesIO(body)

        def read(self) -> bytes:
            return self._buf.read()

        def __enter__(self) -> _FakeResp:
            return self

        def __exit__(self, *args: object) -> None:
            return None

    def _fake_urlopen(req: urllib.request.Request, timeout: float = 30.0) -> _FakeResp:
        payload = json.loads(req.data.decode("utf-8"))
        captured.append(payload)
        rows = [{"index": i, "embedding": _deterministic_vec(t, 768)} for i, t in enumerate(payload["input"])]
        return _FakeResp(json.dumps({"data": rows}).encode("utf-8"))

    with patch("urllib.request.urlopen", side_effect=_fake_urlopen) as urlopen:
        assert emb_256._encode_llama_cpp(["hello world"], query=True) is None
        urlopen.assert_not_called()
        with patch("local_ai_hub.nomic_candidate_execution.native_nomic_requested", return_value=False):
            vecs = emb_256._encode_llama_cpp(["hello world"], query=True)
    assert vecs is not None and len(vecs) == 1 and len(vecs[0]) == 256
    assert math.isclose(math.sqrt(sum(v * v for v in vecs[0])), 1.0, rel_tol=1e-6)
    assert captured[0]["input"] == [f"{NOMIC_QUERY_PREFIX}hello world"]

    # Non-loopback URLs must be rejected.
    remote_cfg = json.loads(json.dumps(base_cfg))
    remote_cfg["models"]["embedding_url"] = "https://example.com"
    emb_remote = EmbeddingModel(remote_cfg)
    with patch("local_ai_hub.nomic_candidate_execution.native_nomic_requested", return_value=False):
        assert emb_remote._encode_llama_cpp(["hello"], query=True) is None
    assert "loopback" in emb_remote._load_error


def test_markdown_heading_chunker_preserves_breadcrumbs_and_code_fences():
    doc = (
        "# Architecture\n\n"
        "High-level overview paragraph.\n\n"
        "## Retrieval Pipeline\n\n"
        + ("Hybrid search combines Nomic 256d vectors with BM25 FTS5.\n\n" * 6)
        + "```python\ndef example_fn():\n    return 42\n```\n\n"
        "### Deduplication\n\n"
        "SimHash removes near-duplicate overlapping chunks.\n"
    )
    chunks = _markdown_heading_chunks(doc, size=220, overlap=40)
    assert len(chunks) >= 3
    assert any("def example_fn():" in c and "return 42" in c for c in chunks)
    assert any("Architecture > Retrieval Pipeline" in c or "## Retrieval Pipeline" in c for c in chunks)


def test_identifier_splitting_fts_terms_intent_boost_and_dedup():
    assert "get_user_by_id" in fts_expanded_query_terms("get_user_by_id")
    assert "user" in fts_expanded_query_terms("get_user_by_id")
    assert "Fusion" in fts_expanded_query_terms("HybridFusion") or "hybrid" in fts_expanded_query_terms("HybridFusion")
    # Preserve existing strict fts_query_terms behavior.
    assert fts_query_terms("_qualified_document_routes_for_query") == ["_qualified_document_routes_for_query"]

    code_w = classify_query_intent("fix parse_config in config.py")
    assert code_w["lexical"] > code_w["dense"]
    cs_concept_w = classify_query_intent("Jak funguje architektura vyhledávání")
    assert cs_concept_w["dense"] > cs_concept_w["lexical"]

    # Bounded boost (never exponential blowup on repeated terms).
    b = compute_deterministic_boost("def in id a b c d", "src/auth.py", "def id(): pass\nclass id: pass\n" * 20)
    assert 1.0 <= b <= 1.85

    deduped = deduplicate_candidates(
        [
            {"content_hash": "h1", "text": "a" * 160},
            {"content_hash": "h1", "text": "a" * 160},
            {"content_hash": "h2", "text": "b" * 160},
        ],
        limit=10,
    )
    assert [row["content_hash"] for row in deduped] == ["h1", "h2"]


def test_rag_store_hybrid_search_has_no_reranker_fields(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "auth_service.py").write_text(
        "def authenticate_user_token(token: str) -> bool:\n"
        "    \"\"\"Verify bearer token signature and expiration.\"\"\"\n"
        "    return bool(token)\n",
        encoding="utf-8",
    )
    (repo / "guide.md").write_text(
        "# Deployment Guide\n\n## Backup Strategy\n\nRun daily SQLite snapshots before upgrade.\n",
        encoding="utf-8",
    )

    cfg = {
        "server": {"state_dir": str(tmp_path / "state")},
        "models": {"embedding": NOMIC_V2_MOE_MODEL, "embedding_dimension": 256},
        "rag": {"extensions": [".py", ".md"], "hybrid_candidates": 32},
        "features": {"rag": True},
    }

    class _FakeServices:
        def embed(self, texts: list[str], *, query: bool = False, **_kw: object) -> dict:
            vecs = [truncate_and_normalize_vector(_deterministic_vec(t, 768), 256) for t in texts]
            return {
                "success": True,
                "embeddings": vecs,
                "embedding_space_id": "nomic-v2-moe-256-test",
                "dimension": 256,
                "model": NOMIC_V2_MOE_MODEL,
                "backend": "llama_cpp",
                "device": "cpu",
                "model_digest": "a" * 64,
            }

        embeddings = SimpleNamespace(
            embedding_space_id=lambda *_a, **_k: "nomic-v2-moe-256-test",
            _configured_embedding_dimension=lambda: 256,
        )

    store = RAGStore(cfg, _FakeServices())
    store._embedding_retrieval_route = lambda operation, *, language=None: {
        "operation": operation,
        "language": language,
        "model": NOMIC_V2_MOE_MODEL,
        "backend": "llama_cpp",
        "device": "cpu",
        "model_digest": "a" * 64,
    }
    ws = store.workspace_id(str(repo))
    indexed = store.index(str(repo), workspace=ws)
    assert indexed["success"] is True

    result = store.search("authenticate_user_token bearer", workspace=ws, top_k=5)
    assert result["success"] is True
    assert "reranked" not in result
    assert "reranker" not in result.get("component_status", {})
    assert result["results"][0]["path"] == "auth_service.py"
    assert "hybrid_score" in result["results"][0]


def test_defaults_profiles_features_and_routes_have_no_reranker():
    defaults = tomllib.loads((ROOT / "defaults.toml").read_text(encoding="utf-8"))
    assert "reranker" not in defaults["models"]
    assert "reranker_backend" not in defaults["models"]
    assert "reranker_device" not in defaults["models"]
    assert "reranker" not in defaults["features"]
    assert "reranker" not in defaults["prewarm"]
    assert "reranker" not in defaults["cache"]
    assert "rerank_candidates" not in defaults["rag"]
    assert defaults["rag"]["hybrid_candidates"] >= 16

    for profile_name, overlay in PROFILE_OVERRIDES.items():
        assert "reranker" not in overlay.get("features", {}), f"{profile_name} still sets features.reranker"
        assert "reranker_batch_size" not in overlay.get("cpu_retrieval", {}), f"{profile_name} still sets reranker_batch_size"
        assert "rerank_candidates" not in overlay.get("rag", {}), f"{profile_name} still sets rerank_candidates"

    fs = FeatureSet.from_config(defaults)
    assert "reranking" not in fs.capability_status()

    all_post_paths = {path for rule in POST_ROUTE_REGISTRY for path in rule.paths}
    assert "/api/rerank" not in all_post_paths


def test_benchmark_harness_and_nomic_training_manifest():
    metrics = compute_ranking_metrics([["a", "b"], ["c", "a"]], [frozenset({"a"}), frozenset({"a"})], [10.0, 20.0])
    assert metrics["mrr"] == 0.75
    assert metrics["hit1"] == 0.5
    assert metrics["recall5"] == 1.0
    assert metrics["p50_ms"] == 15.0

    docs = [
        {"document_id": "d1", "path": "auth.py", "text": "def validate_jwt_token(token): return True"},
        {"document_id": "d2", "path": "notes.md", "text": "# Deployment\nBackup SQLite before upgrade."},
    ]
    queries = [
        {"domain": "code", "query": "validate_jwt_token", "relevant_document_ids": ["d1"]},
        {"domain": "text", "query": "backup sqlite before upgrade", "relevant_document_ids": ["d2"]},
    ]
    out = evaluate_corpus(
        documents=docs,
        queries=queries,
        embed_fn=lambda texts, _q: [_deterministic_vec(t, 768) for t in texts],
        dim=NOMIC_V2_MOE_DEFAULT_MATRYOSHKA_DIM,
        hybrid=True,
    )
    assert out["metrics"]["all"]["mrr"] == 1.0
    assert out["metrics"]["code"]["hit1"] == 1.0
    assert out["metrics"]["text"]["hit1"] == 1.0

    manifest = build_training_manifest(deploy_dim=256)
    assert manifest["deploy_dimension"] == 256
    assert manifest["task_prefixes"]["query"] == NOMIC_QUERY_PREFIX
    assert manifest["label_policy"]["reject_runtime_pseudo_labels"] is True

    # Disjoint partition validation passes cleanly, rejects pseudo-labels & leakage.
    valid_rows = [
        {
            "triplet_id": "t1", "split": "train", "domain": "code",
            "query": "parse config", "positive": "def parse_config(): pass", "negative": "def other(): pass",
            "group_id": "projA", "negative_group_id": "projA", "query_group_id": "q1",
            "positive_source_sha256": "a" * 64, "negative_source_sha256": "b" * 64,
            "label_source": "source_anchored_ast", "label_reference": "ref-1",
        },
        {
            "triplet_id": "t2", "split": "validation", "domain": "text",
            "query": "backup database", "positive": "Take snapshots daily.", "negative": "Log metrics.",
            "group_id": "projB", "negative_group_id": "projB", "query_group_id": "q2",
            "positive_source_sha256": "c" * 64, "negative_source_sha256": "d" * 64,
            "label_source": "human_reviewed", "label_reference": "ref-2",
        },
        {
            "triplet_id": "t3", "split": "holdout", "domain": "code",
            "query": "resolve cache key", "positive": "Return the cached result.", "negative": "Open a socket.",
            "group_id": "projC", "negative_group_id": "projC", "query_group_id": "q3",
            "positive_source_sha256": "e" * 64, "negative_source_sha256": "f" * 64,
            "label_source": "operator_approved", "label_reference": "ref-3",
        },
    ]
    summary = validate_disjoint_partitions(valid_rows)
    assert summary["valid"] is True and summary["counts"]["train"] == 1

    bad_label = [dict(valid_rows[0], label_source="runtime_self_rank"), *valid_rows[1:]]
    with pytest.raises(ValueError, match="disallowed label_source"):
        validate_disjoint_partitions(bad_label)

    leaked = [valid_rows[0], dict(valid_rows[1], group_id="projA"), valid_rows[2]]
    with pytest.raises(ValueError, match="partition leakage"):
        validate_disjoint_partitions(leaked)


def test_non_destructive_shadow_reindex_bge_384d_to_nomic_256d(tmp_path: Path):
    from contextlib import closing
    import math
    import struct
    from local_ai_hub.nomic_contract import build_embedding_space_migration_plan

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "billing.py").write_text(
        "def compute_invoice_total(items: list[float], tax_rate: float) -> float:\n"
        "    return sum(items) * (1.0 + tax_rate)\n",
        encoding="utf-8",
    )
    (repo / "runbook.md").write_text(
        "# Billing Runbook\n\n## Invoice Recovery\n\nReplay failed invoices from SQLite checkpoint.\n",
        encoding="utf-8",
    )
    state_dir = tmp_path / "state"

    def _make_store(model: str, dim: int, space_id: str) -> RAGStore:
        cfg = {
            "server": {"state_dir": str(state_dir)},
            "models": {"embedding": model, "embedding_dimension": dim},
            "rag": {"extensions": [".py", ".md"], "hybrid_candidates": 32},
            "features": {"rag": True},
        }

        class _Svc:
            def embed(self, texts: list[str], *, query: bool = False, **_kw: object) -> dict:
                vecs = [truncate_and_normalize_vector(_deterministic_vec(t, 768), dim) for t in texts]
                return {
                    "success": True,
                    "embeddings": vecs,
                    "embedding_space_id": space_id,
                    "dimension": dim,
                    "model": model,
                    "backend": "fixture",
                    "device": "cpu",
                    "model_digest": ("b" if dim == 384 else "a") * 64,
                }

            embeddings = SimpleNamespace(
                embedding_space_id=lambda *_a, **_k: space_id,
                _configured_embedding_dimension=lambda: dim,
            )

        store = RAGStore(cfg, _Svc())
        store._embedding_retrieval_route = lambda operation, *, language=None: {
            "operation": operation,
            "language": language,
            "model": model,
            "backend": "fixture",
            "device": "cpu",
            "model_digest": ("b" if dim == 384 else "a") * 64,
        }
        return store

    legacy_store = _make_store("Harfusha/local-ai-hub-bge-small-en-v1-5-code", 384, "legacy-bge-384-v1")
    legacy_ws = legacy_store.workspace_id(str(repo))
    assert legacy_store.index(str(repo), workspace=legacy_ws)["success"] is True

    with closing(legacy_store._connect()) as con:
        old_count = con.execute("SELECT COUNT(*) FROM chunks WHERE workspace=?", (legacy_ws,)).fetchone()[0]
    assert old_count >= 2

    plan = build_embedding_space_migration_plan(
        workspace=legacy_ws,
        old_embedding_space="legacy-bge-384-v1",
        new_embedding_space="nomic-v2-moe-256-v1",
        old_dimension=384,
        new_dimension=256,
        old_vector_count=old_count,
    )
    assert plan.requires_reindex is True
    assert plan.strategy == "shadow_build_then_atomic_swap"
    assert plan.preserve_existing_until_swapped is True
    assert "embedding_space_changed" in plan.reasons
    assert "embedding_dimension_changed" in plan.reasons
    shadow_ws = plan.shadow_workspace
    assert shadow_ws != legacy_ws

    nomic_store = _make_store(NOMIC_V2_MOE_MODEL, 256, "nomic-v2-moe-256-v1")
    assert nomic_store.index(str(repo), workspace=shadow_ws)["success"] is True

    # Legacy 384d workspace remains readable and intact during shadow migration.
    legacy_res = legacy_store.search("compute_invoice_total", workspace=legacy_ws, top_k=3)
    assert legacy_res["success"] is True and legacy_res["results"][0]["path"] == "billing.py"

    # Shadow 256d Nomic workspace serves normalized 256d hybrid results without reranker fields.
    shadow_res = nomic_store.search("compute_invoice_total tax_rate", workspace=shadow_ws, top_k=3)
    assert shadow_res["success"] is True and shadow_res["results"][0]["path"] == "billing.py"
    assert "reranked" not in shadow_res
    assert "hybrid_score" in shadow_res["results"][0]

    # Verify stored shadow vectors are 256d unit vectors while legacy stays 384d.
    with closing(nomic_store._connect()) as con:
        leg_emb, leg_space = con.execute(
            "SELECT embedding, embedding_space FROM chunks WHERE workspace=? LIMIT 1", (legacy_ws,)
        ).fetchone()
        shd_emb, shd_space = con.execute(
            "SELECT embedding, embedding_space FROM chunks WHERE workspace=? LIMIT 1", (shadow_ws,)
        ).fetchone()
    leg_bytes = bytes(leg_emb)
    shd_bytes = bytes(shd_emb)
    assert leg_space == "legacy-bge-384-v1" and len(leg_bytes) // 4 == 384
    assert shd_space == "nomic-v2-moe-256-v1" and len(shd_bytes) // 4 == 256
    shd_vec = struct.unpack(f"<{len(shd_bytes) // 4}f", shd_bytes)
    assert abs(math.sqrt(sum(v * v for v in shd_vec)) - 1.0) < 1e-4
