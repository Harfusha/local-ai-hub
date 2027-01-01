import os

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.repo_tools import RepositoryTools


def _index(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    source = root / "example.py"
    source.write_text("class Child(Base):\n    pass\n", encoding="utf-8")
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    index = CodeIndex(config, RepositoryTools(config))
    assert index.update_file(str(root), "example.py")["success"]
    return index, root, source


def _scoped(index, root, path="example.py"):
    return index.find_implementations(str(root), "Base", path=path)


def _assert_stale(result):
    assert result["status_code"] == 409
    assert result["error_code"] == "indexed_source_unavailable_or_stale"
    assert result["stale"] is True
    assert result["implementations"] == []


def test_scoped_implementations_require_current_source_content(tmp_path):
    index, root, source = _index(tmp_path)
    assert [row["implementer"] for row in _scoped(index, root)["implementations"]] == ["Child"]
    before = source.stat()
    source.write_text("class Child(Vase):\n    pass\n", encoding="utf-8")
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert source.stat().st_size == before.st_size
    assert source.stat().st_mtime_ns == before.st_mtime_ns
    _assert_stale(_scoped(index, root))
    assert index.update_file(str(root), "example.py")["success"]
    assert _scoped(index, root)["implementations"] == []


def test_scoped_implementations_reject_missing_and_outside_source(tmp_path):
    index, root, source = _index(tmp_path)
    outside = tmp_path / "outside.py"
    outside.write_text("class Other(Base):\n    pass\n", encoding="utf-8")
    result = _scoped(index, root, "../outside.py")
    assert result["status_code"] == 400
    assert result["error_code"] == "path_outside_root"
    assert result.get("implementations", []) == []
    source.unlink()
    _assert_stale(_scoped(index, root))


def test_excluded_implementation_stops_before_reading_source(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    index, root, source = _index(tmp_path)
    try:
        api = SimpleNamespace(phase_is_allowed=lambda *_: True, path_is_allowed=lambda *a, **k: False)
        monkeypatch.setattr(index, "_project_config_context", lambda _: (api, SimpleNamespace(settings={})))
        read = Mock(side_effect=AssertionError("excluded source read"))
        monkeypatch.setattr(index.repo_tools, "_read_snapshot", read)
        result = _scoped(index, root, source.name)
        assert result["error_code"] == "project_path_excluded"
        assert result["implementations"] == []
        read.assert_not_called()
    finally:
        index.close()


def test_service_rechecks_source_before_reusing_an_implementation(tmp_path):
    from local_ai_hub.service_coordination import ServiceCoordinationMixin

    index, root, source = _index(tmp_path)
    try:
        service = ServiceCoordinationMixin()
        service.code_index = index
        service._code_index_generation = lambda: 1
        cache = {}

        def cached(key, _root, args, compute):
            identity = (key, repr(args))
            if identity not in cache:
                cache[identity] = compute()
            return cache[identity]

        service._repo_cached = cached
        for path in (None, source.name):
            assert service.code_find_implementations(str(root), "Base", path=path)["count"] == 1
        source.write_text("class Child:\n    pass\n", encoding="utf-8")
        _assert_stale(service.code_find_implementations(str(root), "Base", path=source.name))
        assert service.code_find_implementations(str(root), "Base")["stale"] is True
    finally:
        index.close()
