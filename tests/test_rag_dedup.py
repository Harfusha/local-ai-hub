from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

from local_ai_hub.rag import RAGStore, _simhash, _fragment_hash
from local_ai_hub.rag_index import _simhash_band_keys
from local_ai_hub.rag_chunking import _simhash_shingle_hash


def test_simhash_bands_cover_all_near_matches_within_threshold():
    base = 0x9E3779B97F4A7C15
    for threshold in (0, 1, 3, 7):
        base_bands = set(_simhash_band_keys(base, threshold))
        for distance in range(threshold + 1):
            flipped_bits = sum(1 << ((index * 11) % 64) for index in range(distance))
            nearby = base ^ flipped_bits
            assert base_bands.intersection(_simhash_band_keys(nearby, threshold))
    assert _simhash_band_keys(base, 64) == ()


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


def test_rag_index_skips_near_duplicate_chunks(tmp_path: Path):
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
    assert res["near_duplicates_skipped"] >= 1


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
