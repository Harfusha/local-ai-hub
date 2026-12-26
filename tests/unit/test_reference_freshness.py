import os
from types import SimpleNamespace

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.service_coordination import ServiceCoordinationMixin


def test_scoped_references_reject_stale_source_without_reindexing(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "module.py"
    source.write_text("def helper(): return 1\ndef caller(): return helper()\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_file(str(root), "module.py")["success"]
    fresh = index.find_referencing_symbols(str(root), "helper", path="module.py")
    assert fresh["success"] and fresh["references_count"] == 1
    assert index.get_symbols_overview(str(root), "module.py")["success"]
    assert index.find_symbol(str(root), "helper", relative_path="module.py")["success"]
    with monkeypatch.context() as patch:
        patch.setattr(index, "_file_stat_is_current", lambda *_: False)
        assert not index.find_referencing_symbols(str(root), "helper", path="module.py")["success"]
    original_stat = source.stat()
    source.write_text("def otherx(): return 1\ndef caller(): return otherx()\n", encoding="utf-8")
    os.utime(source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    assert source.stat().st_size == original_stat.st_size
    assert not index.get_symbols_overview(str(root), "module.py")["success"]
    assert not index.find_symbol(str(root), "helper", relative_path="module.py")["success"]
    assert not index.find_referencing_symbols(str(root), "helper", path="module.py")["success"]
    source.write_text("def helper(): return 1\ndef caller(): return helper() + helper()\n", encoding="utf-8")
    stale = index.find_referencing_symbols(str(root), "helper", path="module.py")
    assert not stale["success"] and stale["stale"] and not stale["reindex_scheduled"]
    assert stale["error_code"] == "indexed_source_unavailable_or_stale"
    assert not index.get_symbols_overview(str(root), "module.py")["success"]
    assert not index.find_symbol(str(root), "helper", relative_path="module.py")["success"]
    # Explicit reindexing in this isolated repository restores usable results.
    assert index.update_file(str(root), "module.py")["success"]
    restored = index.find_referencing_symbols(str(root), "helper", path="module.py")
    assert restored["success"] and restored["references_count"] == 2
    assert index.get_symbols_overview(str(root), "module.py")["success"]
    escaped = index.find_referencing_symbols(str(root), "helper", path="../outside.py")
    assert escaped["error_code"] == "path_outside_root"


def test_scoped_reference_service_does_not_reuse_cached_results():
    index = SimpleNamespace(find_referencing_symbols=lambda root, symbol, path: {"path": path})
    service = SimpleNamespace(code_index=index)
    assert ServiceCoordinationMixin.code_find_referencing_symbols(service, "root", "helper", "module.py") == {"path": "module.py"}
