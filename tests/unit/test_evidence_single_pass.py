import hashlib
import io
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from local_ai_hub import evidence as evidence_module
from local_ai_hub.evidence import EvidenceStore, MAX_SOURCE_BYTES


def source_fixture(tmp_path, *, count=64, near_end=True, large=False):
    root=tmp_path/'repo';root.mkdir()
    relative='a/b/c/d/e/f/sample.py'
    source=root/relative;source.parent.mkdir(parents=True)
    width=96
    lines=[(f'line-{i:06} '+'x'*(width-12)+'\n').encode() for i in range(43000 if large else 128)]
    content=b''.join(lines)
    assert len(content)<=MAX_SOURCE_BYTES
    source.write_bytes(content)
    store=EvidenceStore(tmp_path/'state')
    digest=hashlib.sha256(content).hexdigest()
    starts=range(len(lines)-count+1,len(lines)+1) if near_end else range(1,count+1)
    rows=store.put_many(str(root),[{'path':relative,'file_sha256':digest,'start_line':i,'end_line':i,
                                  'text':lines[i-1].decode().rstrip('\r\n')} for i in starts])
    ids=[row['evidence_id'] for row in rows]
    return root,source,relative,store,ids,content


def spy_reads(monkeypatch, *, after_read=None):
    observed=SimpleNamespace(bytes=0,reads=0,seeks=0,opens=0)
    original=os.fdopen

    class CountedRaw(io.RawIOBase):
        def __init__(self, source):
            super().__init__();self.source=source
        def readable(self):return True
        def seekable(self):return True
        def fileno(self):return self.source.fileno()
        def tell(self):return self.source.tell()
        def seek(self,offset,whence=os.SEEK_SET):
            observed.seeks+=1
            return self.source.seek(offset,whence)
        def readinto(self,buffer):
            n=self.source.readinto(buffer)
            observed.reads+=1; observed.bytes+=n or 0
            if after_read is not None:after_read(observed,n)
            return n
        def close(self):
            if not self.closed:
                self.source.close();super().close()

    def fdopen(fd,mode='r',buffering=-1,**kwargs):
        if mode!='rb':return original(fd,mode,buffering,**kwargs)
        observed.opens+=1
        raw=CountedRaw(original(fd,mode,buffering=0,**kwargs))
        return raw if buffering==0 else io.BufferedReader(raw,buffer_size=buffering if buffering>0 else io.DEFAULT_BUFFER_SIZE)
    monkeypatch.setattr(evidence_module.os,'fdopen',fdopen)
    return observed


def spy_paths(monkeypatch):
    calls=[]; original=evidence_module._evidence_path_under_root
    def observed(root,path,*,strict):
        calls.append((root,path,strict));return original(root,path,strict=strict)
    monkeypatch.setattr(evidence_module,'_evidence_path_under_root',observed)
    return calls


def test_shared_path_checks_once_before_and_twice_during_authority(tmp_path,monkeypatch):
    root,source,relative,store,ids,_=source_fixture(tmp_path)
    calls=spy_paths(monkeypatch)
    result=store.get_many([ids[-1],*ids,ids[0],'missing'],verify=True,root=str(root))
    assert all(r['source_verified'] and not r['stale'] for r in result[:-1])
    assert result[-1]=={'success':False,'error':'evidence not found'}
    assert [r['evidence_id'] for r in result[:-1]]==[ids[-1],*ids,ids[0]]
    assert calls==[(str(root),relative,True)]*3
    calls.clear()
    assert store.validate_current_many(ids)
    assert calls==[(str(root),relative,True)]*3


def test_exact_digest_and_late_ranges_from_one_descriptor_pass(tmp_path,monkeypatch):
    root,source,relative,store,ids,content=source_fixture(tmp_path,large=True)
    observed=spy_reads(monkeypatch)
    result=store.get_many(ids,root=str(root))
    assert all(item['source_verified'] and not item['stale'] for item in result)
    assert observed.opens==1 and observed.bytes==len(content) and observed.seeks==0
    before=observed.bytes
    assert store.validate_current_many(ids)
    assert observed.opens==2 and observed.bytes-before==len(content) and observed.seeks==0


def test_mixed_newlines_invalid_utf8_unicode_and_overlap_exact(tmp_path):
    root=tmp_path/'repo';root.mkdir();source=root/'source.py'
    # CRLF split at the decoder chunk boundary; invalid UTF-8 and Unicode line
    # separators are decoded exactly as the previous TextIOWrapper behavior.
    raw=b'a'*8191+b'\r\n'+b'bad\xff\r'+ 'middle\u2028inside'.encode()+b'\n\r\nlast\xc3'
    source.write_bytes(raw)
    with io.TextIOWrapper(io.BytesIO(raw),encoding='utf-8',errors='replace') as stream:
        lines=list(stream)
    assert len(lines)==5
    store=EvidenceStore(tmp_path/'state');digest=hashlib.sha256(raw).hexdigest()
    ranges=[(1,1),(2,3),(3,5),(2,5),(5,5)]
    expected=[''.join(lines[start-1:end]).rstrip('\r\n') for start,end in ranges]
    rows=store.put_many(str(root),[{'path':'source.py','file_sha256':digest,'start_line':start,'end_line':end,'text':text}
                for (start,end),text in zip(ranges,expected)])
    ids=[r['evidence_id'] for r in rows]
    got=store.get_many(ids,root=str(root))
    assert [r['text'] for r in got]==expected
    assert all(r['source_verified'] and not r['stale'] for r in got)
    assert store.validate_current_many(ids)


def test_early_range_still_hashes_full_changed_tail_even_restored_mtime(tmp_path):
    root,source,relative,store,ids,content=source_fixture(tmp_path,near_end=False)
    before=source.stat()
    source.write_bytes(content[:-2]+b'Z\n')
    os.utime(source,ns=(before.st_atime_ns,before.st_mtime_ns))
    assert source.stat().st_size==before.st_size
    result=store.get_many(ids,root=str(root))
    assert all(r['success'] and r['stale'] and not r['source_verified'] for r in result)
    assert not store.validate_current_many(ids)


def test_foreign_descriptor_same_bytes_rejected(tmp_path,monkeypatch):
    root,source,relative,store,ids,content=source_fixture(tmp_path)
    foreign=tmp_path/'foreign.py';foreign.write_bytes(content)
    original=evidence_module.os.open
    def substitute(path,flags,*args,**kwargs):
        return original(foreign if Path(path)==source else path,flags,*args,**kwargs)
    monkeypatch.setattr(evidence_module.os,'open',substitute)
    observed=spy_reads(monkeypatch)
    assert all(r['stale'] and not r['source_verified'] for r in store.get_many(ids,root=str(root)))
    assert not store.validate_current_many(ids)
    assert observed.opens==2 and observed.bytes==0, 'foreign descriptor was unnecessarily read before rejection'


def test_source_changes_while_descriptor_is_open_rejected(tmp_path,monkeypatch):
    root,source,relative,store,ids,content=source_fixture(tmp_path,large=True)
    before=source.stat()
    def mutate(observed,n):
        if observed.reads==1 and n:
            with source.open('r+b') as file:
                file.seek(-2,os.SEEK_END);file.write(b'Y\n');file.flush()
            os.utime(source,ns=(before.st_atime_ns,before.st_mtime_ns))
    spy_reads(monkeypatch,after_read=mutate)
    assert all(r['stale'] and not r['source_verified'] for r in store.get_many(ids,root=str(root)))


def test_distinct_roots_same_relative_path_never_share_authority(tmp_path,monkeypatch):
    root,source,relative,store,ids,content=source_fixture(tmp_path,count=2)
    other=tmp_path/'other';other.mkdir();second=other/relative;second.parent.mkdir(parents=True)
    second.write_bytes(b'other\nvalue\n');digest=hashlib.sha256(second.read_bytes()).hexdigest()
    oid=store.put(str(other),{'path':relative,'file_sha256':digest,'start_line':1,'end_line':1,'text':'other'})
    calls=spy_paths(monkeypatch)
    got=store.get_many([ids[0],oid,ids[1]],verify=True)
    assert [r['root'] for r in got]==[str(root),str(other),str(root)] and all(r['source_verified'] for r in got)
    assert calls.count((str(root),relative,True))==3 and calls.count((str(other),relative,True))==3
    calls.clear()
    scoped=store.get_many([ids[0],oid],root=str(root))
    assert scoped[0]['source_verified'] and scoped[1]=={'success':False,'error':'evidence not found'}
    assert all(r[0]==str(root) for r in calls)


def test_symlink_retarget_after_group_preflight_never_verified(tmp_path,monkeypatch):
    root,source,relative,store,ids,content=source_fixture(tmp_path,count=4)
    foreign=tmp_path/'foreign';foreign.write_bytes(content)
    # Probe host capability before replacing the prepared current source.
    probe=tmp_path/'probe-link'
    try:probe.symlink_to(foreign)
    except (OSError,NotImplementedError):pytest.skip('symlink unavailable')
    probe.unlink()
    original=evidence_module._evidence_path_under_root;calls=0
    def swap(r,p,*,strict):
        nonlocal calls
        calls+=1
        if calls==2:
            source.unlink();source.symlink_to(foreign)
        return original(r,p,strict=strict)
    monkeypatch.setattr(evidence_module,'_evidence_path_under_root',swap)
    got=store.get_many(ids,root=str(root))
    assert all(r['stale'] and not r['source_verified'] for r in got)


def test_growth_during_read_rejects_and_reads_at_most_bound_plus_one(tmp_path,monkeypatch):
    root=tmp_path/'repo';root.mkdir();source=root/'size.py'
    payload=b'line one\n'+b'x'*(MAX_SOURCE_BYTES-9);assert len(payload)==MAX_SOURCE_BYTES
    source.write_bytes(payload);store=EvidenceStore(tmp_path/'state')
    eid=store.put(str(root),{'path':'size.py','file_sha256':hashlib.sha256(payload).hexdigest(),'start_line':1,'end_line':1,'text':'line one'})
    def grow(observed,n):
        if observed.reads==1 and n:
            with source.open('ab') as handle:handle.write(b'x')
    observed=spy_reads(monkeypatch,after_read=grow)
    got=store.get(eid,verify=True,root=str(root))
    assert got['stale'] and not got['source_verified']
    assert observed.bytes<=MAX_SOURCE_BYTES+1
