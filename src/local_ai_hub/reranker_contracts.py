"""Exact local tokenizer and opt-in RAG passage-window contract."""
from __future__ import annotations

import hashlib
import math
import stat
from itertools import islice
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

BGE_RERANKER = "BAAI/bge-reranker-v2-m3"
BGE_REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"
BGE_WEIGHT_SHA256 = "d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286"
_BGE_WEIGHT_BYTES = 2_271_071_852
WINDOW_PROTOCOL = "exact-pair-windows-v1"
_HASHES = {
    "config.json": "13dcd6c31d9fec9d1d8e158702072f62d7fa7d312a64b9fe057bec9a08cfe41a",
    "tokenizer.json": "69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15",
    "tokenizer_config.json": "7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4",
    "sentencepiece.bpe.model": "cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865",
    "special_tokens_map.json": "8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835",
}
_LOCK = threading.Lock()


def local_bge_weight_bytes() -> int | None:
    """Advisory shared-capacity estimate for the exact stock pin; not verification.

    The physical owner still hashes the configured weights before model load.
    Recheck metadata on every estimate, without streaming 2.27 GB per request.
    """
    from .reparse_points import _is_symlink_or_reparse_point

    try:
        from huggingface_hub import snapshot_download

        snapshot = Path(snapshot_download(repo_id=BGE_RERANKER, revision=BGE_REVISION, local_files_only=True))
        repo = snapshot.parent.parent
        if (snapshot.name != BGE_REVISION or snapshot.parent.name != "snapshots"
                or repo.name != "models--BAAI--bge-reranker-v2-m3"
                or any(not item.is_dir() or _is_symlink_or_reparse_point(item)
                       for item in (repo, snapshot.parent, snapshot))):
            return None
        repository = repo.resolve(strict=True)
        root = snapshot.resolve(strict=True)
        if root != repository / "snapshots" / BGE_REVISION:
            return None
        entries = list(islice(root.iterdir(), 33))
        if (len(entries) > 32 or any(item.name != "model.safetensors"
                and item.suffix.lower() in {".safetensors", ".bin", ".pt", ".pth"} for item in entries)):
            return None
        source = root / "model.safetensors"
        weight = source
        if weight.is_symlink():
            # Only the standard, content-addressed HF blob link is unambiguous.
            # Never follow a junction, arbitrary filename, or out-of-repo target.
            blobs = repository / "blobs"
            if _is_symlink_or_reparse_point(blobs):
                return None
            target = weight.resolve(strict=True)
            if target != blobs / BGE_WEIGHT_SHA256:
                return None
            weight = target
        if _is_symlink_or_reparse_point(weight):
            return None
        info = weight.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size != _BGE_WEIGHT_BYTES:
            return None
        # A concurrent replacement must not turn a verified estimate into a
        # smaller, unrelated file. No digest/loaded-model claim is made here.
        current = weight.lstat()
        if (source.resolve(strict=True) != weight or _is_symlink_or_reparse_point(weight)
                or (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (
                    current.st_dev, current.st_ino, current.st_size, current.st_mtime_ns)):
            return None
        return _BGE_WEIGHT_BYTES
    except (ImportError, OSError, RuntimeError, TypeError, ValueError):
        return None


@lru_cache(maxsize=1)
def _cached_tokenizer() -> Any:
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer

    snapshot = Path(snapshot_download(repo_id=BGE_RERANKER, revision=BGE_REVISION, local_files_only=True))
    if snapshot.name != BGE_REVISION:
        raise ValueError("unexpected reranker tokenizer snapshot")
    for name, expected in _HASHES.items():
        with (snapshot / name).open("rb") as handle:
            if hashlib.file_digest(handle, "sha256").hexdigest() != expected:
                raise ValueError("reranker tokenizer artifact mismatch")
    return AutoTokenizer.from_pretrained(snapshot, local_files_only=True, trust_remote_code=False)


def local_bge_reranker_tokenizer() -> Any:
    with _LOCK:
        return _cached_tokenizer()


class WindowPlanError(ValueError):
    pass


def plan_windows(tokenizer: Any, query: str, documents: list[str], maximum: int, *, deadline: float | None = None, cancel_event: Any = None) -> list[tuple[int, int, int]]:
    """Cover every original passage; widths count the complete native pair."""
    def fits(text: str) -> bool:
        if (deadline is not None and time.perf_counter() >= deadline) or (cancel_event is not None and cancel_event.is_set()):
            raise WindowPlanError("window planning deadline or cancellation")
        return len(tokenizer.encode(query, text_pair=text, add_special_tokens=True, truncation=False)) <= maximum

    if not fits(""):
        raise WindowPlanError("query exceeds reranker input")
    # The public reranker admission caps requests at 64 candidates. Do not
    # exceed that existing physical bound when expanding internal RAG results.
    cap = min(64, 4 * len(documents))
    windows: list[tuple[int, int, int]] = []
    for index, text in enumerate(documents):
        start = 0
        count = 0
        while True:
            if count >= 4 or len(windows) >= cap:
                raise WindowPlanError("full passage coverage exceeds window budget")
            end = len(text)
            if not fits(text[start:end]):
                # Find a fitting source slice, then independently verify the
                # final pair. Token merges may make length non-monotonic.
                lo, hi = start + 1, end - 1
                end = start
                while lo <= hi:
                    middle = (lo + hi) // 2
                    if fits(text[start:middle]):
                        end, lo = middle, middle + 1
                    else:
                        hi = middle - 1
                if end <= start:
                    raise WindowPlanError("no fitting source window")
                boundary = max(text.rfind("\n", start, end), text.rfind(" ", start, end))
                if boundary > start + (end - start) * 3 // 4 and fits(text[start:boundary + 1]):
                    end = boundary + 1
            if not fits(text[start:end]):
                raise WindowPlanError("window exceeds reranker input")
            windows.append((index, start, end))
            count += 1
            if end == len(text):
                break
            offsets = tokenizer(text[start:end], add_special_tokens=False, truncation=False,
                                return_offsets_mapping=True)["offset_mapping"]
            overlap_start = offsets[max(0, len(offsets) - 32)][0] if offsets else end - start
            start = max(start + 1, min(end, start + overlap_start))
    return windows


def windowed_rerank(reranker: Any, query: str, documents: list[str], **options: Any) -> dict[str, Any]:
    """One ordinary admitted call; aggregate complete window scores only."""
    try:
        tokenizer = reranker.rag_window_tokenizer()
        if tokenizer is None:
            raise WindowPlanError("unverified reranker tokenizer")
        windows = plan_windows(tokenizer, query, documents, reranker.max_length,
                               deadline=options.get("deadline"), cancel_event=options.get("cancel_event"))
    except (AttributeError, TypeError, ValueError, OSError):
        return {"success": False, "error_code": "reranker_window_coverage_unavailable", "results": []}
    requested_top_k = options.pop("top_k", None)
    rr = reranker.rerank(query, [documents[i][start:end] for i, start, end in windows], top_k=None, **options)
    if not rr.get("success") or any(rr.get(flag) is True for flag in ("outcome_unknown", "cleanup_unconfirmed", "in_progress", "cancelled")):
        return rr
    if not reranker.rag_window_identity_matches():
        return {"success": False, "error_code": "reranker_window_identity_changed", "results": []}
    rows = rr.get("results")
    seen: set[int] = set()
    best: dict[int, tuple[float, int, int]] = {}
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                break
            index, score = row.get("index"), row.get("score")
            if type(index) is not int or index in seen or not 0 <= index < len(windows) or type(score) not in (int, float) or not math.isfinite(score):
                break
            seen.add(index)
            document, start, end = windows[index]
            current = best.get(document)
            if current is None or (float(score), -start) > (current[0], -current[1]):
                best[document] = (float(score), start, end)
    if len(seen) != len(windows) or len(best) != len(documents) or len(rows) != len(windows):
        return {"success": False, "error_code": "reranker_window_scores_incomplete", "results": []}
    ordered = sorted(best.items(), key=lambda item: (-item[1][0], item[0]))
    results = [{"index": i, "score": score, "rerank_window": {"start_char": start, "end_char": end,
                "coordinate_space": "stored_candidate_text", "protocol": WINDOW_PROTOCOL,
                "window_count": sum(window[0] == i for window in windows)}} for i, (score, start, end) in ordered]
    return {**rr, "results": results[:requested_top_k] if requested_top_k is not None else results}
