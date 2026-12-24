from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from local_ai_hub.rag import RAGStore, _simhash, _fragment_hash
from local_ai_hub.rag_chunking import _simhash_shingle_hash


def test_simhash_vectorized_path_matches_python_reference(monkeypatch):
    from local_ai_hub import native_kernels

    numpy = pytest.importorskip("numpy")
    unpackbits = numpy.unpackbits
    vectorized_calls = 0

    def track_unpackbits(*args, **kwargs):
        nonlocal vectorized_calls
        vectorized_calls += 1
        return unpackbits(*args, **kwargs)

    monkeypatch.setattr(native_kernels, "is_native_enabled", lambda: False)
    monkeypatch.setattr(numpy, "unpackbits", track_unpackbits)
    text = "The quick brown fox jumps over the lazy dog. " * 80
    clean = re.sub(r"\s+", " ", text.lower().strip())
    shingles = [clean[index : index + 4] for index in range(len(clean) - 3)]
    votes = [-len(shingles)] * 64
    for shingle in shingles:
        value = _simhash_shingle_hash(shingle)
        while value:
            bit = value & -value
            votes[bit.bit_length() - 1] += 2
            value ^= bit
    expected = sum(1 << bit for bit, vote in enumerate(votes) if vote > 0)
    assert _simhash(text) == expected
    assert vectorized_calls == 1


class _Services:
    def __init__(self) -> None:
        self.embedded: list[str] = []
        self.route: dict[str, object] = {}

    def embed(self, texts, **_kwargs):
        batch = list(texts)
        self.embedded.extend(batch)
        return {"success": True, "embeddings": [[1.0, 0.0] for _ in batch], **self.route}


class _Reranker:
    pass


def test_simhash_near_duplicate_vs_distinct():
    text1 = (
        "def compute_payroll(employee_id, hours, rate):\n"
        "    base_pay = hours * rate\n"
        "    tax = base_pay * 0.2\n"
        "    net = base_pay - tax\n"
        "    return {'employee': employee_id, 'net': net}\n"
    )
    # text2 is 95% identical to text1 with one comment added
    text2 = (
        "def compute_payroll(employee_id, hours, rate):\n"
        "    # calculate base pay\n"
        "    base_pay = hours * rate\n"
        "    tax = base_pay * 0.2\n"
        "    net = base_pay - tax\n"
        "    return {'employee': employee_id, 'net': net}\n"
    )
    # text3 is completely distinct
    text3 = (
        "class NetworkProtocolHandler:\n"
        "    def send_handshake(self, socket):\n"
        "        payload = b'\\x01\\x02\\x03\\x04'\n"
        "        socket.write(payload)\n"
    )

    fp1 = _simhash(text1)
    fp2 = _simhash(text2)
    fp3 = _simhash(text3)
    dist = (fp1 ^ fp2).bit_count()
    assert dist <= 4, f"expected near-duplicate dist <= 4, got {dist}"
    assert (fp1 ^ fp3).bit_count() > 10


def test_simhash_matches_bitwise_reference():
    for text in ("", "abc", "The quick brown fox " * 20):
        clean = re.sub(r"\s+", " ", text.lower().strip())
        shingles = [clean] if 0 < len(clean) < 4 else [clean[i : i + 4] for i in range(len(clean) - 3)]
        votes = [0] * 64
        for shingle in shingles:
            digest = hashlib.md5(shingle.encode("utf-8"), usedforsecurity=False).hexdigest()
            value = int(digest[:16], 16)
            for bit in range(64):
                votes[bit] += 1 if (value >> bit) & 1 else -1
        expected = sum(1 << bit for bit, vote in enumerate(votes) if vote > 0) if shingles else 0
        assert _simhash(text) == expected


def test_rag_index_preserves_all_occurrences_and_reuses_identical_embeddings(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()

    # Create a source file where chunker produces multiple chunks, one of which is near duplicate
    chunk1 = (
        "def calculate_total_balance(account_number, transactions):\n"
        "    total = 0\n"
        "    for tx in transactions:\n"
        "        total += tx.amount\n"
        "    return total\n"
    ) * 4

    chunk2 = (
        "def calculate_total_balance(account_number, transactions):\n"
        "    # debug log for audit trail\n"
        "    total = 0\n"
        "    for tx in transactions:\n"
        "        total += tx.amount\n"
        "    return total\n"
    ) * 4

    distinct_chunk = (
        "def verify_rsa_signature(pub_key, data, signature):\n"
        "    return cryptography.verify(pub_key, data, signature)\n"
    ) * 4

    content = f"{chunk1}\n\n{chunk2}\n\n{distinct_chunk}"
    (root / "module.py").write_text(content, encoding="utf-8")

    services = _Services()
    store = RAGStore(
        {
            "server": {"state_dir": str(tmp_path / "state")},
            "models": {},
            "cpu_retrieval": {},
            "workspace_cache": {},
            "rag": {
                "extensions": [".py"],
                "ignore_dirs": [],
                "chunk_chars": 200,
                "chunk_overlap_chars": 0,
                "dedup_near_duplicates": True,
                "near_duplicate_max_hamming": 3,
            },
            "resilience": {"singleflight_wait_timeout_seconds": 2},
        },
        services,
        _Reranker(),
    )
    route = store._embedding_retrieval_route("document", language="und")
    assert route is not None
    services.route = {
        key: route.get(key)
        for key in ("model", "backend", "device", "model_digest", "model_revision")
    }

    res = store.index(str(root))
    assert res["success"] is True
    # All source occurrences remain addressable even when text repeats; the
    # exact-content embedding cache computes a vector only once per hash/space.
    from contextlib import closing
    expected = store._chunks(content, path="module.py")
    with closing(store._connect()) as con:
        rows = con.execute("SELECT chunk_no,text FROM chunks WHERE path='module.py' ORDER BY chunk_no").fetchall()
    assert [(int(row[0]), str(row[1])) for row in rows] == list(enumerate(expected))
    assert len(set(expected)) < len(expected)
    assert len(services.embedded) == len(set(expected))
    assert res["near_duplicates_skipped"] == 0


def test_iter_files_uses_scandir_and_prunes_ignored_directories(tmp_path: Path, monkeypatch):
    from local_ai_hub import rag as rag_module

    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / ".git" / "objects").mkdir(parents=True)
    (root / "build").mkdir()
    (root / "src" / "main.py").write_text("x = 1\n", encoding="utf-8")
    (root / ".git" / "objects" / "secret.py").write_text("x = 2\n", encoding="utf-8")
    (root / "build" / "generated.py").write_text("x = 3\n", encoding="utf-8")

    def fail_os_walk(*_args, **_kwargs):
        raise AssertionError("RAG traversal must use os.scandir")

    monkeypatch.setattr(rag_module.os, "walk", fail_os_walk)
    store = RAGStore.__new__(RAGStore)
    store.config = {"rag": {"extensions": [".py"], "ignore_dirs": [".git", "build"]}}

    assert [p.relative_to(root).as_posix() for p in store._iter_files(root)] == ["src/main.py"]


def test_full_and_incremental_index_preserve_answer_bearing_near_duplicate_tail(tmp_path):
    from types import SimpleNamespace
    from contextlib import closing

    class Tokenizer:
        def encode(self, text, *, text_pair=None, add_special_tokens=True, truncation=False):
            assert truncation is False
            # Dense synthetic token budget mimics a 512-token embedding limit
            # without a model; actual E5 tokenizer parity verified separately.
            return list(range(len(re.findall(r"\w+|[^\w\s]", text)) + 2))
        def __call__(self, texts, **kwargs):
            return {"input_ids": [self.encode(text, add_special_tokens=True, truncation=False) for text in texts]}

    root = tmp_path / "project"
    root.mkdir()
    sources = {
        "current_dispatch.py": "def configure_dispatch():\n" + "    # telemetry route marker status ...\n" * 90 + "    return 17 if current_revision == 3 else 0\n",
        "billing_current.py": "def approved_credit(active, limit, used):\n" + "    # audit credit approval ledger state ...\n" * 90 + "    return active and limit > 0 and used < limit\n",
    }
    markers = {"current_dispatch.py": "return 17 if current_revision == 3 else 0", "billing_current.py": "return active and limit > 0 and used < limit"}
    for path, text in sources.items():
        (root / path).write_bytes(text.encode("utf-8"))
    for incremental in (False, True):
        services = _Services()
        model_name = "intfloat/multilingual-e5-small"
        revision = "614241f622f53c4eeff9890bdc4f31cfecc418b3"
        services.embeddings = SimpleNamespace(_model=SimpleNamespace(tokenizer=Tokenizer(), max_seq_length=512),
                                              _loaded_model_name=model_name, _embedding_prompt=lambda _: "passage: ")
        store = RAGStore({"server": {"state_dir": str(tmp_path / str(incremental))},
                          "models": {"embedding": model_name, "embedding_revision": revision, "embedding_backend": "openvino", "embedding_device": "NPU"},
                          "rag": {"extensions": [".py"], "dedup_near_duplicates": True}}, services)
        route = store._embedding_retrieval_route("document", language="en")
        services.route = {key: route.get(key) for key in ("model", "backend", "device", "model_digest", "model_revision")}
        workspace = store.workspace_id(str(root))
        expected = {}
        for path, text in sources.items():
            parts = store._embedding_safe_chunks(store._chunks(text, path=path), route)
            assert len(parts) == 2 and "".join(parts) == text
            assert (_simhash(parts[0]) ^ _simhash(parts[1])).bit_count() <= 4
            assert markers[path] not in parts[0] and markers[path] in parts[1]
            expected[path] = parts
        kwargs = {"workspace": workspace, "document_languages": {path: "en" for path in sources}}
        result = (store.index_paths_step(str(root), paths=list(sources), **kwargs) if incremental
                  else store.index(str(root), **kwargs))
        assert result["success"] is True, result
        with closing(store._connect()) as con:
            for path, parts in expected.items():
                rows = con.execute("SELECT chunk_no,text FROM chunks WHERE workspace=? AND path=? ORDER BY chunk_no", (workspace, path)).fetchall()
                assert [(int(row[0]), str(row[1])) for row in rows] == list(enumerate(parts))
