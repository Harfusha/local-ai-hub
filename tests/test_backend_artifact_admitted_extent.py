"""Actual native executable/GGUF identity reader with tiny synthetic files only."""
from collections import OrderedDict
import hashlib
import io
import os
import time
from pathlib import Path
import pytest
from local_ai_hub import backend_execution_identity as identity
from local_ai_hub.monotonic_deadline import MonotonicDeadline
from test_backend_execution_identity import gguf_bytes

M=1024**2


@pytest.fixture(autouse=True)
def clean_hash_cache(monkeypatch):
    monkeypatch.setattr(identity,"_HASH_CACHE",OrderedDict())


def _artifact(tmp_path,gguf,size=2*M):
    path=tmp_path/("synthetic.gguf" if gguf else "synthetic.exe")
    prefix=gguf_bytes() if gguf else b""
    data=prefix+b"A"*(size-len(prefix));path.write_bytes(data)
    return path,data


def _raw_observer(monkeypatch, path, *, after_read=None):
    original=identity._AdmittedArtifactRaw;calls=[];extents=[];opened=[]
    class Observed(original):
        def __init__(self, descriptor, extent):
            super().__init__(descriptor,extent);extents.append(extent);opened.append(descriptor)
        def readinto(self,buffer):
            offset=self.tell();returned=super().readinto(buffer)
            calls.append((offset,len(buffer),returned))
            if after_read:after_read(offset,len(buffer),returned)
            return returned
    monkeypatch.setattr(identity,"_AdmittedArtifactRaw",Observed)
    return calls,extents,opened


@pytest.mark.parametrize("gguf",[False,True])
def test_unchanged_exact_digest_tokenizer_and_one_open(monkeypatch,tmp_path,gguf):
    p,data=_artifact(tmp_path,gguf,size=2*M+17)
    calls,extents,opened=_raw_observer(monkeypatch,p)
    result=identity._file_identity(p,MonotonicDeadline(10),gguf=gguf)
    assert result["digest"]==hashlib.sha256(data).hexdigest() and result["size_bytes"]==len(data)
    if gguf:assert result["model_context_tokens"]==8192 and len(result["tokenizer_digest"])==64
    assert extents==[len(data)+1] and len(opened)==1
    assert max(offset+(returned or 0) for offset,_,returned in calls)<=len(data)
    before=list(calls);again=identity._file_identity(p,MonotonicDeadline(10),gguf=gguf)
    assert again==result and calls==before and len(opened)==1


@pytest.mark.parametrize("gguf",[False,True])
def test_growth_raw_prefetch_never_crosses_admitted_extent(monkeypatch,tmp_path,gguf):
    p,data=_artifact(tmp_path,gguf);mutated=[]
    def grow(offset,requested,returned):
        if requested>=M//2 and not mutated:
            mutated.append(1)
            with p.open("ab") as fp:fp.write(b"B"*(6*M))
    calls,extents,_opened=_raw_observer(monkeypatch,p,after_read=grow)
    with pytest.raises(ValueError,match="grew beyond the byte bound"):
        identity._file_identity(p,MonotonicDeadline(10),gguf=gguf)
    assert mutated==[1] and extents==[len(data)+1] and not identity._HASH_CACHE
    assert max(offset+(returned or 0) for offset,_,returned in calls)==len(data)+1
    assert all(offset+(returned or 0)<=len(data)+1 for offset,_,returned in calls)
    if not gguf:assert sum(returned or 0 for _,_,returned in calls)==len(data)+1
    assert p.stat().st_size==8*M


@pytest.mark.parametrize("gguf",[False,True])
def test_truncated_tail_cannot_return_hash_or_cache(monkeypatch,tmp_path,gguf):
    p,data=_artifact(tmp_path,gguf);mutated=[]
    def shrink(offset,requested,returned):
        if requested>=M//2 and not mutated:
            mutated.append(1)
            with p.open("r+b") as f:f.truncate(M+17)
    calls,extents,_opened=_raw_observer(monkeypatch,p,after_read=shrink)
    with pytest.raises(ValueError,match="changed while hashing"):
        identity._file_identity(p,MonotonicDeadline(10),gguf=gguf)
    assert mutated==[1] and extents==[len(data)+1] and not identity._HASH_CACHE
    assert max(offset+(returned or 0) for offset,_,returned in calls)<len(data)


def test_trusted_gguf_digest_never_reads_tail_or_sentinel(monkeypatch,tmp_path):
    p,data=_artifact(tmp_path,True,size=4*M);digest=hashlib.sha256(data).hexdigest();verified=[]
    def approved(path,observed):verified.append((path,observed));return digest
    calls,extents,opened=_raw_observer(monkeypatch,p)
    result=identity._file_identity(p,MonotonicDeadline(10),gguf=True,verified_digest=approved)
    assert result["digest"]==digest and result["model_context_tokens"]==8192
    assert extents==[len(data)] and len(opened)==1 and len(verified)==2
    assert max(offset+(returned or 0) for offset,_,returned in calls)<M
    assert sum(returned or 0 for _,_,returned in calls)<M


def test_metadata_itself_cannot_expand_past_initial_file_size(monkeypatch,tmp_path):
    p=tmp_path/"synthetic.gguf";whole=gguf_bytes();prefix=whole[:45];p.write_bytes(prefix);mutated=[]
    def grow(_offset,_requested,_returned):
        if not mutated:
            mutated.append(1)
            with p.open("ab") as f:f.write(whole[len(prefix):]+b"B"*M)
    calls,extents,_opened=_raw_observer(monkeypatch,p,after_read=grow)
    with pytest.raises(ValueError,match="bounded reader|incomplete GGUF metadata"):
        identity._file_identity(p,MonotonicDeadline(10),gguf=True)
    assert mutated==[1] and extents==[len(prefix)+1] and not identity._HASH_CACHE
    assert all(offset+(returned or 0)<=len(prefix)+1 for offset,_,returned in calls)


def test_buffered_raw_prefetch_respects_one_byte_extent(tmp_path):
    p=tmp_path/"tiny";p.write_bytes(b"A"*37+b"B"*100)
    descriptor=os.open(p,os.O_RDONLY|getattr(os,"O_BINARY",0))
    with io.BufferedReader(identity._AdmittedArtifactRaw(descriptor,38)) as handle:
        assert handle.read(37)==b"A"*37 and handle.read(1)==b"B" and handle.read(1)==b""


@pytest.mark.parametrize("gguf",[False,True])
def test_deadline_after_tail_chunk_never_caches(monkeypatch,tmp_path,gguf):
    p,data=_artifact(tmp_path,gguf)
    clock=[100.]
    class Deadline:
        def check(self,*a):
            if clock[0]>100.:raise TimeoutError("synthetic deadline")
    def elapsed(_offset,requested,_returned):
        if requested>=M//2:clock[0]=101.
    calls,extents,_opened=_raw_observer(monkeypatch,p,after_read=elapsed)
    with pytest.raises(TimeoutError):identity._read_file_identity(p,Deadline(),gguf=gguf)
    assert extents==[len(data)+1] and not identity._HASH_CACHE
    assert sum(1 for _,requested,_ in calls if requested>=M//2)==1
