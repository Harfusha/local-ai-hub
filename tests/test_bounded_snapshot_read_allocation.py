"""Actual bounded repository reads use observed size only as an allocation hint."""
from pathlib import Path
import hashlib
import os
import tracemalloc
import pytest

from local_ai_hub.repo_tools import RepositoryTools, FileTooLargeError


def _track(monkeypatch, target, *, change=None, after_first_read=None):
    original_open = Path.open
    reads = []
    opens = []
    class Reader:
        def __init__(self, stream):
            self.stream = stream
        def __enter__(self):
            self.stream.__enter__()
            return self
        def __exit__(self, *exc):
            return self.stream.__exit__(*exc)
        def read(self, size=-1):
            data = self.stream.read(size)
            reads.append((size,len(data),self.stream.fileno()))
            if len(reads) == 1 and after_first_read is not None:
                after_first_read()
            return data
        def __getattr__(self, name):
            return getattr(self.stream,name)
    def opened(path, mode="r", *args, **kwargs):
        if path == target and mode == "rb":
            if change is not None and not opens:
                change()
            stream=original_open(path,mode,*args,**kwargs)
            opens.append(stream)
            return Reader(stream)
        return original_open(path,mode,*args,**kwargs)
    monkeypatch.setattr(Path,"open",opened)
    return reads, opens


def _expected(raw):
    return hashlib.sha256(raw).hexdigest(),raw.decode("utf-8",errors="replace").splitlines()


@pytest.mark.parametrize("data", [b"", b"x = 1\r\n" * 7+b"\xff", "čtyři 🚀\r\n".encode(), b"x" * 64])
def test_stable_cold_warm_force_parity_and_exact_small_read(tmp_path,monkeypatch,data):
    target=tmp_path/"source.py"
    target.write_bytes(data)
    tools=RepositoryTools({"rag":{"max_file_bytes":64}})
    reads,opens=_track(monkeypatch,target)
    result=tools._read_snapshot(target,max_bytes=64)
    assert result==_expected(data)
    assert len(opens)==1 and len(reads)==1
    assert reads[0][:2]==(len(data)+1,len(data))
    assert tools._read_snapshot(target,max_bytes=64)==result
    assert len(opens)==1 and len(reads)==1
    forced=tools._read_snapshot(target,max_bytes=64,force=True)
    assert forced==result and forced[1] is result[1]
    assert len(opens)==2 and len(reads)==2
    assert reads[1][:2]==(len(data)+1,len(data))


@pytest.mark.parametrize("new_size", [4,8,9,31,64])
def test_growth_or_shrink_before_open_preserves_complete_within_cap_bytes(tmp_path,monkeypatch,new_size):
    target=tmp_path/"source.py";target.write_bytes(b"o"*8)
    data=b"n"*new_size
    tools=RepositoryTools({"rag":{"max_file_bytes":64}})
    reads,opens=_track(monkeypatch,target,change=lambda:target.write_bytes(data))
    assert tools._read_snapshot(target,max_bytes=64)==_expected(data)
    assert len(opens)==1 and sum(received for _,received,_ in reads)==new_size
    assert sum(requested for requested,_,_ in reads)<=65
    assert {descriptor for _,_,descriptor in reads}=={reads[0][2]}
    expected_sizes=[9] if new_size<9 else [9,56]
    assert [requested for requested,_,_ in reads]==expected_sizes
    # A subsequent fresh observation never returns the prior content hash.
    assert tools._read_snapshot(target,max_bytes=64)==_expected(data)


def test_overcap_growth_refuses_exact_aggregate_bound_without_cache(tmp_path,monkeypatch):
    target=tmp_path/"source.py";target.write_bytes(b"x"*8)
    tools=RepositoryTools({"rag":{"max_file_bytes":64}})
    reads,opens=_track(monkeypatch,target,change=lambda:target.write_bytes(b"o"*100))
    with pytest.raises(FileTooLargeError):
        tools._read_snapshot(target,max_bytes=64)
    assert len(opens)==1
    assert [r[:2] for r in reads]==[(9,9),(56,56)]
    assert {r[2] for r in reads}=={reads[0][2]}
    assert str(target) not in tools._snapshots and str(target) not in tools._hash_only_cache


def test_replacement_before_open_preserves_actual_bytes_and_next_identity(tmp_path,monkeypatch):
    target=tmp_path/"source.py";target.write_bytes(b"x"*8)
    replacement=tmp_path/"replacement.py";data=b"replacement\r\nnew data"
    replacement.write_bytes(data)
    tools=RepositoryTools({"rag":{"max_file_bytes":64}})
    reads,opens=_track(monkeypatch,target,change=lambda:os.replace(replacement,target))
    assert tools._read_snapshot(target,max_bytes=64)==_expected(data)
    assert len(opens)==1 and sum(r[1] for r in reads)==len(data)
    assert [r[0] for r in reads]==[9,56]
    # The previously observed path identity is not promoted into a stable
    # replacement proof; subsequent observation reads the current file.
    assert tools._read_snapshot(target,max_bytes=64)==_expected(data)
    assert len(opens)==2


@pytest.mark.skipif(os.name == "nt", reason="POSIX path replacement with open descriptor")
def test_growth_then_path_replacement_during_read_keeps_open_stream(tmp_path,monkeypatch):
    target=tmp_path/"source.py";target.write_bytes(b"x"*8)
    prior=b"prior descriptor bytes" * 2
    new=b"new path bytes"
    replacement=tmp_path/"replacement.py";replacement.write_bytes(new)
    tools=RepositoryTools({"rag":{"max_file_bytes":64}})
    reads,opens=_track(monkeypatch,target,change=lambda:target.write_bytes(prior),
                       after_first_read=lambda:os.replace(replacement,target))
    assert tools._read_snapshot(target,max_bytes=64)==_expected(prior)
    assert len(opens)==1 and [r[0] for r in reads]==[9,56]
    assert sum(r[1] for r in reads)==len(prior)
    assert {r[2] for r in reads}=={reads[0][2]}
    assert tools._read_snapshot(target,max_bytes=64)==_expected(new)
    assert len(opens)==2


def test_initial_oversized_refused_before_any_open(tmp_path,monkeypatch):
    target=tmp_path/"source.py";target.write_bytes(b"x"*65)
    tools=RepositoryTools({})
    reads,opens=_track(monkeypatch,target)
    with pytest.raises(FileTooLargeError):
        tools._read_snapshot(target,max_bytes=64)
    assert reads==opens==[]


def test_legacy_unbounded_read_shape_is_unchanged(tmp_path,monkeypatch):
    target=tmp_path/"source.py";data=b"x=1\r\n";target.write_bytes(data)
    tools=RepositoryTools({})
    reads,opens=_track(monkeypatch,target)
    assert tools._read_snapshot(target)==_expected(data)
    assert len(opens)==1 and reads[0][:2]==(-1,len(data))


def test_non_integer_bound_not_silently_admitted(tmp_path):
    target=tmp_path/"source.py";target.write_bytes(b"x")
    with pytest.raises(TypeError):
        RepositoryTools({})._read_snapshot(target,max_bytes=64.5)


def test_real_default_cap_tiny_source_cold_and_force_allocation(tmp_path):
    target=tmp_path/"source.py";raw=b"x=1\n"*16;target.write_bytes(raw)
    tools=RepositoryTools({})
    assert tools.max_file_bytes==2_000_000
    for force in (False,True):
        tracemalloc.start()
        try:
            result=tools._read_snapshot(target,max_bytes=tools.max_file_bytes,force=force)
            peak=tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        assert result==_expected(raw)
        # No 2 MiB maximum-size allocation for this 64-byte document.
        assert peak<512_000
