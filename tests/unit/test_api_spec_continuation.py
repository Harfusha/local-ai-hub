"""One retained API extraction has a bounded, exact and cache-only cursor."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub import mcp_server
from local_ai_hub.api_spec_extraction import extract_api_spec
from local_ai_hub.api_spec_page import api_spec_page_prefix, valid_api_spec_page
from local_ai_hub.cache import SQLiteCache, SingleFlightCache
from local_ai_hub.operation_contracts import (operation_input_schema, operation_tool_input_schema,
    validate_operation_arguments)
from local_ai_hub.process_utils import canonical_path
from local_ai_hub.repo_state import RepoStateTracker
from local_ai_hub.services import LocalAIServices
from tests.api_spec_test_support import api_spec_fixture_post


def _service(tmp_path):
    root = tmp_path / "repo"; root.mkdir()
    (root / "routes.py").write_text("\n".join(f"@app.get('/r/{i}')\ndef h{i}():pass" for i in range(30)), encoding="utf-8")
    storage = SQLiteCache(tmp_path / "cache.sqlite", "api-spec", ttl_seconds=3600)
    service = object.__new__(LocalAIServices); service.repo_cache = storage
    service.repo_flight = SingleFlightCache(storage)
    service.preprocessor = None; service.repo_state = RepoStateTracker({})
    scans = []; probes = []; tracker = service.repo_state
    original_probe = tracker._probe
    def probe(*args):
        probes.append(True); return original_probe(*args)
    tracker._probe = probe
    service.deterministic = SimpleNamespace(extract_api_spec=lambda root_arg, framework:
        scans.append(root_arg) or extract_api_spec(root_arg, framework))
    return service, str(root.resolve()), storage, scans, probes


def test_retained_snapshot_never_probes_after_hot_ttl_eviction_and_invalidation(tmp_path):
    service, root, storage, scans, probes = _service(tmp_path)
    initial = service.extract_api_spec(root, limit=7)
    assert initial["returned_count"] == 7 and valid_api_spec_page(initial)
    assert len(scans) == len(probes) == 1 and initial["next_offset"] == 7
    revision = initial["inventory_revision"]
    service.repo_state.cache.delete(canonical_path(root))
    second = service.extract_api_spec(root, limit=7, offset=7, expected_revision=revision)
    assert valid_api_spec_page(second) and second["next_offset"] == 14
    assert len(scans) == len(probes) == 1
    service.repo_state.invalidate(root)
    stale = service.extract_api_spec(root, limit=7, offset=7, expected_revision=revision)
    assert stale["status_code"] == 409 and stale["error_code"] == "stale_api_spec_snapshot"
    assert len(scans) == len(probes) == 1
    assert "endpoints" not in stale


def test_known_degraded_or_inflight_record_cannot_authorize_old_key(tmp_path):
    service, root, _storage, scans, probes = _service(tmp_path)
    first = service.extract_api_spec(root, limit=1)
    tracker = service.repo_state; key = canonical_path(root)
    with tracker._root_flight(key):
        assert tracker.last_cache_observation(root) is None
        assert service.extract_api_spec(root, limit=1, offset=1,
            expected_revision=first["inventory_revision"])["status_code"] == 409
    with tracker._lock:
        tracker._slow_until[key] = 0.0  # Known degraded observation, even after cooldown.
    assert service.extract_api_spec(root, limit=1, offset=1,
        expected_revision=first["inventory_revision"])["status_code"] == 409
    assert len(scans) == len(probes) == 1


def test_failed_persistence_never_advertises_continuation_and_never_rescans(tmp_path, monkeypatch):
    service, root, storage, scans, probes = _service(tmp_path)
    monkeypatch.setattr(storage, "set", lambda *a, **kw: False)
    first = service.extract_api_spec(root, limit=3)
    assert valid_api_spec_page(first) and first["has_more"] is True
    assert first["snapshot_retained"] is False and first["next_offset"] is None
    assert first["continuation_reason"] == "snapshot_not_retained"
    old = service.extract_api_spec(root, limit=3, offset=3, expected_revision=first["inventory_revision"])
    assert old["status_code"] == 409 and len(scans) == len(probes) == 1


def test_window_retains_truthful_has_more_without_impossible_cursor(tmp_path):
    post = api_spec_fixture_post({"paths": {}, "endpoints": [
        {"method": "GET", "path": f"/r/{i}"} for i in range(2050)]})
    end = post("/api/repo/api_spec", {"root":str(tmp_path), "offset":2047, "limit":1})
    assert valid_api_spec_page(end) and end["returned_count"] == 1
    assert end["has_more"] is True and end["next_offset"] is None
    assert end["continuation_available"] is False and end["continuation_reason"]=="page_window_limit"
    middle = post("/api/repo/api_spec", {"root":str(tmp_path), "offset":20, "limit":5})
    prefix=api_spec_page_prefix(middle,2,omit_paths=True)
    assert valid_api_spec_page(prefix) and prefix["next_offset"]==22
    assert prefix["endpoints"]==middle["endpoints"][:2]


@pytest.mark.parametrize("variant", ["full", "compact", "focused"])
def test_api_spec_paging_schema_matches_canonical_dispatch(variant):
    schema=(operation_input_schema("local_ai_repo","api_spec") if variant=="focused" else
            operation_tool_input_schema("local_ai_repo",compact=variant=="compact"))
    validator=Draft202012Validator(schema)
    valid=[{}, {"limit":1}, {"offset":0,"expected_revision":"a"*64},
           {"limit":200,"offset":25,"expected_revision":"a"*64}]
    invalid=[{"offset":1}, {"offset":1,"expected_revision":None},
             {"expected_revision":"bad"}, {"limit":201}, {"limit":True}, {"offset":-1}]
    for value, expected in [(x,True) for x in valid]+[(x,False) for x in invalid]:
        args={"action":"api_spec","root":"/fixture",**value}
        assert validator.is_valid(args) is expected, (variant,args)
        assert (validate_operation_arguments("local_ai_repo","api_spec",args) is None) is expected
    assert validate_operation_arguments("local_ai_repo","api_spec", {
        "action":"api_spec","root":"/fixture","offset":2047,"limit":2,"expected_revision":"a"*64})


@pytest.mark.parametrize("alter", ["root", "framework", "offset", "limit", "revision", "legacy", "row", "coverage"])
def test_mcp_rejects_malformed_or_different_page_before_return(tmp_path, monkeypatch, alter):
    monkeypatch.setattr(mcp_server.FEATURES,"repo",True)
    calls=[];post=api_spec_fixture_post({"paths":{},"endpoints":[{"method":"GET","path":"/x"}]})
    def mismatched(path,args,**kw):
        if path != "/api/repo/api_spec":
            return {"success": True}  # Existing instrumentation, not a second API extraction.
        calls.append(path);page=post(path,args,**kw)
        if alter=="legacy":return {"success":True,"endpoints":page["endpoints"],"total_endpoints":1}
        if alter=="row":page["endpoints"][0].pop("file")
        elif alter=="coverage":page["coverage"]["raw_secret"]="not public"
        else:
            field,value={"root":("root",str(tmp_path/"elsewhere")),"framework":("framework","fastapi"),
              "offset":("offset",1),"limit":("limit",2),"revision":("inventory_revision","f"*64)}[alter]
            page[field]=value
        return page
    monkeypatch.setattr(mcp_server.CLIENT,"post",mismatched)
    args={"action":"api_spec","root":str(tmp_path),"limit":1}
    if alter=="revision":args["expected_revision"]="e"*64
    _,page=asyncio.run(mcp_server.mcp.call_tool("local_ai_repo",args))
    assert page.get("success") is False and page.get("status_code")==502, page
    assert "endpoints" not in page and "raw_secret" not in json.dumps(page) and len(calls)==1


def test_malformed_absolute_root_never_falls_back_to_cwd(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server.FEATURES,"repo",True)
    def post(path, *_args, **_kwargs):
        # A previous test's asynchronous accounting batch can still arrive;
        # it is neither an API-spec call nor its dispatch. Reject everything else.
        if path == "/api/telemetry/tool-accounting":
            return {"success": True}
        pytest.fail("must not dispatch")
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *_a, **_kw: None)
    monkeypatch.setattr(mcp_server.CLIENT,"post",post)
    monkeypatch.setattr(mcp_server,"canonical_root",lambda *_a: (_ for _ in ()).throw(OSError("unresolved")))
    _,page=asyncio.run(mcp_server.mcp.call_tool("local_ai_repo",{"action":"api_spec","root":str(tmp_path)}))
    assert page.get("success") is False and page.get("status_code")==400
