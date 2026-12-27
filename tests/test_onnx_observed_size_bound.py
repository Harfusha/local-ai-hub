"""Actual bounded ONNX source stream and copy, using only small synthetic files."""
from contextlib import contextmanager
import hashlib
import os
from pathlib import Path
import time

import pytest

from local_ai_hub import onnx_export_cache as module

INITIAL=b"a"*64
EXCESS=b"x"*(2*1024*1024)

def source_tree(tmp_path):
    root=tmp_path/"source";root.mkdir()
    p=root/"weights.bin";p.write_bytes(INITIAL)
    return root,p

def grow_after_open(monkeypatch, target, *, on_open=1):
    original=module._open_checked_file
    reads=[];opens=[]
    @contextmanager
    def opened(path,expected):
        with original(path,expected) as stream:
            opens.append(path)
            if path==target and len([p for p in opens if p==target])==on_open:
                with path.open("ab") as writer:writer.write(EXCESS)
            class Counted:
                def read(self,n):
                    chunk=stream.read(n);reads.append((path,n,len(chunk)));return chunk
                def fileno(self):return stream.fileno()
            yield Counted()
    monkeypatch.setattr(module,"_open_checked_file",opened)
    return reads,opens

def test_hash_never_reads_beyond_initial_size_and_one_byte(monkeypatch,tmp_path):
    root,p=source_tree(tmp_path);reads,_=grow_after_open(monkeypatch,p)
    with pytest.raises(module.ModelChangedError):
        module._tree_fingerprint(root,max_files=1,max_bytes=len(INITIAL),deadline=time.monotonic()+2)
    assert sum(count for _,_,count in reads)==len(INITIAL)+1
    assert max(n for _,n,_ in reads)<=len(INITIAL)

def test_copy_never_writes_or_reads_beyond_observed_source_bytes(monkeypatch,tmp_path):
    root,p=source_tree(tmp_path);reads,_=grow_after_open(monkeypatch,p)
    destination=tmp_path/"destination";destination.mkdir()
    with pytest.raises(module.ModelChangedError):
        module._copy_model_tree(root,destination,max_files=1,max_bytes=len(INITIAL),deadline=time.monotonic()+2)
    target=destination/p.name
    assert target.stat().st_size==len(INITIAL)
    assert sum(count for _,_,count in reads)==len(INITIAL)+1

def test_short_copy_with_source_restored_before_path_stat_cannot_succeed(monkeypatch,tmp_path):
    root,p=source_tree(tmp_path)
    before=p.stat();original=module._open_checked_file
    @contextmanager
    def short_open(path,expected):
        with original(path,expected) as stream:
            path.write_bytes(INITIAL[:17])
            class Short:
                def read(self,n):
                    chunk=stream.read(n)
                    if not chunk:
                        path.write_bytes(INITIAL)
                        os.utime(path,ns=(before.st_atime_ns,before.st_mtime_ns))
                    return chunk
                def fileno(self):return stream.fileno()
            yield Short()
    monkeypatch.setattr(module,"_open_checked_file",short_open)
    target=tmp_path/"copy.bin"
    with pytest.raises(module.ModelChangedError):
        module._copy_file_bounded(p,target,time.monotonic()+2,expected=before)
    assert target.stat().st_size==17
    assert module._same_file(before,p.stat())

def test_actual_export_stops_before_exporter_when_source_grows_in_copy(monkeypatch,tmp_path):
    root,p=source_tree(tmp_path);reads,opens=grow_after_open(monkeypatch,p,on_open=2)
    cache=module.OnnxExportCache(tmp_path/"state",max_model_files=1,max_model_bytes=len(INITIAL))
    calls=[]
    with pytest.raises(module.ModelChangedError):
        cache.export(root,provider="synthetic",runtime="synthetic",purpose="fixture",
                     exporter=lambda *a:calls.append(a),validator=lambda _:None)
    assert not calls and opens.count(p)==2
    assert sum(count for path,_,count in reads if path==p)==2*len(INITIAL)+1
    assert all(not q.is_dir() or q.name.startswith(".") for q in cache.root.iterdir())

def reference_fingerprint(root):
    digest=hashlib.sha256();pending=[root]
    while pending:
        directory=pending.pop();subdirs=[]
        for path in sorted(directory.iterdir(),key=lambda x:x.name):
            relative=path.relative_to(root).as_posix().encode()
            if path.is_dir():
                digest.update(b"D\0"+len(relative).to_bytes(8,"big")+relative);subdirs.append(path)
            else:
                data=path.read_bytes()
                digest.update(b"F\0"+len(relative).to_bytes(8,"big")+relative)
                digest.update(len(data).to_bytes(8,"big"));digest.update(data)
        pending.extend(reversed(subdirs))
    return digest.hexdigest()

def test_stable_empty_and_chunk_boundary_files_preserve_exact_digest_and_copy(tmp_path):
    root=tmp_path/"source";root.mkdir();(root/"nested").mkdir()
    size=module._CHUNK_SIZE
    for name,n in (("empty",0),("one",1),("below",size-1),("nested/exact",size),("nested/above",size+1)):
        (root/name).write_bytes(b"z"*n)
    expected=reference_fingerprint(root)
    destination=tmp_path/"destination";destination.mkdir()
    result=module._tree_fingerprint(root,max_files=5,max_bytes=3*size+1,deadline=time.monotonic()+3)
    module._copy_model_tree(root,destination,max_files=5,max_bytes=3*size+1,deadline=time.monotonic()+3)
    assert result==expected==reference_fingerprint(destination)
    assert module._tree_fingerprint(destination,max_files=5,max_bytes=3*size+1,deadline=time.monotonic()+3)==expected
