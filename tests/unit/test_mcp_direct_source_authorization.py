"""Local source operations enforce the same configured root and bound descriptor."""
from __future__ import annotations

import asyncio
import hashlib
import os
from contextlib import contextmanager

import pytest
from local_ai_hub import api_spec_extraction as source_io, mcp_server, source_slice
from local_ai_hub.features import FeatureSet
from local_ai_hub.repository_scope import RepositoryScopeError


def _roots(tmp_path):
    root=tmp_path/"allowed";root.mkdir()
    excluded=tmp_path/"excluded";excluded.mkdir()
    (root/"source.txt").write_bytes(b"first\r\nsecond\rthird\n")
    (excluded/"source.txt").write_bytes(b"SYNTHETIC_EXCLUDED_DECOY\n")
    return root,excluded,{"security":{"allowed_roots":[str(root)]}}


def _link(path,target,directory=False):
    try:path.symlink_to(target,target_is_directory=directory)
    except OSError as exc:
        if os.name=="nt" and getattr(exc,"winerror",None)==1314:pytest.skip("Windows symlink fixture requires privilege")
        raise


@pytest.mark.parametrize("tool", ["local_ai_repo","local_ai_artifact"])
def test_source_mcp_authority_and_exact_local_read_without_http(tmp_path, monkeypatch, tool):
    root,excluded,cfg=_roots(tmp_path)
    monkeypatch.setattr(mcp_server,"FEATURES",FeatureSet({}))
    monkeypatch.setattr(mcp_server,"CFG",{**mcp_server.CFG,**cfg})
    monkeypatch.setattr(mcp_server,"_workspace",str(excluded))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER,"record",lambda *_a,**_kw:None)
    monkeypatch.setattr(mcp_server.CLIENT,"post",lambda *_a,**_kw:pytest.fail("direct source should not send HTTP"))
    opened=[];original_open=source_io._open_api_source
    def observed_open(base,identity,target):
        opened.append(str(target));return original_open(base,identity,target)
    monkeypatch.setattr(source_io,"_open_api_source",observed_open)
    args={"action":"source","root":str(root),"path":"source.txt","line_start":1,"line_end":3,"max_chars":512}
    _,page=asyncio.run(mcp_server.mcp.call_tool(tool,args))
    assert page["success"] is True and page["text"]=="first\r\nsecond\rthird\n"
    assert page["file_sha256"]==hashlib.sha256((root/"source.txt").read_bytes()).hexdigest()
    assert opened==[str(root/"source.txt")]
    for wrong,code in ((str(excluded),403),(str(root)+"\x00",400),(str(tmp_path/"missing"),400),("D:relative",400),("~/relative",400),(".",400)):
        _,denied=asyncio.run(mcp_server.mcp.call_tool(tool,{**args,"root":wrong}))
        assert denied["success"] is False and denied["status_code"]==code,denied
        assert "text" not in denied and "file_sha256" not in denied
    assert opened==[str(root/"source.txt")]
    monkeypatch.setattr(mcp_server,"CFG",{**mcp_server.CFG,"security":{"allowed_roots":[]}})
    _,denied=asyncio.run(mcp_server.mcp.call_tool(tool,args))
    assert denied["success"] is False and denied["status_code"]==403
    assert opened==[str(root/"source.txt")]


def test_bound_source_preserves_allowed_child_alias_but_denies_root_alias(tmp_path):
    root,excluded,cfg=_roots(tmp_path)
    alias=root/"alias.txt";_link(alias,root/"source.txt")
    outside=root/"outside.txt";_link(outside,excluded/"source.txt")
    root_alias=tmp_path/"alias-root";_link(root_alias,root,directory=True)
    binding=source_slice.authorize_source_root(cfg,str(root))
    allowed=source_slice.read_source_slice(binding,"alias.txt",line_end=3)
    assert allowed["success"] is True and allowed["relative_path"]=="source.txt"
    denied=source_slice.read_source_slice(binding,"outside.txt",line_end=1)
    assert denied["success"] is False and "text" not in denied
    with pytest.raises(RepositoryScopeError,match="symlinks or junctions"):
        source_slice.authorize_source_root(cfg,str(root_alias))


def test_replaced_bound_root_never_opens_source(tmp_path,monkeypatch):
    root,excluded,cfg=_roots(tmp_path)
    binding=source_slice.authorize_source_root(cfg,str(root))
    root.rename(tmp_path/"old-root");root.mkdir();(root/"source.txt").write_text("replacement")
    monkeypatch.setattr(source_io,"_open_api_source",lambda *_a:pytest.fail("root replacement must not open"))
    result=source_slice.read_source_slice(binding,"source.txt",line_end=1)
    assert result["success"] is False and "text" not in result


def test_replaced_descriptor_is_rejected_before_one_byte(tmp_path,monkeypatch):
    root,excluded,cfg=_roots(tmp_path)
    binding=source_slice.authorize_source_root(cfg,str(root))
    original_fdopen=source_slice.os.fdopen;reads=[]
    class Spy:
        def __init__(self,stream):self.stream=stream
        def fileno(self):return self.stream.fileno()
        def read(self,size):reads.append(size);return self.stream.read(size)
    @contextmanager
    def observed_fdopen(*args,**kwargs):
        with original_fdopen(*args,**kwargs) as stream:yield Spy(stream)
    monkeypatch.setattr(source_slice.os,"fdopen",observed_fdopen)
    monkeypatch.setattr(source_io,"_open_api_source",lambda *_a:os.open(excluded/"source.txt",os.O_RDONLY))
    result=source_slice.read_source_slice(binding,"source.txt",line_end=1)
    assert result["success"] is False and "text" not in result and reads==[]


def test_replaced_ancestor_redirect_is_rejected_before_read(tmp_path,monkeypatch):
    root,excluded,cfg=_roots(tmp_path)
    nested=root/"nested";nested.mkdir();(nested/"source.txt").write_text("same initial")
    binding=source_slice.authorize_source_root(cfg,str(root));original_open=source_io._open_api_source
    reads=[];original_fdopen=source_slice.os.fdopen
    class Spy:
        def __init__(self,stream):self.stream=stream
        def fileno(self):return self.stream.fileno()
        def read(self,size):reads.append(size);return self.stream.read(size)
    @contextmanager
    def observed_fdopen(*args,**kwargs):
        with original_fdopen(*args,**kwargs) as stream:yield Spy(stream)
    def swap(base,identity,target):
        nested.rename(root/"old-nested");_link(nested,excluded,directory=True)
        return original_open(base,identity,target)
    monkeypatch.setattr(source_io,"_open_api_source",swap)
    monkeypatch.setattr(source_slice.os,"fdopen",observed_fdopen)
    result=source_slice.read_source_slice(binding,"nested/source.txt",line_end=1)
    assert result["success"] is False and "text" not in result and reads==[]
