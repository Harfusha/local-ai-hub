"""Synthetic managed archive/GGUF/preset bytes; no model/engine execution."""
import ctypes
import hashlib
import io
import os
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
from local_ai_hub import llama_cpp_runtime as module, windows_model_digest as native

M = 1024**2


class ReadWitness:
    def __init__(self, source, after_read=None):
        self.source = source
        self.after_read = after_read
        self.calls = []

    def __enter__(self):
        self.source.__enter__()
        return self

    def __exit__(self, *args):
        return self.source.__exit__(*args)

    def __getattr__(self, name):
        return getattr(self.source, name)

    def _seen(self, requested, count):
        self.calls.append((requested, count))
        if self.after_read:
            self.after_read(requested, count)

    def read(self, size):
        result = self.source.read(size)
        self._seen(size, len(result))
        return result

    def readinto(self, buffer):
        count = self.source.readinto(buffer)
        self._seen(len(buffer), count)
        return count


def _observe(monkeypatch, path, after_read=None):
    real_open = Path.open
    witnesses = []

    def wrapped(self, mode='r', *args, **kwargs):
        source = real_open(self, mode, *args, **kwargs)
        if self == path and mode == 'rb':
            witness = ReadWitness(source, after_read)
            witnesses.append((witness, kwargs.get('buffering')))
            return witness
        return source

    monkeypatch.setattr(Path, 'open', wrapped)
    return witnesses


@pytest.mark.parametrize('size', [0, 37, 2*M+17])
def test_exact_unchanged_hash_and_single_unbuffered_open(monkeypatch, tmp_path, size):
    p = tmp_path / 'fixture'; data = b'A'*size; p.write_bytes(data)
    witnesses = _observe(monkeypatch, p)
    assert module.LlamaCppManagedRuntime._sha256(p) == hashlib.sha256(data).hexdigest()
    assert len(witnesses) == 1 and witnesses[0][1] == 0
    calls = witnesses[0][0].calls
    assert sum(count for _, count in calls) == size and calls[-1] == (1, 0)
    assert sum(requested for requested, _ in calls) == size+1


@pytest.mark.parametrize('mutation', ['growth', 'truncate', 'replace'])
def test_changes_cannot_mint_digest_and_reads_are_bounded(monkeypatch, tmp_path, mutation):
    p = tmp_path/'fixture'; p.write_bytes(b'A'*(2*M)); mutated = []; blocked = []
    def change(requested, count):
        if not mutated and count == M:
            mutated.append(1)
            if mutation == 'growth':
                with p.open('ab') as out:out.write(b'B'*(6*M))
            elif mutation == 'truncate':
                with p.open('r+b') as out:out.truncate(M+17)
            else:
                replacement = tmp_path/'replacement'; replacement.write_bytes(b'B'*(2*M))
                try:replacement.replace(p)
                except PermissionError:
                    if sys.platform != 'win32':raise
                    blocked.append(1)  # Windows may prohibit replacing an open file.
    witnesses = _observe(monkeypatch, p, change)
    try:result=module.LlamaCppManagedRuntime._sha256(p)
    except OSError as exc:
        assert not blocked and any(word in str(exc) for word in ('grew','Incomplete','changed'))
    else:
        assert mutation=='replace' and blocked==[1] and result==hashlib.sha256(b'A'*(2*M)).hexdigest()
    assert mutated == [1] and len(witnesses) == 1
    calls = witnesses[0][0].calls
    assert sum(count for _, count in calls) <= 2*M+1
    if mutation == 'growth':assert sum(count for _, count in calls) == 2*M+1
    if mutation == 'truncate':assert sum(count for _, count in calls) == M+17


@pytest.mark.parametrize('size', [0, 37, M, M+17, 8*M+11])
def test_actual_native_block_iterator_exact_hash_with_same_ctypes_buffer(size):
    data = b'Z'*size; witness = ReadWitness(io.BytesIO(data))
    buffer = ctypes.create_string_buffer(M); digest = hashlib.sha256()
    for count in native._hash_blocks(witness, buffer, size):
        digest.update(memoryview(buffer).cast('B')[:count])
    assert digest.hexdigest() == hashlib.sha256(data).hexdigest()
    assert sum(n for n, _ in witness.calls) == size+1
    assert sum(n for _, n in witness.calls) == size and witness.calls[-1] == (1,0)


@pytest.mark.parametrize('size,expected,match', [(2*M, M+17, 'grew'), (M+17,2*M, 'Incomplete')])
def test_actual_native_block_iterator_checks_extent_and_one_sentinel(size,expected,match):
    witness = ReadWitness(io.BytesIO(b'Z'*size)); buffer = ctypes.create_string_buffer(M)
    with pytest.raises(OSError, match=match):list(native._hash_blocks(witness, buffer, expected))
    assert sum(n for _, n in witness.calls) <= expected+1


def test_legacy_native_stream_iterator_still_reads_to_eof():
    witness=ReadWitness(io.BytesIO(b'Z'*37)); buffer=ctypes.create_string_buffer(M)
    assert list(native._hash_blocks(witness,buffer,None)) == [37]
    assert witness.calls==[(M,37),(M,0)]


def test_windows_selected_large_helper_receives_exact_extent(monkeypatch,tmp_path):
    # Use real portable hashing and actual native buffer iterator as a selection
    # witness; the Windows BCrypt call itself is not executed on Cloud.
    p=tmp_path/'fixture'; data=b'Q'*(8*M+17); p.write_bytes(data); selected=[]
    witnesses=_observe(monkeypatch,p)
    monkeypatch.setattr(module,'sys',SimpleNamespace(platform='win32',version_info=sys.version_info))
    def simulated_transport(source,*,expected_size):
        selected.append(expected_size); block=ctypes.create_string_buffer(M);digest=hashlib.sha256()
        for count in native._hash_blocks(source,block,expected_size):digest.update(memoryview(block).cast('B')[:count])
        return digest.hexdigest()
    monkeypatch.setattr(native,'sha256_stream',simulated_transport)
    assert module.LlamaCppManagedRuntime._sha256(p)==hashlib.sha256(data).hexdigest()
    assert selected==[len(data)] and witnesses[0][1]==0
    assert sum(n for n,_ in witnesses[0][0].calls)==len(data)+1


@pytest.mark.skipif(sys.platform!='win32',reason='Actual Windows BCrypt provider not available on Cloud')
def test_native_windows_bcrypt_bounded_full_sha_matches_hashlib():
    for size in (0,37,M+17,8*M+11):
        data=b'Q'*size
        assert native.sha256_stream(io.BytesIO(data),expected_size=size)==hashlib.sha256(data).hexdigest()
    with pytest.raises(OSError,match='grew'):native.sha256_stream(io.BytesIO(b'AB'),expected_size=1)
    with pytest.raises(OSError,match='Incomplete'):native.sha256_stream(io.BytesIO(b'A'),expected_size=2)


@pytest.mark.parametrize('drift',[False,True])
def test_windows_path_descriptor_birth_time_split_preserves_same_source_fence(monkeypatch,tmp_path,drift):
    p=tmp_path/'fixture'; data=b'Q'*37;p.write_bytes(data); real_stat=Path.stat; real_fstat=os.fstat
    descriptor_calls=[]
    def shape(info,ctime):
        return SimpleNamespace(st_mode=info.st_mode,st_dev=info.st_dev,st_ino=info.st_ino,
                               st_size=info.st_size,st_mtime_ns=info.st_mtime_ns,
                               st_ctime_ns=ctime,st_birthtime_ns=12345)
    def path_stat(self,*args,**kwargs):
        info=real_stat(self,*args,**kwargs)
        return shape(info,100) if self==p else info
    def descriptor_stat(fd):
        descriptor_calls.append(fd)
        return shape(real_fstat(fd),201 if drift and len(descriptor_calls)==2 else 200)
    monkeypatch.setattr(Path,'stat',path_stat)
    monkeypatch.setattr(module,'os',SimpleNamespace(name='nt',fstat=descriptor_stat))
    monkeypatch.setattr(module,'sys',SimpleNamespace(platform='win32',version_info=(3,12)))
    if drift:
        with pytest.raises(OSError,match='changed while hashing'):module.LlamaCppManagedRuntime._sha256(p)
    else:assert module.LlamaCppManagedRuntime._sha256(p)==hashlib.sha256(data).hexdigest()
    assert len(descriptor_calls)==2


def test_replacement_before_open_never_reads_new_descriptor(monkeypatch,tmp_path):
    p=tmp_path/'fixture'; p.write_bytes(b'A'*37); replacement=tmp_path/'replacement';replacement.write_bytes(b'B'*37)
    real_open=Path.open; witnesses=[]
    def replace_before_open(self,mode='r',*args,**kwargs):
        if self==p and mode=='rb':
            replacement.replace(p); witness=ReadWitness(real_open(self,mode,*args,**kwargs));witnesses.append(witness);return witness
        return real_open(self,mode,*args,**kwargs)
    monkeypatch.setattr(Path,'open',replace_before_open)
    with pytest.raises(OSError,match='changed before hashing'):module.LlamaCppManagedRuntime._sha256(p)
    assert len(witnesses)==1 and witnesses[0].calls==[]


@pytest.mark.skipif(os.name=='nt',reason='POSIX ctime is the direct strong same-source edit observation')
def test_same_size_edit_and_restored_mtime_during_read_rejected(monkeypatch,tmp_path):
    p=tmp_path/'fixture';p.write_bytes(b'A'*(2*M));before=p.stat();mutated=[]
    def change(_requested,count):
        if count==M and not mutated:
            mutated.append(1)
            with p.open('r+b') as out:out.seek(M);out.write(b'B')
            os.utime(p,ns=(before.st_atime_ns,before.st_mtime_ns))
    witnesses=_observe(monkeypatch,p,change)
    with pytest.raises(OSError,match='changed while hashing'):module.LlamaCppManagedRuntime._sha256(p)
    assert mutated==[1] and sum(n for _,n in witnesses[0][0].calls)==2*M
