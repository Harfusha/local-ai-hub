import asyncio
import subprocess
from pathlib import Path

import pytest
import mcp.types as mcp_types

from local_ai_hub import mcp_server
from local_ai_hub.client import HubClient
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.operation_contracts import operation_contract
from tests.agent_fixture_support import bootstrap_project
from tests.test_http_route_operation_acceptance import running_http_hub


def test_rename_contract_does_not_promise_read_only_or_retry():
    contract = operation_contract("local_ai_repo")["actions"]["ast_refactor"]
    assert contract["side_effects"] == "repository_state"
    assert contract["idempotent"] is False and contract["retry_safe"] is False


def test_generate_mocks_cannot_read_outside_repository(tmp_path: Path):
    root = tmp_path / "project"
    (root / "nested").mkdir(parents=True)
    (tmp_path / "outside.py").write_text("class PrivateService:\n    def secret(self): pass\n", encoding="utf-8")
    (root / "service.py").write_text("class Service:\n    def run(self): pass\n", encoding="utf-8")
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    assert engine.generate_mocks(str(root), "service.py", "Service")["success"] is True
    for path in ("nested/../../outside.py", str(tmp_path / "outside.py")):
        result = engine.generate_mocks(str(root), path, "PrivateService")
        assert result["success"] is False, result
        assert "mock_code" not in result and "fixture_code" not in result


def test_source_analysis_cannot_read_outside_repository(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "calc.py").write_text("def positive(x):\n    return x > 0\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("def private(x):\n    return x > 1\n", encoding="utf-8")
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    for analyze in (engine.ast_mutation_test, engine.generate_type_stubs):
        assert analyze(str(root), "calc.py")["success"] is True
        for path in ("../outside.py", str(outside)):
            result = analyze(str(root), path)
            assert result["success"] is False and result["error_code"] == "path_outside_repository", result


def test_repository_invariants_skip_external_resolved_paths(tmp_path: Path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    (root / "safe.py").write_text("x = 1\n", encoding="utf-8")
    linked = root / "linked.py"
    linked.write_text("x = 2\n", encoding="utf-8")
    outside = tmp_path / "outside.py"
    outside.write_text("open('private')\n", encoding="utf-8")
    resolve = Path.resolve

    def resolve_link(path, *args, **kwargs):
        return outside if path == linked else resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve_link)
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.code_invariants(str(root))
    assert result["complete"] is False
    assert {"path": "linked.py", "reason": "path_outside_root"} in result["scan_errors"]
    assert result["files_checked"] == 1 and not result["violations"]


def test_mutation_candidates_from_supplied_diff(tmp_path: Path):
    diff = "--- a/calc.py\n+++ b/calc.py\n@@ -1,2 +1,2 @@\n def positive(x):\n-    return x > 0\n+    return x >= 0\n"
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.ast_mutation_test(str(tmp_path), "", diff=diff)
    assert result["success"] is True and result["complete"] is False
    assert result["mutants"][0]["file"] == "calc.py"
    assert result["mutants"][0]["line"] == 2
    assert result["mutants"][0]["original"] == "GtE" and result["mutants"][0]["mutant"] == "Lt"
    assert not (tmp_path / "calc.py").exists()
    assert engine.ast_mutation_test(str(tmp_path), "", diff="not a diff")["success"] is False
    assert engine.ast_mutation_test(str(tmp_path), "other.py", diff=diff)["error_code"] == "target_not_in_diff"
    assert engine.ast_mutation_test(str(tmp_path), "calc.py", diff=diff)["mutants"] == result["mutants"]


def test_generate_mocks_rejects_external_symlink(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("class PrivateService: pass\n", encoding="utf-8")
    try:
        (root / "linked.py").symlink_to(outside)
    except OSError:
        pytest.skip("Symlink creation unavailable on this host")
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    assert engine.generate_mocks(str(root), "linked.py", "PrivateService")["success"] is False
    result = engine.ast_rename(str(root), "linked.py", "PrivateService", "Changed", apply_changes=True)
    assert result["success"] is False
    assert "PrivateService" in outside.read_text(encoding="utf-8")


def test_rename_cannot_modify_outside_repository(tmp_path: Path):
    root = tmp_path / "project"
    (root / "nested").mkdir(parents=True)
    outside = tmp_path / "outside.py"
    outside.write_text("class PrivateService: pass\n", encoding="utf-8")
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    for path in ("nested/../../outside.py", str(outside)):
        result = engine.ast_rename(str(root), path, "PrivateService", "Changed", apply_changes=True)
        assert result["success"] is False, result
        assert outside.read_text(encoding="utf-8") == "class PrivateService: pass\n"


def test_rename_preflights_syntax_before_writing(tmp_path: Path):
    source = tmp_path / "service.py"
    source.write_bytes(b"class Old:\r\n    pass\r\n")
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.ast_rename(str(tmp_path), "service.py", "Old", "(", apply_changes=True)
    assert result["success"] is False and result["applied"] is False
    assert source.read_bytes() == b"class Old:\r\n    pass\r\n"
    assert not (tmp_path / "__pycache__").exists()


def test_rename_preserves_non_utf8_source(tmp_path: Path):
    source = tmp_path / "service.py"
    original = b"# invalid byte: \xff\nclass Old: pass\n"
    source.write_bytes(original)
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.ast_rename(str(tmp_path), "service.py", "Old", "New", apply_changes=True)
    assert result["success"] is False and source.read_bytes() == original


def test_rename_restores_original_bytes_on_write_failure(tmp_path: Path, monkeypatch):
    first, second = tmp_path / "first.py", tmp_path / "second.py"
    first.write_bytes(b"class Old:\r\n    pass\r\n")
    second.write_bytes(b"from first import Old\r\n")
    originals = {path: path.read_bytes() for path in (first, second)}
    write_bytes = Path.write_bytes
    failed = False

    def fail_second(path, data):
        nonlocal failed
        if path == second and not failed:
            failed = True
            raise OSError("fixture write failure")
        return write_bytes(path, data)

    monkeypatch.setattr(Path, "write_bytes", fail_second)
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.ast_rename(str(tmp_path), "", "Old", "New", apply_changes=True)
    assert result["success"] is False and result["rolled_back"] is True, result
    assert all(path.read_bytes() == original for path, original in originals.items())


def test_rename_preserves_concurrent_edit(tmp_path: Path, monkeypatch):
    source = tmp_path / "service.py"
    source.write_bytes(b"class Old:\r\n    pass\r\n")
    read_bytes, write_bytes = Path.read_bytes, Path.write_bytes
    reads = 0

    def concurrent_read(path):
        nonlocal reads
        if path == source:
            reads += 1
            if reads == 2:
                write_bytes(path, b"# user edit\r\nclass Old: pass\r\n")
        return read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", concurrent_read)
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.ast_rename(str(tmp_path), "service.py", "Old", "New", apply_changes=True)
    assert result["success"] is False and result["applied"] is False
    assert read_bytes(source) == b"# user edit\r\nclass Old: pass\r\n"


def test_rename_rollback_preserves_later_edit(tmp_path: Path, monkeypatch):
    for name in ("first.py", "second.py"):
        (tmp_path / name).write_bytes(b"class Old: pass\n")
    write_bytes = Path.write_bytes
    written = []

    def fail_after_edit(path, data):
        if len(written) == 1:
            write_bytes(written[0], b"# user edit\n")
            written.append(path)
            raise OSError("fixture failure")
        written.append(path)
        return write_bytes(path, data)

    monkeypatch.setattr(Path, "write_bytes", fail_after_edit)
    engine = DeterministicEngine({"server": {"state_dir": str(tmp_path / "state")}})
    result = engine.ast_rename(str(tmp_path), "", "Old", "New", apply_changes=True)
    assert result["outcome_unknown"] is True and result["rolled_back"] is False, result
    assert written[0].read_bytes() == b"# user edit\n"


def test_generate_mocks_scope_through_mcp_http(running_http_hub, tmp_path, monkeypatch):
    base_url, _ = running_http_hub
    root = tmp_path / "project"
    subprocess.run(["git", "init", "--quiet", str(root)], check=True, timeout=15)
    bootstrap_project(root)
    (root / "nested").mkdir()
    (root / "service.py").write_text("class Service:\n    def run(self): pass\n", encoding="utf-8")
    (root / "calc.py").write_text("def positive(x):\n    return x > 0\n", encoding="utf-8")
    (root / "trace.json").write_text('{"traceEvents":[{"name":"render","dur":12}]}', encoding="utf-8")
    (tmp_path / "outside-trace.json").write_text('{"traceEvents":[{"name":"private","dur":42}]}', encoding="utf-8")
    (tmp_path / "outside.py").write_text("class PrivateService:\n    def secret(self): pass\n", encoding="utf-8")
    client = HubClient(config_path=str(tmp_path / "config.toml"), auto_start=False)
    client._http_port = int(base_url.rsplit(":", 1)[1])
    client.base_url = base_url
    posts = []
    original_post = client.post

    def record_post(path, *args, **kwargs):
        posts.append(path)
        return original_post(path, *args, **kwargs)

    monkeypatch.setattr(client, "post", record_post)
    monkeypatch.setattr(mcp_server, "CLIENT", client)
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda _event: None)

    async def call(path, symbol):
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": "generate_mocks", "root": str(root),
                                             "path": path, "query": symbol}))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    async def rename(path, old, new, **options):
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": "ast_refactor", "root": str(root),
                                             "path": path, "old_symbol": old, "new_symbol": new,
                                             "staged": True, **options}))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    async def analyze(action, path, **options):
        request = mcp_types.CallToolRequest(method="tools/call", params=mcp_types.CallToolRequestParams(
            name="local_ai_repo", arguments={"action": action, "root": str(root), "path": path, **options}))
        return (await mcp_server.mcp._mcp_server.request_handlers[mcp_types.CallToolRequest](request)).root

    try:
        good = asyncio.run(call("service.py", "Service")).structuredContent
        assert good["success"] is True and "mock_code" in good, good
        denied = asyncio.run(call("nested/../../outside.py", "PrivateService")).structuredContent
        assert denied["success"] is False and "mock_code" not in denied, denied
        denied_rename = asyncio.run(rename("nested/../../outside.py", "PrivateService", "Changed")).structuredContent
        assert denied_rename["success"] is False, denied_rename
        assert (tmp_path / "outside.py").read_text(encoding="utf-8").startswith("class PrivateService:")
        small = asyncio.run(rename("service.py", "Service", "RenamedService", max_response_tokens=256)).structuredContent
        assert small["operation_not_started"] is True and small["mutation_applied"] is False, small
        assert "class Service:" in (root / "service.py").read_text(encoding="utf-8")
        applied = asyncio.run(rename("service.py", "Service", "RenamedService")).structuredContent
        assert applied["success"] is True and applied["applied"] is True, applied
        assert "class RenamedService:" in (root / "service.py").read_text(encoding="utf-8")
        for action, field in (("mutation_test", "mutants"), ("type_stubs", "stub_content")):
            valid = asyncio.run(analyze(action, "calc.py")).structuredContent
            assert valid["success"] is True and valid.get(field), valid
            denied = asyncio.run(analyze(action, "nested/../../outside.py")).structuredContent
            assert denied["success"] is False and field not in denied, denied
        diff = "--- a/calc.py\n+++ b/calc.py\n@@ -1 +1 @@\n-x = 1\n+x = 1 + 2\n"
        supplied = asyncio.run(analyze("mutation_test", "", diff=diff)).structuredContent
        assert supplied["success"] is True and supplied["mutants"][0]["file"] == "calc.py", supplied
        trace = asyncio.run(analyze("profile_digest", "trace.json")).structuredContent
        assert trace["success"] is True and trace["top_functions"][0]["function"] == "render", trace
        denied_trace = asyncio.run(analyze("profile_digest", "../outside-trace.json")).structuredContent
        assert denied_trace["success"] is False and "top_functions" not in denied_trace, denied_trace
        assert {"/api/code/generate_mocks", "/api/code/ast_rename"} <= set(posts), posts
    finally:
        client.close()
