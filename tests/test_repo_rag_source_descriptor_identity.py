"""Current repository RAG source evidence must bind to the actual read descriptor."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest

from local_ai_hub import service_repo_search as module
from local_ai_hub.scheduler import AffinityScheduler
from test_repo_search_cache_freshness import _service_with_rag_candidates


def _service(root, candidates):
    services = _service_with_rag_candidates(root, candidates)
    # Real foreground admission context, no scheduler worker or model.
    scheduler = AffinityScheduler.__new__(AffinityScheduler)
    scheduler._cond = threading.Condition()
    scheduler._auxiliary_foreground_count = 0
    scheduler._foreground_generation = 0
    scheduler._foreground_preempt_hook = None
    scheduler._foreground_preempting = False
    scheduler._background_gpu_lease = False
    scheduler._last_foreground_activity = 0.
    services.scheduler = scheduler
    return services


def _search(services, root, limit=8):
    result = module._repo_rag_search(services, str(root), "needle", limit)
    assert services.scheduler._auxiliary_foreground_count == 0
    return result


def _candidate(path="source.py", text="needle-old", number=0):
    return {"path": path, "text": text, "chunk_no": number}


def _same_size_replacement(source, new):
    before = source.stat()
    replacement = source.parent / "replacement.tmp"
    replacement.write_bytes(new)
    assert replacement.stat().st_size == before.st_size
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))

    def apply():
        os.replace(replacement, source)
        after = source.stat()
        assert (after.st_mtime_ns, after.st_size) == (before.st_mtime_ns, before.st_size)
        assert after.st_ino != before.st_ino
    return apply


def _observe_read(monkeypatch, source, *, before_open=None, after_close=None, short=False):
    """Instrument both historical Path.open and current descriptor read seams."""
    raw_path_open, raw_os_open, raw_fdopen = Path.open, os.open, os.fdopen
    recorded = []
    opened = []
    selected_fds = set()
    before_calls = after_calls = 0

    def before():
        nonlocal before_calls
        if before_open is not None and not before_calls:
            before_calls += 1
            before_open()

    def after():
        nonlocal after_calls
        if after_close is not None and not after_calls:
            after_calls += 1
            after_close()

    def matches(path):
        return isinstance(path, (str, os.PathLike)) and os.fspath(path) == str(source)

    class Reader:
        def __init__(self, handle):
            self.handle = handle

        def fileno(self):
            return self.handle.fileno()

        def read(self, size):
            data = b"" if short else self.handle.read(size)
            recorded.append((size, len(data)))
            return data

    def path_open(path, mode="r", *args, **kwargs):
        if not matches(path) or mode != "rb":
            return raw_path_open(path, mode, *args, **kwargs)

        @contextmanager
        def observed():
            before()
            with raw_path_open(path, mode, *args, **kwargs) as handle:
                opened.append(1)
                yield Reader(handle)
            after()
        return observed()

    def os_open(path, flags, *args, **kwargs):
        selected = matches(path)
        if selected:
            before()
        fd = raw_os_open(path, flags, *args, **kwargs)
        if selected:
            selected_fds.add(fd)
        return fd

    def fdopen(fd, mode="r", *args, **kwargs):
        if fd not in selected_fds:
            return raw_fdopen(fd, mode, *args, **kwargs)

        @contextmanager
        def observed():
            selected_fds.remove(fd)
            with raw_fdopen(fd, mode, *args, **kwargs) as handle:
                opened.append(1)
                yield Reader(handle)
            after()
        return observed()

    monkeypatch.setattr(Path, "open", path_open)
    monkeypatch.setattr(os, "open", os_open)
    monkeypatch.setattr(os, "fdopen", fdopen)
    return recorded, opened


def test_same_size_mtime_atomic_replace_after_read_is_not_current_evidence(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    apply = _same_size_replacement(source, b"needle-new")
    services = _service(tmp_path, [_candidate()])
    recorded, opened = _observe_read(monkeypatch, source, after_close=apply)
    rows, meta = _search(services, tmp_path)
    assert rows == [] and meta["index_state"] == "stale"
    assert meta["candidate_freshness"] == "partially_verified"
    assert meta["stale_candidate_reasons"]["source_changed_during_read"] == 1
    assert meta["stale_candidate_details"] == [{"path": "source.py", "reason": "source_changed_during_read", "chunk_no": 0}]
    assert meta["source_validation"]["bytes_read"] == 10 and meta["source_validation"]["candidates_checked"] == 0
    assert recorded == [(10, 10)] and len(opened) == 1


@pytest.mark.skipif(os.name != "nt", reason="Windows path and descriptor timestamps")
def test_unchanged_windows_source_with_distinct_creation_and_change_times(tmp_path):
    source = tmp_path / "source.py"
    source.write_bytes(b"prior")
    time.sleep(.02)
    source.write_bytes(b"needle-old")
    rows, meta = _search(_service(tmp_path, [_candidate()]), tmp_path)
    assert [row["path"] for row in rows] == ["source.py"], meta
    assert meta["candidate_freshness"] == "verified_against_current_sources"


@pytest.mark.skipif(os.name != "nt", reason="Windows native change time")
def test_unavailable_change_time_cannot_authorize_cached_source(tmp_path, monkeypatch):
    from local_ai_hub.repo_tools_search_backend import RepoToolsSearchBackendMixin

    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    services = _service(tmp_path, [_candidate(text="missing"), _candidate(number=1)])
    original_match = module._rag_fragment_matches_source

    def lose_observation(fragment, text):
        monkeypatch.setattr(RepoToolsSearchBackendMixin, "_windows_change_time", staticmethod(lambda _: None))
        return original_match(fragment, text)

    monkeypatch.setattr(module, "_rag_fragment_matches_source", lose_observation)
    rows, meta = _search(services, tmp_path)
    assert rows == [], meta
    assert meta["stale_candidate_reasons"]["fragment_mismatch"] == 1
    assert meta["stale_candidate_reasons"]["source_read_failed"] == 1


def test_same_inode_rewrite_with_restored_mtime_detects_observed_change_time(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    before = source.stat()
    raw_open = Path.open

    def rewrite():
        time.sleep(.002)
        with raw_open(source, "wb") as stream:
            stream.write(b"needle-new")
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = source.stat()
        assert (after.st_ino, after.st_size, after.st_mtime_ns) == (before.st_ino, before.st_size, before.st_mtime_ns)
        if os.name != "nt" and after.st_ctime_ns == before.st_ctime_ns:
            pytest.skip("filesystem does not expose a distinct change time for this rewrite")

    services = _service(tmp_path, [_candidate()])
    _observe_read(monkeypatch, source, after_close=rewrite)
    rows, meta = _search(services, tmp_path)
    assert rows == [] and meta["stale_candidate_reasons"]["source_changed_during_read"] == 1


def test_replaced_path_cannot_reuse_decoded_source_after_first_fragment_mismatch(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    replace = _same_size_replacement(source, b"needle-new")
    services = _service(tmp_path, [_candidate(text="not in source"), _candidate(number=1)])
    original_match = module._rag_fragment_matches_source
    calls = []

    def mismatch_then_replace(fragment, text):
        result = original_match(fragment, text)
        calls.append(fragment)
        if len(calls) == 1:
            assert not result
            replace()
        return result

    monkeypatch.setattr(module, "_rag_fragment_matches_source", mismatch_then_replace)
    recorded, opened = _observe_read(monkeypatch, source)
    rows, meta = _search(services, tmp_path)
    assert rows == [] and meta["stale_candidate_count"] == 2
    assert meta["stale_candidate_reasons"] == {
        "source_changed_during_read": 1, "source_read_failed": 0, "fragment_mismatch": 1,
    }
    assert calls == ["not in source"] and len(opened) == 1 and recorded == [(10, 10)]
    assert meta["source_validation"]["bytes_read"] == 10


def test_in_place_edit_with_restored_mtime_invalidates_cached_fragment(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    before = source.stat()
    services = _service(tmp_path, [_candidate(text="missing"), _candidate(number=1)])
    original_match = module._rag_fragment_matches_source

    def change_after_mismatch(fragment, text):
        match = original_match(fragment, text)
        if not match:
            time.sleep(.02)
            source.write_bytes(b"needle-new")
            os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
            after = source.stat()
            assert (after.st_ino, after.st_size, after.st_mtime_ns) == (
                before.st_ino, before.st_size, before.st_mtime_ns,
            )
        return match

    monkeypatch.setattr(module, "_rag_fragment_matches_source", change_after_mismatch)
    rows, meta = _search(services, tmp_path)
    assert rows == [], meta
    assert meta["stale_candidate_reasons"]["fragment_mismatch"] == 1
    assert meta["stale_candidate_reasons"]["source_changed_during_read"] == 1
    assert meta["source_validation"]["bytes_read"] == 10


def test_stable_second_fragment_reuses_same_observed_source_without_new_read(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    services = _service(tmp_path, [_candidate(text="not in source"), _candidate(number=1)])
    recorded, opened = _observe_read(monkeypatch, source)
    rows, meta = _search(services, tmp_path)
    assert len(rows) == 1 and rows[0]["text"] == "needle-old" and rows[0]["chunk_no"] == 1
    assert meta["stale_candidate_reasons"]["fragment_mismatch"] == 1
    assert meta["source_validation"]["candidates_checked"] == 2 and meta["source_validation"]["bytes_read"] == 10
    assert len(opened) == 1 and recorded == [(10, 10)]


def test_descriptor_replacement_before_read_refused_without_consuming_new_bytes(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    replace = _same_size_replacement(source, b"needle-new")
    services = _service(tmp_path, [_candidate()])
    recorded, opened = _observe_read(monkeypatch, source, before_open=replace)
    rows, meta = _search(services, tmp_path)
    assert rows == [] and meta["stale_candidate_reasons"]["source_changed_during_read"] == 1
    assert meta["source_validation"]["bytes_read"] == 0 and not recorded and len(opened) == 1


def test_no_nofollow_flag_uses_descriptor_identity_before_read(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    source = root / "source.py"
    outside = tmp_path / "synthetic-other.py"
    source.write_bytes(b"needle-old")
    outside.write_bytes(b"needle-new")

    # Verify creating a synthetic link is supported before the interleave.
    probe = root / "link-probe"
    try:
        probe.symlink_to(outside)
        probe.unlink()
    except OSError:
        pytest.skip("synthetic symlinks unavailable")

    def link_swap():
        source.unlink()
        source.symlink_to(outside)

    services = _service(root, [_candidate()])
    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
    recorded, opened = _observe_read(monkeypatch, source, before_open=link_swap)
    rows, meta = _search(services, root)
    assert rows == [] and meta["stale_candidate_reasons"]["source_changed_during_read"] == 1
    assert not recorded and len(opened) == 1 and meta["source_validation"]["bytes_read"] == 0


@pytest.mark.skipif(not hasattr(os, "mkfifo") or not getattr(os, "O_NONBLOCK", 0), reason="no POSIX FIFO/nonblocking descriptor")
def test_fifo_swap_does_not_block_or_read(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    services = _service(tmp_path, [_candidate()])
    original_open = os.open
    changed = []

    def swap(path, flags, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and os.fspath(path) == str(source) and not changed:
            source.unlink()
            os.mkfifo(source)
            changed.append(1)
            assert flags & os.O_NONBLOCK
        return original_open(path, flags, *args, **kwargs)

    # Only current explicit os.open uses this seam. The historical Path.open
    # fallback stays a regular file, so a baseline run cannot block.
    monkeypatch.setattr(os, "open", swap)
    rows, meta = _search(services, tmp_path)
    assert changed and rows == [] and meta["source_validation"]["bytes_read"] == 0
    assert meta["stale_candidate_reasons"]["source_changed_during_read"] == 1


def test_observed_growth_keeps_existing_stale_reason_and_exact_read_budget(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    raw_open = Path.open

    def grow():
        with raw_open(source, "ab") as stream:
            stream.write(b"extra")

    services = _service(tmp_path, [_candidate()])
    recorded, _ = _observe_read(monkeypatch, source, after_close=grow)
    rows, meta = _search(services, tmp_path)
    assert rows == [] and meta["stale_candidate_reasons"]["source_changed_during_read"] == 1
    assert recorded == [(10, 10)] and meta["source_validation"]["bytes_read"] == 10


def test_short_read_preserves_existing_source_read_failed_receipt(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old")
    services = _service(tmp_path, [_candidate()])
    recorded, _ = _observe_read(monkeypatch, source, short=True)
    rows, meta = _search(services, tmp_path)
    assert rows == [] and meta["stale_candidate_reasons"]["source_read_failed"] == 1
    assert meta["source_validation"]["bytes_read"] == 0 and recorded == [(10, 0)]


def test_stable_large_source_preserves_chunks_and_aggregate_limit(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old" + b"x" * (70000 - 10))
    second = tmp_path / "second.py"
    second.write_bytes(b"needle-old")
    services = _service(tmp_path, [_candidate(), _candidate(path="second.py")])
    services.config["resilience"]["repository_search_source_validation_max_bytes"] = 70000
    recorded, opened = _observe_read(monkeypatch, source)
    rows, meta = _search(services, tmp_path)
    assert [row["path"] for row in rows] == ["source.py"]
    assert meta["source_validation"] == {"complete": False, "candidates_checked": 1, "bytes_read": 70000,
        "limit_bytes": 70000, "limit_seconds": 1.5, "reason": "byte_limit"}
    assert recorded == [(65536, 65536), (4464, 4464)] and len(opened) == 1


def test_deadline_between_existing_64k_chunks_stops_without_partial_candidate(tmp_path, monkeypatch):
    source = tmp_path / "source.py"
    source.write_bytes(b"needle-old" + b"x" * (70000 - 10))
    services = _service(tmp_path, [_candidate()])
    recorded, _ = _observe_read(monkeypatch, source)
    clock = iter((0., 0., 0., 0., 2.))
    monkeypatch.setattr(module, "time", SimpleNamespace(perf_counter=lambda: next(clock)))
    rows, meta = _search(services, tmp_path)
    assert rows == [] and meta["source_validation"]["reason"] == "time_limit"
    assert meta["source_validation"]["bytes_read"] == 65536 and meta["source_validation"]["candidates_checked"] == 0
    assert recorded == [(65536, 65536)]
