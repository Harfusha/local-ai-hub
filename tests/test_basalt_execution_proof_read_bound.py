"""Current provider and reference readers on synthetic metadata files, no native load."""
import json
import os
from pathlib import Path
from types import SimpleNamespace
import pytest
from local_ai_hub import basalt_identity as bi, basalt_distribution as bd
from local_ai_hub.basalt_provider import BasaltProvider, BasaltRoute, BasaltConfig

MAX=256*1024


def _provider(proof):
    cfg=BasaltConfig(Path("fake.exe"),Path("fake.py"),Path("fake.basalt"),"fixture")
    return BasaltProvider(BasaltRoute("fixture",cfg,identity_proof=proof))


def _proof(**fields):return {"schema":"basalt-execution-proof/1",**fields}


def _write(p,content):p.write_bytes(json.dumps(content,ensure_ascii=False,indent=2).encode("utf-8"))


def _read_interposer(monkeypatch, path, *, before_read=None, after_read=None):
    original_open=os.open;original_read=os.read; original_close=os.close;original_text=Path.read_text
    descriptors=set();calls=[];closed=[]
    def opening(actual,flags,*a,**kw):
        fd=original_open(actual,flags,*a,**kw)
        if Path(actual)==path:descriptors.add(fd)
        return fd
    def reading(fd,count):
        if fd not in descriptors:return original_read(fd,count)
        if before_read:before_read(len(calls)+1)
        result=original_read(fd,count);calls.append((count,len(result)))
        if after_read:after_read(len(calls))
        return result
    def close(fd):
        if fd in descriptors:descriptors.remove(fd);closed.append(fd)
        return original_close(fd)
    def read_text(actual,*args,**kwargs):
        # Exercise the same physical acquisition boundary in the predecessor's
        # old unbounded Path.read_text implementation as well.
        if actual!=path:return original_text(actual,*args,**kwargs)
        if before_read:before_read(len(calls)+1)
        result=original_text(actual,*args,**kwargs)
        calls.append((-1,len(result.encode("utf-8"))))
        if after_read:after_read(len(calls))
        return result
    monkeypatch.setattr(os,"open",opening);monkeypatch.setattr(os,"read",reading);monkeypatch.setattr(os,"close",close)
    monkeypatch.setattr(Path,"read_text",read_text)
    return calls,closed


def test_provider_exact_ordinary_utf8_canonical_bytes_and_limit(monkeypatch,tmp_path):
    p=tmp_path/"proof.json";content=_proof(note="Příliš žluťoučký kůň",nested={"b":2,"a":1})
    _write(p,content);size=p.stat().st_size;provider=_provider(p);calls,closed=_read_interposer(monkeypatch,p)
    assert provider._read_identity_proof()==content
    assert calls==[(size+1,size),(1,0)] and len(closed)==1
    initial=provider._proof_identity(content)
    raw=json.dumps(content,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode("utf-8")
    p.write_bytes(raw+b" "*(MAX-len(raw)));calls.clear()
    reread=provider._read_identity_proof()
    assert reread==content and provider._proof_identity(reread)==initial
    assert calls==[(MAX+1,MAX),(1,0)] and len(closed)==2
    p.write_bytes(raw+b" "*(MAX+1-len(raw)));calls.clear()
    assert provider._read_identity_proof() is None and calls==[] and len(closed)==2


def test_provider_rejects_growth_before_read_without_hashing_oversized_receipt(monkeypatch,tmp_path):
    p=tmp_path/"proof.json";_write(p,_proof());size=p.stat().st_size
    provider=_provider(p)
    def grow(index):
        if index==1:
            with p.open("ab") as fp:fp.write(b" "*(2*1024*1024))
    calls,closed=_read_interposer(monkeypatch,p,before_read=grow)
    assert provider._read_identity_proof() is None
    assert calls==[(size+1,size+1)] and len(closed)==1


def test_provider_refuses_path_replacement_before_open(monkeypatch,tmp_path):
    p=tmp_path/"proof.json";_write(p,_proof(value="old"));other=tmp_path/"other.json";_write(other,_proof(value="new"))
    stamp=p.stat();os.utime(other,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    original=os.open;original_text=Path.read_text;calls=[]
    def swap(path):
        if Path(path)==p and not calls:other.replace(p);calls.append(1)
    def opening(path,*args,**kw):
        swap(path)
        return original(path,*args,**kw)
    def read_text(path,*args,**kw):
        swap(path)
        return original_text(path,*args,**kw)
    monkeypatch.setattr(os,"open",opening);monkeypatch.setattr(Path,"read_text",read_text)
    assert _provider(p)._read_identity_proof() is None and calls==[1]


def test_provider_refuses_replacement_after_read(monkeypatch,tmp_path):
    p=tmp_path/"proof.json";_write(p,_proof(value="old"));other=tmp_path/"other.json";_write(other,_proof(value="new"))
    stamp=p.stat();os.utime(other,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    def swap(index):
        if index==1:
            try:other.replace(p)
            except PermissionError:pytest.skip("filesystem denied replacement of open receipt")
    calls,closed=_read_interposer(monkeypatch,p,after_read=swap)
    assert _provider(p)._read_identity_proof() is None and len(closed)==1 and calls


def test_provider_refuses_truncation_during_read(monkeypatch,tmp_path):
    p=tmp_path/"proof.json";_write(p,_proof(note="synthetic"));size=p.stat().st_size
    def shrink(index):
        if index==1:
            with p.open("r+b") as stream:stream.truncate(size-1)
    calls,closed=_read_interposer(monkeypatch,p,before_read=shrink)
    assert _provider(p)._read_identity_proof() is None
    assert calls==[(size+1,size-1),(2,0)] and len(closed)==1


@pytest.mark.parametrize("body",[b"\xff",b"{",b"[]",b'{"schema":"wrong"}',b'null',b''])
def test_provider_invalid_receipt_never_promoted(tmp_path,body):
    p=tmp_path/"proof.json";p.write_bytes(body)
    assert _provider(p)._read_identity_proof() is None


def test_provider_existing_symlink_target_policy_is_preserved(tmp_path):
    target=tmp_path/"ordinary.json";_write(target,_proof(note="synthetic"));link=tmp_path/"proof.json"
    try:link.symlink_to(target)
    except (OSError,NotImplementedError):pytest.skip("ordinary symlink unavailable")
    assert _provider(link)._read_identity_proof()==_proof(note="synthetic")
    target.unlink();assert _provider(link)._read_identity_proof() is None


def test_provider_nonregular_target_refused_without_open(tmp_path,monkeypatch):
    if not hasattr(os,"mkfifo"):pytest.skip("FIFO unavailable")
    p=tmp_path/"proof.json";os.mkfifo(p)
    original=os.open
    def opening(actual,*a,**kw):
        if Path(actual)==p:pytest.fail("nonregular receipt opened")
        return original(actual,*a,**kw)
    monkeypatch.setattr(os,"open",opening)
    assert _provider(p)._read_identity_proof() is None


def test_reference_limit_uses_same_bounded_reader_and_actual_file_receipts(monkeypatch,tmp_path):
    pack=tmp_path/"pack.bin";pack.write_bytes(b"synthetic pack")
    engine=tmp_path/"engine.bin";engine.write_bytes(b"synthetic engine")
    try:
        pack_receipt=bi.verify_basalt_file(pack);engine_receipt=bi.verify_basalt_file(engine)
    except OSError:pytest.skip("strong local change time unavailable")
    monkeypatch.setattr(bd,"STQ3_REFERENCE",{**bd.STQ3_REFERENCE,"sha256":pack_receipt["sha256"]})
    monkeypatch.setattr(bd,"WINDOWS_X64_V011",{**bd.WINDOWS_X64_V011,"engine_sha256":engine_receipt["sha256"]})
    p=tmp_path/"proof.json";content=_proof(pack=pack_receipt,engine=engine_receipt,runtime_version=bd.WINDOWS_X64_V011["version"])
    _write(p,content);size=p.stat().st_size
    route={"identity_proof":str(p),"pack":str(pack),"executable":str(engine),"context_tokens":131072,
           "prefill_chunk_tokens":4096,"kv":"nvfp4","resident_budget_gib":3,"vram_reserve_mib":2560}
    assert bd.configured_long_context_reference_limit(route)==131072
    def grow(index):
        if index==1:
            with p.open("ab") as f:f.write(b" "*(2*1024*1024))
    calls,closed=_read_interposer(monkeypatch,p,before_read=grow)
    assert bd.configured_long_context_reference_limit(route) is None
    assert calls==[(size+1,size+1)] and len(closed)==1


def test_provider_growth_restored_after_sentinel_still_refused(monkeypatch,tmp_path):
    p=tmp_path/"proof.json";content=_proof(note="synthetic");_write(p,content);stamp=p.stat()
    def grow(index):
        if index==1:
            with p.open("ab") as fp:fp.write(b" "*64)
    def restore(index):
        if index==1:
            with p.open("r+b") as fp:fp.truncate(stamp.st_size)
            os.utime(p,ns=(stamp.st_atime_ns,stamp.st_mtime_ns))
    calls,closed=_read_interposer(monkeypatch,p,before_read=grow,after_read=restore)
    assert _provider(p)._read_identity_proof() is None
    assert calls==[(stamp.st_size+1,stamp.st_size+1)] and len(closed)==1
    assert json.loads(p.read_bytes())==content and p.stat().st_mtime_ns==stamp.st_mtime_ns


def test_provider_unknown_identity_never_opens_receipt(monkeypatch,tmp_path):
    p=tmp_path/"proof.json";_write(p,_proof())
    original=Path.stat;opening=os.open
    def unknown(path,*a,**kw):
        value=original(path,*a,**kw)
        if path!=p:return value
        return SimpleNamespace(st_mode=value.st_mode,st_dev=value.st_dev,st_ino=0,
                               st_size=value.st_size,st_mtime_ns=value.st_mtime_ns,st_ctime_ns=value.st_ctime_ns)
    def forbidden(path,*a,**kw):
        if Path(path)==p:pytest.fail("unknown identity opened")
        return opening(path,*a,**kw)
    monkeypatch.setattr(Path,"stat",unknown);monkeypatch.setattr(os,"open",forbidden)
    assert _provider(p)._read_identity_proof() is None
