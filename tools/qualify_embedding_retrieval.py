"""Run a candidate-only embedding retrieval benchmark on a local snapshot.

Model and per-call limits are cooperative; synchronous inference cannot be forcibly interrupted.
No model is downloaded and no qualification receipt or active route is created.
The operator supplies the labelled corpus and attests that it is held out.

Dataset JSON shape: {"schema":"embedding_retrieval_dataset.v1",
"held_out":true,"operator_id":"...","documents":[{"document_id":"...",
"text":"...","language":"en"}],"cases":[{"case_id":"...","text":"...",
"language":"en","relevant_document_ids":["..."]}]}.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import tempfile
import time
from pathlib import Path
from typing import Any

MAX_DATASET_BYTES = 50_000_000
MAX_CASES = 100
MAX_DOCUMENTS = 500
MAX_TEXT_BYTES = 16_384
MAX_SNAPSHOT_FILES = 20_000
MAX_SNAPSHOT_DIRECTORIES = 4_096
MAX_SNAPSHOT_BYTES = 2 * 1024 * 1024 * 1024
MAX_BENCHMARK_SECONDS = 600.0
SOURCE_FILE = Path(__file__).resolve().parents[1] / "src" / "local_ai_hub" / "embeddings.py"


def _read_dataset(path: Path) -> tuple[dict[str, Any], str]:
    with path.open("rb") as stream:
        raw = stream.read(MAX_DATASET_BYTES + 1)
    if len(raw) > MAX_DATASET_BYTES:
        raise ValueError(f"dataset exceeds {MAX_DATASET_BYTES} bytes")
    dataset = json.loads(raw)
    if not isinstance(dataset, dict) or dataset.get("schema") != "embedding_retrieval_dataset.v1":
        raise ValueError("dataset must use embedding_retrieval_dataset.v1")
    if dataset.get("held_out") is not True or not isinstance(dataset.get("operator_id"), str) or not dataset["operator_id"].strip():
        raise ValueError("dataset requires operator attestation and a non-empty operator_id")
    documents, cases = dataset.get("documents"), dataset.get("cases")
    if not isinstance(documents, list) or not 1 <= len(documents) <= MAX_DOCUMENTS:
        raise ValueError(f"dataset must contain 1..{MAX_DOCUMENTS} documents")
    if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
        raise ValueError(f"dataset must contain 1..{MAX_CASES} cases")
    document_ids: set[str] = set()
    for row in documents:
        if (not isinstance(row, dict) or not isinstance(row.get("document_id"), str)
                or not row["document_id"].strip() or row["document_id"] in document_ids
                or not isinstance(row.get("text"), str) or not row["text"].strip()
                or len(row["text"].encode("utf-8")) > MAX_TEXT_BYTES
                or not isinstance(row.get("language"), str) or not row["language"].strip()):
            raise ValueError("each document needs a unique id, bounded text, and language")
        document_ids.add(row["document_id"])
    case_ids: set[str] = set()
    for row in cases:
        relevant = row.get("relevant_document_ids") if isinstance(row, dict) else None
        if (not isinstance(row, dict) or not isinstance(row.get("case_id"), str)
                or not row["case_id"].strip() or row["case_id"] in case_ids
                or not isinstance(row.get("text"), str) or not row["text"].strip()
                or len(row["text"].encode("utf-8")) > MAX_TEXT_BYTES
                or not isinstance(row.get("language"), str) or not row["language"].strip()
                or not isinstance(relevant, list) or not relevant
                or any(not isinstance(item, str) or not item.strip() or item not in document_ids for item in relevant)
                or len(set(relevant)) != len(relevant)):
            raise ValueError("each case needs a unique id, bounded text, language, and labelled documents")
        case_ids.add(row["case_id"])
    return dataset, hashlib.sha256(raw).hexdigest()


def _local_snapshot(root: Path) -> Path:
    if os.name != "nt":
        raise ValueError("qualified immutable embedding snapshots require Windows file-sharing enforcement")
    if not root.is_absolute() or str(root).startswith(("\\\\", "//")):
        raise ValueError("snapshot must be an absolute local path, not UNC or network")
    if not root.drive:
        raise ValueError("snapshot must be on a local fixed drive")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetDriveTypeW.restype = wintypes.UINT
    if kernel32.GetDriveTypeW(root.drive + "\\") != 3:
        raise ValueError("snapshot must be on a local fixed drive")
    if root.is_symlink():
        raise ValueError("model snapshot root cannot be a symlink")
    return root.resolve(strict=True)


def _snapshot_digest(root: Path) -> str:
    """Match the tree framing used by local_ai_hub.embeddings._pin_windows_snapshot."""
    root = _local_snapshot(root)
    if not root.is_dir():
        raise ValueError("model snapshot must be a local directory")
    files: list[Path] = []
    directories, total_bytes = 1, 0
    for current, dirs, names in os.walk(root, followlinks=False):
        current_path = Path(current)
        dirs.sort()
        names.sort()
        for name in dirs:
            directories += 1
            if (current_path / name).is_symlink() or directories > MAX_SNAPSHOT_DIRECTORIES:
                raise ValueError("snapshot contains a symlink or exceeds its directory limit")
        for name in names:
            path = current_path / name
            if path.is_symlink():
                raise ValueError("snapshot contains a symlink")
            files.append(path)
            total_bytes += path.stat().st_size
            if len(files) > MAX_SNAPSHOT_FILES or total_bytes > MAX_SNAPSHOT_BYTES:
                raise ValueError("snapshot exceeds its file or byte limit")
    digest = hashlib.sha256()
    deadline = time.monotonic() + 30.0
    for path in sorted(files, key=lambda item: item.relative_to(root).as_posix()):
        if time.monotonic() >= deadline:
            raise ValueError("snapshot hashing exceeded its 30 second limit")
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(len(relative).to_bytes(4, "big"))
        digest.update(relative)
        digest.update(path.stat().st_size.to_bytes(8, "big"))
        with path.open("rb") as stream:
            while chunk := stream.read(1024 * 1024):
                if time.monotonic() >= deadline:
                    raise ValueError("snapshot hashing exceeded its 30 second limit")
                digest.update(chunk)
    return digest.hexdigest()


def _host_fingerprint() -> str:
    from local_ai_hub.host_identity import host_fingerprint

    value = host_fingerprint()
    if not value:
        raise ValueError("host fingerprint is unavailable")
    return value


def _peak_working_set_bytes() -> int | None:
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                        ("PrivateUsage", ctypes.c_size_t)]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        psapi, kernel32 = ctypes.WinDLL("Psapi.dll", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb):
            value = int(counters.PeakWorkingSetSize)
            return value if value > 0 else None
        return None
    try:
        import resource

        value = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        value = value if platform.system() == "Darwin" else value * 1024
        return value if value > 0 else None
    except (ImportError, OSError, ValueError):
        return None


def _p95(values: list[float]) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * 0.95) - 1)]


def _retrieval_metrics(cases: list[dict[str, Any]], ranked: dict[str, list[str]]) -> dict[str, float]:
    sums = {name: 0.0 for name in ("recall_at_5", "recall_at_10", "mrr", "ndcg_at_10")}
    for case in cases:
        relevant = set(case["relevant_document_ids"])
        ranks = {item: index for index, item in enumerate(ranked[case["case_id"]], 1)}
        hits = sorted(ranks[item] for item in relevant if item in ranks)
        dcg = sum(1 / math.log2(rank + 1) for rank in hits if rank <= 10)
        ideal = sum(1 / math.log2(rank + 1) for rank in range(1, min(len(relevant), 10) + 1))
        sums["recall_at_5"] += sum(rank <= 5 for rank in hits) / len(relevant)
        sums["recall_at_10"] += sum(rank <= 10 for rank in hits) / len(relevant)
        sums["mrr"] += 1 / hits[0] if hits else 0.0
        sums["ndcg_at_10"] += dcg / ideal if ideal else 0.0
    return {name: value / len(cases) for name, value in sums.items()}


def _metrics_by_language(cases: list[dict[str, Any]], ranked: dict[str, list[str]]) -> dict[str, dict[str, float]]:
    languages = sorted({case["language"] for case in cases})
    return {language: _retrieval_metrics([case for case in cases if case["language"] == language], ranked)
            for language in languages}


def _runtime_versions(backend: str) -> dict[str, str]:
    packages = ("sentence-transformers", "torch") if backend == "sentence-transformers" else ("openvino",)
    try:
        return {package: importlib.metadata.version(package) for package in packages}
    except importlib.metadata.PackageNotFoundError as exc:
        raise ValueError(f"required local runtime package is not installed: {exc.name}") from exc


def run_candidate_benchmark(dataset_path: Path, *, snapshot: Path,
                            latency_budget_ms: float, memory_budget_bytes: int) -> dict[str, Any]:
    dataset, dataset_sha256 = _read_dataset(dataset_path)
    if any(os.environ.get(key) != "1" for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")):
        raise ValueError("run through the CLI so model loading is forced offline")
    snapshot_digest = _snapshot_digest(snapshot)
    if latency_budget_ms <= 0 or not math.isfinite(latency_budget_ms):
        raise ValueError("latency budget must be positive and finite")
    if type(memory_budget_bytes) is not int or memory_budget_bytes <= 0:
        raise ValueError("memory budget must be a positive byte count")
    docs, cases = dataset["documents"], dataset["cases"]
    source_digest = hashlib.sha256(SOURCE_FILE.read_bytes()).hexdigest()
    benchmark_started = time.perf_counter()
    deadline = benchmark_started + MAX_BENCHMARK_SECONDS
    languages = sorted({row["language"] for row in docs + cases})
    # CPU-only avoids taking a shared GPU reservation or bypassing the Hub's GPU fence.
    config = {
        "models": {"embedding": str(snapshot.resolve()), "embedding_backend": "sentence-transformers",
                   "embedding_device": "cpu", "embedding_sha256": snapshot_digest},
        "features": {"rag": True}, "cpu_retrieval": {"embedding_trust_remote_code": False},
        "cache": {"embeddings": False},
    }
    model = None
    try:
        from local_ai_hub.embeddings import EmbeddingModel

        with tempfile.TemporaryDirectory(prefix="lah-embedding-candidate-") as state_dir:
            config["server"] = {"state_dir": state_dir}
            model = EmbeddingModel(config)
            started = time.perf_counter()
            if time.monotonic() >= deadline:
                raise ValueError("benchmark exceeded its 10 minute limit")
            documents = model.encode_qualified([row["text"] for row in docs],
                                               expected_model_digest=snapshot_digest, query=False,
                                               wait_timeout_seconds=min(30.0, deadline - time.monotonic()))
            document_latency_ms = (time.perf_counter() - started) * 1000
            if (documents.get("success") is not True or documents.get("model_digest") != snapshot_digest
                    or documents.get("backend") != "sentence-transformers" or documents.get("device") != "cpu"
                    or documents.get("degraded") is True):
                raise ValueError("document embedding did not use the exact local snapshot on CPU")
            space_id = documents.get("embedding_space_id")
            if not isinstance(space_id, str) or not space_id:
                raise ValueError("document embedding space identity is unavailable")
            doc_vectors = documents.get("embeddings")
            if not isinstance(doc_vectors, list) or len(doc_vectors) != len(docs):
                raise ValueError("document embedding result is incomplete")
            ranked: dict[str, list[str]] = {}
            query_latencies: list[float] = []
            for case in cases:
                if time.monotonic() >= deadline:
                    raise ValueError("benchmark exceeded its 10 minute limit")
                started = time.perf_counter()
                result = model.encode_qualified([case["text"]], expected_model_digest=snapshot_digest,
                                                query=True, wait_timeout_seconds=min(30.0, deadline - time.monotonic()))
                if (result.get("success") is not True or result.get("model_digest") != snapshot_digest
                        or result.get("backend") != "sentence-transformers" or result.get("device") != "cpu"
                        or result.get("degraded") is True or result.get("embedding_space_id") != space_id):
                    raise ValueError(f"query embedding failed exact snapshot/CPU checks for {case['case_id']}")
                vector = result.get("embeddings", [None])[0]
                if not isinstance(vector, list) or not vector:
                    raise ValueError("query embedding result is empty")
                scored = []
                for doc, candidate in zip(docs, doc_vectors, strict=True):
                    if not isinstance(candidate, list) or len(candidate) != len(vector):
                        raise ValueError("query and document embedding dimensions differ")
                    dot = sum(float(a) * float(b) for a, b in zip(vector, candidate, strict=True))
                    norm_q = math.sqrt(sum(float(value) ** 2 for value in vector))
                    norm_d = math.sqrt(sum(float(value) ** 2 for value in candidate))
                    score = dot / (norm_q * norm_d) if norm_q and norm_d else float("-inf")
                    if not math.isfinite(score):
                        raise ValueError("embedding output contains invalid values")
                    scored.append((score, doc["document_id"]))
                ranked[case["case_id"]] = [doc_id for _, doc_id in sorted(scored, key=lambda item: (-item[0], item[1]))]
                query_latencies.append((time.perf_counter() - started) * 1000)
            measured_peak = _peak_working_set_bytes()
            if measured_peak is None:
                raise ValueError("operating system peak working-set measurement is unavailable")
            runtime = {"backend": "sentence-transformers", "device": "cpu",
                       "python": platform.python_version(),
                       "packages": _runtime_versions("sentence-transformers")}
            if hashlib.sha256(SOURCE_FILE.read_bytes()).hexdigest() != source_digest:
                raise ValueError("embeddings.py changed during the benchmark")
            return {
                "schema": "embedding_retrieval_candidate_report.v1", "candidate_status": "candidate_only",
                "qualification_receipt_issued": False, "activation_allowed": False,
                "dataset": {"sha256": dataset_sha256,
                            "operator_id": dataset["operator_id"], "held_out_claimed_by_operator": True,
                            "case_count": len(cases), "document_count": len(docs), "languages": languages},
                "source": {"path": "src/local_ai_hub/embeddings.py", "sha256": source_digest},
                "model": {"name": snapshot.name, "tree_sha256": snapshot_digest,
                          "embedding_space_id": space_id, "digest_matched_by_embedding_runtime": True},
                "host_fingerprint": _host_fingerprint(), "runtime": runtime,
                "purpose": ["embedding_retrieval.query.v1", "embedding_retrieval.document.v1"],
                "ranked_document_ids": ranked,
                "retrieval_metrics": _retrieval_metrics(cases, ranked),
                "retrieval_metrics_by_query_language": _metrics_by_language(cases, ranked),
                "measurements": {"source": "measured_in_this_process",
                                 "document_embedding_load_and_encode_ms": document_latency_ms,
                                 "total_runtime_ms": (time.perf_counter() - benchmark_started) * 1000,
                                 "query_embedding_plus_bruteforce_p95_ms": _p95(query_latencies),
                                 "query_samples": len(query_latencies), "peak_working_set_bytes": measured_peak,
                                 "latency_budget_ms": latency_budget_ms, "memory_budget_bytes": memory_budget_bytes,
                                 "over_latency_budget": _p95(query_latencies) > latency_budget_ms,
                                 "over_memory_budget": measured_peak > memory_budget_bytes,
                                 "p95_method": "nearest_rank",
                                 "p95_interpretation": "descriptive only; small sample counts are not stable",
                                 "deadline_limit_seconds": MAX_BENCHMARK_SECONDS,
                                 "deadline_mode": "cooperative; checked between and after synchronous calls; a blocked call cannot be interrupted"},
                "qualification_limit": "Candidate evidence only; held-out status and labels are operator attestations, not independently established.",
            }
    finally:
        if model is not None and model.release() is not True:
            raise RuntimeError("candidate embedder cleanup was not confirmed")


def _write_report(path: Path, report: dict[str, Any]) -> None:
    data = json.dumps(report, indent=2, sort_keys=True) + "\n"
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=f".{path.name}.", suffix=".tmp", delete=False) as stream:
            temp_path = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temp_path, path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, required=True, help="Operator-supplied held-out labelled corpus JSON")
    parser.add_argument("--snapshot", type=Path, required=True, help="Existing local model snapshot directory; downloads are disabled")
    parser.add_argument("--latency-budget-ms", type=float, required=True)
    parser.add_argument("--memory-budget-bytes", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        old_offline = {key: os.environ.get(key) for key in ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")}
        try:
            os.environ["HF_HUB_OFFLINE"] = os.environ["TRANSFORMERS_OFFLINE"] = "1"
            report = run_candidate_benchmark(args.dataset, snapshot=args.snapshot,
                                             latency_budget_ms=args.latency_budget_ms,
                                             memory_budget_bytes=args.memory_budget_bytes)
        finally:
            for key, value in old_offline.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        _write_report(args.output, report)
    except (OSError, ValueError, TypeError, RuntimeError, json.JSONDecodeError) as exc:
        parser.exit(1, f"Candidate report not created: {exc}\n")
    print(json.dumps({"candidate_report": str(args.output), "qualification_receipt_issued": False}))


if __name__ == "__main__":
    main()
