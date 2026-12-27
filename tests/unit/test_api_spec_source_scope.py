"""API extraction may only report routes from verified, bounded root sources."""
from __future__ import annotations

import asyncio
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import api_spec_extraction as api
from local_ai_hub.agent_diagnostics import project_agent_response
from local_ai_hub.cache import SQLiteCache, SingleFlightCache, stable_hash
from local_ai_hub.services import LocalAIServices


def _route(path: Path, url: str) -> None:
    path.write_text(f"@app.get('{url}')\ndef handler():\n    pass\n", encoding="utf-8")


def _link(path: Path, target: Path, *, directory: bool = False) -> None:
    try:
        path.symlink_to(target, target_is_directory=directory)
    except OSError as exc:
        if os.name == "nt" and getattr(exc, "winerror", None) == 1314:
            pytest.skip("Windows symlink fixture requires developer mode or SeCreateSymbolicLinkPrivilege")
        raise


def _paths(result: dict) -> list[str]:
    return [endpoint["path"] for endpoint in result["endpoints"]]


@pytest.mark.parametrize("kind", ["leaf", "static", "registry"])
def test_private_linked_sources_never_publish_routes(tmp_path, kind):
    root = tmp_path / "repo"
    foreign = tmp_path / "foreign"
    root.mkdir(); foreign.mkdir()
    _route(root / "inside.py", "/inside")
    if kind == "leaf":
        _route(foreign / "outside.py", "/outside-python")
        (foreign / "outside.js").write_text("app.get('/outside-js', handler);", encoding="utf-8")
        (foreign / "outside.php").write_text("<?php\nRoute::get('/outside-php', 'Controller@index');", encoding="utf-8")
        (foreign / "outside.html").write_text('<form action="/outside-html" method="post"></form>', encoding="utf-8")
        for suffix in ("py", "js", "php", "html"):
            _link(root / f"linked.{suffix}", foreign / f"outside.{suffix}")
        _link(root / "linked-directory", foreign, directory=True)
    elif kind == "static":
        (foreign / "openapi.json").write_text(json.dumps({"paths": {"/outside-static": {"get": {}}}}), encoding="utf-8")
        _link(root / "openapi.json", foreign / "openapi.json")
    else:
        (foreign / "http_route_registry.py").write_text(
            "API_ROUTE_REGISTRIES_AUTHORITATIVE = True\nGET_ROUTE_REGISTRY=(RouteRule('outside', frozenset(('/outside-registry',))),)\n",
            encoding="utf-8")
        (root / "src").mkdir()
        _link(root / "src/local_ai_hub", foreign, directory=True)
    result = api.extract_api_spec(str(root))
    assert result["success"] and _paths(result) == ["/inside"]
    assert result["total_endpoints"] == 1 and result["coverage_complete"] is False
    assert result["coverage"]["complete"] is False
    assert result["coverage"]["scope"] == "supported_static_route_sources"
    assert "linked_source_skipped" in result["coverage"]["incomplete_reasons"]
    assert project_agent_response(result, enabled=False)["coverage"] == result["coverage"]


def test_oversized_and_special_sources_are_not_opened(tmp_path, monkeypatch):
    root = tmp_path / "repo"; root.mkdir()
    _route(root / "inside.py", "/inside")
    (root / "broken.py").write_text("def broken(:\n", encoding="utf-8")
    oversized = root / "oversized.py"
    with oversized.open("wb") as stream:
        stream.truncate(api._API_SPEC_MAX_SOURCE_BYTES + 1)
    fifo = root / "pipe.py"
    if hasattr(os, "mkfifo"):
        os.mkfifo(fifo)
    opens = []
    original_open = api._open_api_source
    def checked_open(base, identity, path):
        assert path not in {oversized, fifo}
        opens.append(path.name)
        return original_open(base, identity, path)
    monkeypatch.setattr(api, "_open_api_source", checked_open)
    result = api.extract_api_spec(str(root))
    assert _paths(result) == ["/inside"] and opens == ["broken.py", "inside.py"]
    assert result["coverage_complete"] is False and result["coverage"]["files_read"] == 2
    assert "source_byte_limit" in result["coverage"]["incomplete_reasons"]
    assert "source_parse_error" in result["coverage"]["incomplete_reasons"]
    if fifo.exists():
        assert "non_regular_source_skipped" in result["coverage"]["incomplete_reasons"]
        assert result["coverage"]["skipped_files"] == 3


def test_replaced_descriptor_is_rejected_before_one_byte_is_read(tmp_path, monkeypatch):
    root = tmp_path / "repo"; root.mkdir()
    source = root / "routes.py"; _route(source, "/first")
    original_open = api._open_api_source
    original_fdopen = api.os.fdopen
    read_calls = []
    class ReadSpy:
        def __init__(self, stream): self.stream = stream
        def __enter__(self): self.stream.__enter__(); return self
        def __exit__(self, *args): return self.stream.__exit__(*args)
        def fileno(self): return self.stream.fileno()
        def read(self, size): read_calls.append(size); return self.stream.read(size)
    def open_replacement(base, identity, path):
        assert path == source
        replacement = root / "replacement"
        _route(replacement, "/not-the-observed-source")
        os.replace(replacement, source)
        return original_open(base, identity, path)
    monkeypatch.setattr(api, "_open_api_source", open_replacement)
    monkeypatch.setattr(api.os, "fdopen", lambda fd, mode: ReadSpy(original_fdopen(fd, mode)))
    result = api.extract_api_spec(str(root))
    assert _paths(result) == [] and read_calls == []
    assert result["coverage_complete"] is False and result["_cacheable"] is False
    assert result["coverage"]["incomplete_reasons"] == ["source_identity_changed"]


def test_optional_spec_disappearance_is_not_silently_complete(tmp_path, monkeypatch):
    root = tmp_path / "repo"; root.mkdir(); _route(root / "inside.py", "/inside")
    source = root / "openapi.json"
    source.write_text('{"paths":{"/first":{"get":{}}}}', encoding="utf-8")
    original = api._open_api_source
    def disappear(base, identity, path):
        if path == source:
            source.unlink()
        return original(base, identity, path)
    monkeypatch.setattr(api, "_open_api_source", disappear)
    result = api.extract_api_spec(str(root))
    assert _paths(result) == ["/inside"] and result["coverage_complete"] is False
    assert result["coverage"]["incomplete_reasons"] == ["source_identity_changed"]
    assert result["_cacheable"] is False


@pytest.mark.parametrize("authoritative", [True, False])
def test_registry_authority_and_routes_use_one_read_and_parse(tmp_path, monkeypatch, authoritative):
    root = tmp_path / "repo"; root.mkdir(); _route(root / "ordinary.py", "/ordinary")
    registry = root / "src/local_ai_hub/http_route_registry.py"; registry.parent.mkdir(parents=True)
    registry.write_text(f"API_ROUTE_REGISTRIES_AUTHORITATIVE = {authoritative!r}\n"
        "GET_ROUTE_REGISTRY=(RouteRule('owned', frozenset(('/registry',))),)\n", encoding="utf-8")
    original_read = api._read_api_source; original_parse = api.ast.parse
    reads = []; parses = []
    def read(base, identity, path, **kwargs):
        text = original_read(base, identity, path, **kwargs)
        reads.append(path.name); return text
    def parse(source, *args, **kwargs):
        if isinstance(source, str) and "API_ROUTE_REGISTRIES_AUTHORITATIVE" in source:
            parses.append(True)
        return original_parse(source, *args, **kwargs)
    monkeypatch.setattr(api, "_read_api_source", read)
    monkeypatch.setattr(api.ast, "parse", parse)
    result = api.extract_api_spec(str(root))
    assert _paths(result) == (["/registry"] if authoritative else ["/ordinary", "/registry"])
    assert reads.count("http_route_registry.py") == len(parses) == 1
    assert result["coverage_complete"] is True
    assert result["coverage"]["files_read"] == (1 if authoritative else 2)
    assert result["coverage"]["scope"] == ("authoritative_registry" if authoritative else "supported_static_route_sources")
    assert result["coverage"]["skipped_files"] == 0


def test_api_spec_cache_scope_revision_rejects_old_page_and_reuses_current(tmp_path):
    root = tmp_path / "repo"; root.mkdir(); _route(root / "inside.py", "/inside")
    storage = SQLiteCache(tmp_path / "cache.sqlite", "test-spec", ttl_seconds=3600)
    flight = SingleFlightCache(storage)
    service = object.__new__(LocalAIServices)
    service.repo_flight = flight
    service._touch_project = lambda _root: None
    service._repo_cache_state = lambda _root: {"fingerprint": "same-verified-fixture"}
    scans = []
    service.deterministic = SimpleNamespace(extract_api_spec=lambda root_arg, framework:
        scans.append(root_arg) or api.extract_api_spec(root_arg, framework))
    old_key = stable_hash({"op": "det:extract-api-spec", "root": str(root.resolve()),
        "state": "same-verified-fixture", "params": {"framework": None}})
    stale = {"success": True, "total_endpoints": 1, "endpoints": [{"path": "/old-unverified"}]}
    assert flight.get_or_compute(old_key, lambda: stale)[0] == stale
    first = service.extract_api_spec(str(root)); second = service.extract_api_spec(str(root))
    assert _paths(first) == _paths(second) == ["/inside"] and len(scans) == 1
    assert first["cache_hit"] is False and second["cache_hit"] is True
    assert flight.get_or_compute(old_key, lambda: pytest.fail("must retain old derived key"))[0] == stale


def test_reparse_metadata_is_not_treated_as_an_ordinary_file():
    assert api._linked_stat(SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400))
    assert not api._linked_stat(SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0))


def test_root_identity_replaced_is_rejected_without_open(tmp_path, monkeypatch):
    root = tmp_path / "repo"; root.mkdir(); _route(root / "routes.py", "/old")
    root_identity = api._directory_identity(root.lstat())
    root.rename(tmp_path / "old-root")
    root.mkdir(); _route(root / "routes.py", "/replacement")
    monkeypatch.setattr(api, "_open_api_source", lambda *_args: pytest.fail("replaced root must not open"))
    with pytest.raises(api._SkippedApiSource, match="repository_identity_changed"):
        api._read_api_source(root, root_identity, root / "routes.py")


@pytest.mark.skipif(os.name == "nt" or not hasattr(os, "O_NOFOLLOW") or os.open not in os.supports_dir_fd,
                    reason="requires POSIX directory-fd/no-follow traversal")
def test_ancestor_replaced_with_link_cannot_pass_openat(tmp_path, monkeypatch):
    root = tmp_path / "repo"; root.mkdir(); local = root / "nested"; local.mkdir()
    foreign = tmp_path / "foreign"; foreign.mkdir()
    _route(local / "routes.py", "/original"); _route(foreign / "routes.py", "/outside")
    identity = api._directory_identity(root.lstat())
    original_open = api._open_api_source
    def swap(base, root_identity, path):
        local.rename(root / "moved")
        _link(local, foreign, directory=True)
        return original_open(base, root_identity, path)
    monkeypatch.setattr(api, "_open_api_source", swap)
    with pytest.raises(OSError):
        api._read_api_source(root, identity, local / "routes.py")


def test_static_route_coverage_retains_zeroes_but_not_untrusted_metadata():
    result = {"success": True, "total_endpoints": 0, "endpoints": [], "coverage_complete": False,
              "coverage": {"scope": "supported_static_route_sources", "complete": False,
                           "files_read": 0, "skipped_files": 1, "skipped_directories": 0,
                           "incomplete_reasons": ["linked_source_skipped"], "raw_path": "private"}}
    public = project_agent_response(result, enabled=False)["coverage"]
    assert public == {k:v for k,v in result["coverage"].items() if k != "raw_path"}
    result["coverage"]["incomplete_reasons"] = ["private-untrusted-reason"]
    assert "incomplete_reasons" not in project_agent_response(result, enabled=False)["coverage"]
