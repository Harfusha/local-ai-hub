"""Deferred registered-MCP regressions; no live Hub/model dependencies."""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import source_slice
from local_ai_hub.source_slice import MAX_SOURCE_BYTES, locate_source_quotes, read_source_slice


@pytest.mark.parametrize("name", [".env", ".env.production", "id_ed25519"])
def test_source_excerpts_exclude_local_credentials(tmp_path, name):
    (tmp_path / name).write_text("synthetic credential", encoding="utf-8")
    result = source_slice.read_source_document(str(tmp_path), name)
    assert result["success"] is False
    assert "text" not in result


def test_source_excerpts_allow_environment_templates(tmp_path):
    (tmp_path / ".env.example").write_text("TOKEN=example\n", encoding="utf-8")
    assert source_slice.read_source_document(str(tmp_path), ".env.example")["success"] is True


def test_source_excerpts_exclude_private_key_content(tmp_path):
    (tmp_path / "settings.txt").write_text(
        "-----BEGIN PRIVATE KEY-----\nsynthetic\n-----END PRIVATE KEY-----\n", encoding="utf-8",
    )
    result = source_slice.read_source_document(str(tmp_path), "settings.txt")
    assert result["success"] is False
    assert "_content" not in result


@pytest.mark.parametrize("grow", [False, True])
def test_source_read_allocates_for_observed_size_and_rejects_growth(tmp_path, monkeypatch, grow):
    target = tmp_path / "small.py"
    target.write_bytes(b"x = 1\n")
    original_fdopen = os.fdopen
    requested = []

    class ObservedStream:
        def __init__(self, stream):
            self.stream = stream

        def fileno(self):
            return self.stream.fileno()

        def read(self, size):
            requested.append(size)
            if grow:
                with target.open("ab") as writer:
                    writer.write(b"extra")
            return self.stream.read(size)

    @contextmanager
    def observed_fdopen(*args, **kwargs):
        with original_fdopen(*args, **kwargs) as stream:
            yield ObservedStream(stream)

    monkeypatch.setattr(source_slice.os, "fdopen", observed_fdopen)
    result = source_slice.read_source_document(str(tmp_path), "small.py")
    assert requested == [len(b"x = 1\n") + 1]
    assert result["success"] is (not grow)
    if grow:
        assert "changed while reading" in result["error"]


def _wire(monkeypatch, tmp_path, tool, arguments):
    from local_ai_hub import mcp_server
    from local_ai_hub.features import FeatureSet

    monkeypatch.setattr(mcp_server, "_workspace", str(tmp_path))
    monkeypatch.setattr(mcp_server, "FEATURES", FeatureSet({}))
    monkeypatch.setattr(mcp_server._ACCOUNTING_REPORTER, "record", lambda *args, **kwargs: None)
    monkeypatch.setattr(mcp_server.CONTEXT_LEDGER, "record", lambda **kwargs: None)
    monkeypatch.setattr(mcp_server, "load_operational_mode", lambda *args, **kwargs: mcp_server.OperationalModeSnapshot("active", 0, None))
    result = asyncio.run(mcp_server.mcp.call_tool(tool, arguments))
    contents, structured = result if isinstance(result, tuple) else (result, None)
    payload = json.loads(contents[0].text)
    wire = {"content": [{"type": "text", "text": contents[0].text}]}
    if structured is not None:
        wire.update(structuredContent=structured, isError=False)
    return payload, wire


@pytest.mark.parametrize("absolute", [False, True])
def test_registered_source_reads_five_exact_lines_with_provenance(tmp_path, monkeypatch, absolute):
    from local_ai_hub.token_accounting import json_tokens

    source = tmp_path / "sample.py"
    data = "".join(f"line_{index}\n" for index in range(1, 11)).encode()
    source.write_bytes(data)
    payload, wire = _wire(monkeypatch, tmp_path, "local_ai_artifact", {
        "action": "source", "root": str(tmp_path), "path": str(source) if absolute else "sample.py",
        "line_start": 3, "line_end": 7, "max_response_tokens": 1800,
    })
    assert payload["success"] is True, payload
    assert payload["text"] == "".join(f"line_{index}\n" for index in range(3, 8))
    assert payload["file_sha256"] == hashlib.sha256(data).hexdigest()
    assert (payload["line_start"], payload["line_end"]) == (3, 7)
    assert payload["complete"] is True
    assert json_tokens(wire) <= 1800


def test_registered_source_returns_useful_partial_page_with_cursor(tmp_path, monkeypatch):
    from local_ai_hub.token_accounting import json_tokens

    source = tmp_path / "large.py"
    text = "x" * 12_000 + "\nend\n"
    source.write_text(text, encoding="utf-8")
    payload, wire = _wire(monkeypatch, tmp_path, "local_ai_artifact", {
        "action": "source", "root": str(tmp_path), "path": "large.py",
        "line_start": 1, "line_end": 2, "max_response_tokens": 512,
    })
    assert payload["success"] is True, payload
    assert payload["partial"] is True
    assert payload["truncated"] is True
    assert payload["text"] and text.startswith(payload["text"])
    assert payload["next_offset"] == len(payload["text"])
    assert json_tokens(wire) <= 2048


def test_registered_source_rejects_outside_workspace(tmp_path, monkeypatch):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("sentinel\n", encoding="utf-8")
    payload, _ = _wire(monkeypatch, root, "local_ai_artifact", {
        "action": "source", "root": str(root), "path": str(outside), "line_start": 1, "line_end": 1,
    })
    assert payload["success"] is False
    assert payload["terminal"] is True and payload["retryable"] is False
    assert outside.read_text(encoding="utf-8") == "sentinel\n"


def test_empty_source_accepts_first_line_and_rejects_later_lines(tmp_path):
    source = tmp_path / "empty.py"
    source.write_bytes(b"")

    first_line = read_source_slice(str(tmp_path), "empty.py", line_start=1)

    assert first_line["success"] is True
    assert first_line["text"] == ""
    assert first_line["line_start"] == 1
    assert first_line["line_end"] == 0
    assert first_line["total_lines"] == 0
    assert first_line["complete"] is True

    later_line = read_source_slice(str(tmp_path), "empty.py", line_start=2)

    assert later_line["success"] is False
    assert later_line["terminal"] is True and later_line["retryable"] is False
    assert later_line["error"] == "line_start exceeds the source line count"


def test_internal_quote_locator_scans_full_bounded_source_without_returning_content(tmp_path):
    source = tmp_path / "large.py"
    data = ("# filler\n" * 205 + "if order.paid:\n").encode("utf-8")
    source.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()

    result = locate_source_quotes(str(tmp_path), "large.py", ["if order.paid:"], expected_file_sha256=digest)

    assert result["success"] is True
    assert result["matches"] == [{"start_line": 206, "end_line": 206}]
    assert "text" not in result and "_content" not in result
    assert locate_source_quotes(str(tmp_path), "large.py", ["if order.paid:"],
                                expected_file_sha256="0" * 64)["success"] is False


def test_source_budget_trimming_returns_partial_page_with_cursor(tmp_path, monkeypatch):
    source = tmp_path / "wide.py"
    source.write_text("x" * 10000 + "\n", encoding="utf-8")
    payload, wire = _wire(monkeypatch, tmp_path, "local_ai_artifact", {
        "action": "source", "root": str(tmp_path), "path": "wide.py", "line_start": 1, "line_end": 1,
        "max_chars": 12000, "max_response_tokens": 512,
    })
    from local_ai_hub.token_accounting import json_tokens
    assert json_tokens(wire) <= 2048
    assert payload["success"] is True
    assert payload["partial"] is True and payload["truncated"] is True
    assert ("x" * 10000 + "\n").startswith(payload["text"])
    assert payload["next_offset"] == len(payload["text"])
def test_source_slice_honors_small_page_size_and_advances_offset(tmp_path):
    source = tmp_path / "small.py"
    source.write_text("abcdef\n", encoding="utf-8")

    page = read_source_slice(str(tmp_path), "small.py", line_start=1, line_end=1, max_chars=1)

    assert page["success"] is True
    assert page["text"] == "a"
    assert page["next_offset"] == 1


def test_source_paginates_long_unicode_line_and_fences_revisions(tmp_path, monkeypatch):
    source = tmp_path / "plan.json"
    original = '"' + ("Příliš dlouhý řádek 🐱 " * 700) + '"\n'
    source.write_bytes(original.encode("utf-8"))
    arguments = {"action": "source", "root": str(tmp_path), "path": "plan.json", "line_start": 1, "line_end": 1,
                 "max_chars": 4000, "max_response_tokens": 10000}
    first, _ = _wire(monkeypatch, tmp_path, "local_ai_artifact", arguments)
    assert first["success"] is True and first["next_offset"] is not None
    digest = first["file_sha256"]
    pages = [first["text"]]
    offset = first["next_offset"]
    missing_digest, _ = _wire(monkeypatch, tmp_path, "local_ai_artifact", {**arguments, "offset": offset})
    assert missing_digest["success"] is False
    while offset is not None:
        page, _ = _wire(monkeypatch, tmp_path, "local_ai_artifact", {
            **arguments, "offset": offset, "expected_file_sha256": digest,
        })
        assert page["success"] is True and page["file_sha256"] == digest
        pages.append(page["text"])
        offset = page["next_offset"]
    assert "".join(pages) == original
    source.write_bytes((original + "changed").encode("utf-8"))
    changed, _ = _wire(monkeypatch, tmp_path, "local_ai_artifact", {
        **arguments, "offset": first["next_offset"], "expected_file_sha256": digest,
    })
    assert changed["success"] is False
    assert "text" not in changed
    batch, _ = _wire(monkeypatch, tmp_path, "local_ai_artifact", {
        "action": "source", "root": str(tmp_path), "path": "plan.json", "slices": [{"path": "plan.json", "line_start": 1, "line_end": 1}],
        "offset": first["next_offset"], "expected_file_sha256": digest,
    })
    assert batch["success"] is False


def test_source_file_and_line_bounds_are_explicit(tmp_path):
    source = tmp_path / "large.py"
    source.write_bytes(b"#" * (MAX_SOURCE_BYTES + 1))
    assert read_source_slice(str(tmp_path), "large.py")["success"] is False
    assert read_source_slice(str(tmp_path), "large.py", line_start=1, line_end=201)["success"] is False


def test_source_accepts_stable_file_when_path_and_handle_ctime_differ(tmp_path, monkeypatch):
    source = tmp_path / "sample.py"
    source.write_text("unchanged\n", encoding="utf-8", newline="\n")
    real_fstat = os.fstat

    def handle_stat(fd):
        observed = real_fstat(fd)
        values = {name: getattr(observed, name) for name in dir(observed) if name.startswith("st_")}
        values["st_ctime_ns"] += 1_000_000
        return SimpleNamespace(**values)

    monkeypatch.setattr(source_slice.os, "fstat", handle_stat)
    result = read_source_slice(str(tmp_path), "sample.py")
    assert result["success"] is True, result
    assert result["text"] == "unchanged\n"


def test_source_rejects_handle_for_different_path_identity(tmp_path, monkeypatch):
    source = tmp_path / "sample.py"
    source.write_text("unchanged\n", encoding="utf-8", newline="\n")
    real_fstat = os.fstat

    def other_handle_stat(fd):
        observed = real_fstat(fd)
        values = {name: getattr(observed, name) for name in dir(observed) if name.startswith("st_")}
        values["st_ino"] += 1
        return SimpleNamespace(**values)

    reads = []
    real_fdopen = os.fdopen

    class ReadSpy:
        def __init__(self, stream):
            self.stream = stream

        def fileno(self):
            return self.stream.fileno()

        def read(self, size):
            reads.append(size)
            return self.stream.read(size)

    @contextmanager
    def observed_fdopen(*args, **kwargs):
        with real_fdopen(*args, **kwargs) as stream:
            yield ReadSpy(stream)

    monkeypatch.setattr(source_slice.os, "fstat", other_handle_stat)
    monkeypatch.setattr(source_slice.os, "fdopen", observed_fdopen)
    result = read_source_slice(str(tmp_path), "sample.py")
    assert result["success"] is False
    assert "changed before reading" in result["error"]
    assert reads == []


def test_source_rejects_path_identity_change_during_read(tmp_path, monkeypatch):
    source = tmp_path / "sample.py"
    source.write_text("unchanged\n", encoding="utf-8", newline="\n")
    real_stat = Path.stat
    real_fdopen = source_slice.os.fdopen
    read_complete = False

    @contextmanager
    def tracked_fdopen(*args, **kwargs):
        with real_fdopen(*args, **kwargs) as handle:
            class TrackedReader:
                def fileno(self):
                    return handle.fileno()

                def read(self, *read_args):
                    nonlocal read_complete
                    data = handle.read(*read_args)
                    read_complete = True
                    return data

            yield TrackedReader()

    def changed_path_stat(path, *, follow_symlinks=True):
        observed = real_stat(path, follow_symlinks=follow_symlinks)
        if path == source and read_complete:
            values = {name: getattr(observed, name) for name in dir(observed) if name.startswith("st_")}
            values["st_mtime_ns"] += 1
            return SimpleNamespace(**values)
        return observed

    monkeypatch.setattr(source_slice, "os", SimpleNamespace(**{**vars(source_slice.os), "fdopen": tracked_fdopen}))
    monkeypatch.setattr(Path, "stat", changed_path_stat)
    result = read_source_slice(str(tmp_path), "sample.py")
    assert read_complete
    assert result["success"] is False
    assert "changed while reading" in result["error"]


def test_source_symlink_escape_is_rejected(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.py"
    outside.write_text("outside\n", encoding="utf-8")
    link = root / "link.py"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("host does not permit test symlinks")
    assert read_source_slice(str(root), str(link))["success"] is False


@pytest.mark.parametrize("detailed", [False, True])
def test_code_index_null_boolean_returns_typed_field_diagnostic(tmp_path, monkeypatch, detailed):
    from local_ai_hub import mcp_server
    monkeypatch.setattr(mcp_server, "CFG", {
        **mcp_server.CFG,
        "agent_output": {"detailed_diagnostics": detailed},
        "telemetry": {**mcp_server.CFG.get("telemetry", {}), "agent_diagnostics": False},
    })
    monkeypatch.setattr(mcp_server.CLIENT, "post", lambda *args, **kwargs: {
        "success": True, "symbols": [], "stale": None, "request_id": "req_fixture",
    })
    payload, _ = _wire(monkeypatch, tmp_path, "local_ai_repo", {
        "action": "code_index", "root": str(tmp_path), "query": "Example", "limit": 3,
    })
    assert payload["success"] is False
    assert payload["terminal"] is True and payload["retryable"] is False
    assert "result.stale" in payload["error"]
    assert payload["status_code"] == 502
    assert payload["request_id"] == "req_fixture"


def test_compact_diagnostic_projection_keeps_only_recovery_protocol_metadata():
    from local_ai_hub.agent_diagnostics import project_agent_response

    response = {"success": False, "error": "max_response_tokens too small",
                "error_code": "response_budget_too_small", "request_id": "req_fixture",
                "debug": {"private": True}, "next_action": "increase_max_response_tokens",
                "document": {"response_budget": {"owner": "user", "value": 7}},
                "documents": [{"response_budget": {"owner": "user", "value": 8}}],
                "metadata": {"document": {"response_budget": {"owner": "user", "value": 7}}},
                "response_budget": {"requested_tokens": 128, "returned_tokens": 90,
                                    "required_tokens": 512, "rejected": True,
                                    "truncated": True, "original_tokens": 5000}}
    result = project_agent_response(response, enabled=False)
    assert result["request_id"] == "req_fixture"
    assert "response_budget" not in result
    assert result["required_tokens"] == 512
    assert result["truncated"] is True
    assert result["next_action"] == "increase_max_response_tokens"
    assert result["document"]["response_budget"] == {"owner": "user", "value": 7}
    assert result["documents"][0]["response_budget"] == {"owner": "user", "value": 8}
    assert result["metadata"]["document"]["response_budget"] == {"owner": "user", "value": 7}
    assert "debug" not in result
    assert "request_id" not in project_agent_response({**response, "request_id": "unsafe\nrequest"}, enabled=False)
    assert "response_budget" not in project_agent_response({"success": True, "response_budget": {
        "requested_tokens": 128, "returned_tokens": 90}}, enabled=False)
    recovered = project_agent_response({"success": True, "task_context_artifact_id": "artifact_fixture",
        "response_budget": {"requested_tokens": 1024, "returned_tokens": 50}}, enabled=False)
    assert recovered["task_context_artifact_id"] == "artifact_fixture"
    assert "response_budget" not in recovered


def test_source_slice_line_metadata_uses_source_newlines(tmp_path):
    source = tmp_path / "newlines.py"
    source.write_bytes(b"first\rsecond\r\nthird\nvertical\x0btab\n")
    whole = read_source_slice(str(tmp_path), source.name, line_start=1, line_end=4)
    assert whole["total_lines"] == 4
    assert whole["line_end"] == 4
    single = read_source_slice(str(tmp_path), source.name, line_start=4, line_end=4)
    assert single["line_end"] == 4
    first = read_source_slice(str(tmp_path), source.name, line_start=1, line_end=4, max_chars=7)
    assert first["text"] == "first\rs"
    assert first["line_end"] == 2
    second = read_source_slice(str(tmp_path), source.name, line_start=1, line_end=4,
                               max_chars=3, offset=first["next_offset"],
                               expected_file_sha256=first["file_sha256"])
    assert second["line_end"] == 2
