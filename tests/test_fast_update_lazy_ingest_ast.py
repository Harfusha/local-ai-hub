from contextlib import closing
import hashlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from local_ai_hub import preprocess_ingest
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.code_index_demand import one_hop_related_files


def _preprocessor(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    cfg = {"server": {"state_dir": str(tmp_path / "state")},
           "preprocessing": {"enabled": True, "fs_watcher_enabled": False}}
    tools = RepositoryTools(cfg)
    det = MagicMock()
    det.update_file.return_value = {"success": True}
    index = MagicMock()
    index.update_file.return_value = {"success": True}
    rag = SimpleNamespace(workspace_id=lambda *_: "test_workspace")
    prep = ProjectPreprocessor(cfg, MagicMock(), rag, MagicMock(), MagicMock(), tools,
                              deterministic=det, code_index=index)
    assert prep.register(str(root))["success"]
    return root, prep, tools, det, index


@pytest.mark.parametrize("given_buffer,deferred,raw", [
    (False, True, b"from . import sibling\r\nvalue = 1\r\n"),
    (False, False, b"from . import sibling\nvalue = 2\n"),
    (True, False, "from . import sibling\nvalue = 'čtyři 🚀'\n".encode()),
    (True, True, b"from . import sibling\nvalue = 3\n"),
])
def test_actual_fast_update_is_text_only_until_demand(tmp_path, monkeypatch, given_buffer, deferred, raw):
    root, prep, tools, det, index = _preprocessor(tmp_path)
    try:
        pkg = root / "pkg"
        pkg.mkdir()
        rel = "pkg/main.py"
        (pkg / "main.py").write_bytes(raw)
        (pkg / "sibling.py").write_text("value = 1\n")
        text = raw.decode()
        digest = hashlib.sha256(raw).hexdigest()
        parse_calls = []
        real_parse = preprocess_ingest.ast.parse
        def counted(source, *args, **kwargs):
            if source == text:
                parse_calls.append(source)
            return real_parse(source, *args, **kwargs)
        monkeypatch.setattr(preprocess_ingest.ast, "parse", counted)
        result = prep.fast_update_file(str(root), rel, content=text if given_buffer else None,
                                       defer_derived=deferred)
        assert result["success"] and result["deterministic_updated"] and result["code_index_updated"]
        assert result["content_hash"] == digest
        det.update_file.assert_called_once_with(str(root), rel, digest)
        index.update_file.assert_called_once_with(str(root), rel)
        item = prep.ingest_cache.get(rel, root=str(root), content_hash=digest)
        assert item is not None
        assert item.text == text and item.lines == tuple(text.splitlines())
        assert item.size_bytes == len(raw) and item.content_hash == digest
        assert item.ast_tree is None and not item.ast_attempted and not parse_calls
        with closing(prep._connect()) as con:
            row = con.execute("SELECT content_hash,size FROM file_refs WHERE root=? AND path=?",(str(root),rel)).fetchone()
            assert tuple(row) == (digest,len(raw))
            row = con.execute("SELECT content_hash,text,text_origin FROM source_index WHERE root=? AND path=?",(str(root),rel)).fetchone()
            assert tuple(row) == (digest,text,"source")
        # Demand still parses the exact cached text once and resolves the
        # actual Python import without asking the repository reader for bytes.
        def no_reopen(*a, **k):
            pytest.fail("demand must reuse exact cached fast-path source")
        monkeypatch.setattr(tools, "_read_snapshot", no_reopen)
        for _ in range(2):
            assert one_hop_related_files(root,[rel],{rel,"pkg/sibling.py"},tools,
                                         ingest_cache=prep.ingest_cache)==["pkg/sibling.py"]
        assert item.ast_tree is not None and item.ast_attempted
        assert parse_calls == [text]
    finally:
        prep.close()


def test_explicit_put_default_eager_preserved(tmp_path, monkeypatch):
    cache = preprocess_ingest.SinglePassIngestCache()
    calls = []
    real_parse = preprocess_ingest.ast.parse
    monkeypatch.setattr(preprocess_ingest.ast,"parse",lambda text,*a,**kw:(calls.append(text),real_parse(text,*a,**kw))[1])
    cache.put("a.py", "x = 1\n", root=str(tmp_path))
    item = cache.get("a.py",root=str(tmp_path))
    assert item.ast_tree is not None and item.ast_attempted
    assert calls == ["x = 1\n"]


def test_lazy_non_python_does_not_spuriously_parse(tmp_path, monkeypatch):
    cache = preprocess_ingest.SinglePassIngestCache()
    calls = []
    real_parse = preprocess_ingest.ast.parse
    monkeypatch.setattr(preprocess_ingest.ast,"parse",lambda text,*a,**kw:(calls.append(text),real_parse(text,*a,**kw))[1])
    cache.put("a.txt", "some things", root=str(tmp_path), parse_ast=False)
    item = cache.get_with_ast("a.txt",root=str(tmp_path))
    assert item.ast_tree is None and item.ast_attempted
    assert calls == []


def test_lazy_malformed_python_attempts_only_once_through_cache(tmp_path, monkeypatch):
    cache = preprocess_ingest.SinglePassIngestCache()
    calls = []
    source = "def failed(:\n"
    real_parse = preprocess_ingest.ast.parse
    monkeypatch.setattr(preprocess_ingest.ast,"parse",lambda text,*a,**kw:(calls.append(text),real_parse(text,*a,**kw))[1])
    cache.put("bad.py",source,root=str(tmp_path),parse_ast=False)
    item = cache.get("bad.py",root=str(tmp_path))
    assert item.ast_tree is None and not item.ast_attempted and calls == []
    for _ in range(2):
        assert cache.get_with_ast("bad.py",root=str(tmp_path)) is item
    assert item.ast_tree is None and item.ast_attempted and calls == [source]


def test_oversized_raw_put_rejects_before_ast_materialization(monkeypatch):
    cache = preprocess_ingest.SinglePassIngestCache(max_bytes=8)
    source = "x = 1\n" * 100
    calls = []
    real_parse = preprocess_ingest.ast.parse
    def counted(text,*a,**kw):
        if text == source:
            calls.append(text)
        return real_parse(text,*a,**kw)
    monkeypatch.setattr(preprocess_ingest.ast,"parse",counted)
    cache.put("large.py",source)
    assert len(cache) == 0
    assert calls == []


def test_lazy_seed_replacement_cannot_return_old_ast(tmp_path, monkeypatch):
    cache = preprocess_ingest.SinglePassIngestCache()
    first = "x = 1\n"; second = "x = 2\n"
    cache.put("a.py",first, root=str(tmp_path), parse_ast=False)
    old = cache.get("a.py",root=str(tmp_path))
    old_hash=hashlib.sha256(first.encode()).hexdigest()
    new_hash=hashlib.sha256(second.encode()).hexdigest()
    real_parse = preprocess_ingest.ast.parse
    def replace_in_parse(text,*a,**kw):
        if text == first:
            cache.put("a.py",second, root=str(tmp_path), parse_ast=False)
        return real_parse(text,*a,**kw)
    monkeypatch.setattr(preprocess_ingest.ast,"parse",replace_in_parse)
    assert cache.get_with_ast("a.py", root=str(tmp_path), content_hash=old_hash) is None
    newer = cache.get_with_ast("a.py", root=str(tmp_path), content_hash=new_hash)
    assert newer is not old and newer.text == second and newer.ast_tree.body[0].value.value == 2
