from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import http_server, operational_logs as logs
from local_ai_hub.agent_surface import diagnostic_http_operation
from local_ai_hub.http_route_registry import TELEMETRY_SAFE_GET_ROUTE_LABELS


@pytest.fixture(autouse=True)
def isolated_agent_telemetry(monkeypatch, tmp_path):
    from local_ai_hub import agent_telemetry
    from local_ai_hub import config

    monkeypatch.setattr(agent_telemetry, "_RECORDER", None)
    config_path = tmp_path / "telemetry-test.toml"
    config_path.write_text('[telemetry]\nmode="full"\n', encoding="utf-8")
    monkeypatch.setattr(config, "_configuration_paths", lambda: (
        config_path, tmp_path / "missing-defaults.toml", tmp_path / "missing-runtime.toml", True,
    ))
    monkeypatch.setenv("LOCAL_AI_TELEMETRY_LOG", str(tmp_path / "agents.jsonl"))
    monkeypatch.setenv("LOCAL_AI_TELEMETRY_MODE", "minimal")


def _write(root: Path, relative: str, content: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="")
    return path


def _history(root: Path, **kwargs):
    pages = []
    before = None
    for _ in range(1000):
        page = logs.read_log_tail(root, before=before, **kwargs)
        assert page["before"] == before
        assert page["has_more"] == (page["next_cursor"] is not None)
        if pages:
            assert page["range_end"] == pages[-1]["range_start"]
        if page["has_more"]:
            assert page["range_start"] < page["range_end"]
        pages.append(page)
        before = page["next_cursor"]
        if before is None:
            return pages
    pytest.fail("history cursor failed to make bounded forward progress")


def test_sources_are_fixed_and_exactly_isolated(tmp_path):
    files = {
        "hub": "logs/hub.log", "hub.1": "logs/hub.log.1",
        "hub_stderr": "logs/hub_stderr.log", "hub_stderr.3": "logs/hub_stderr.log.3",
        "supervisor": "supervisor.log", "supervisor.2": "supervisor.log.2",
        "llama_cpp": "logs/llama.cpp-server.log",
        "agent_telemetry": "agents.jsonl",
    }
    for source, relative in files.items():
        _write(tmp_path, relative, f"only {source}\n")
    for unlisted in ("logs/private.log", "logs/hub.log.old", "logs/hub_stderr.log.4",
                     "logs/llama.cpp-server.log.1", "logs/dmn_private.log"):
        _write(tmp_path, unlisted, "private command output")
    catalog = logs.list_log_sources(tmp_path)
    assert catalog["default_source"] == "hub"
    assert catalog["sources_truncated"] is False
    assert {row["id"] for row in catalog["sources"]} == set(files)
    for row in catalog["sources"]:
        assert row["available"] is True
        assert row["archived"] == (row["id"] != row["family"])
        assert row["size_bytes"] > 0
        assert isinstance(row["modified_at"], float)
        page = logs.read_log_tail(tmp_path, source=row["id"])
        assert page["lines"] == [f"only {row['id']}"]
        assert page["source"] == row["id"]
    assert str(tmp_path) not in json.dumps(catalog)


def test_agent_telemetry_honors_exact_external_configured_file_without_exposing_path(monkeypatch, tmp_path):
    state = tmp_path / "hub-state"
    external = _write(tmp_path, "external-recorder/custom-name.jsonl", '{"agent":"codex","outcome":"ok"}\n')
    _write(tmp_path, "external-recorder/unrelated.jsonl", "private unrelated data\n")
    monkeypatch.setenv("LOCAL_AI_TELEMETRY_LOG", str(external))
    monkeypatch.setenv("LOCAL_AI_TELEMETRY_MODE", "full")
    page = logs.read_log_tail(state, source="agent_telemetry")
    assert page["lines"] == ['{"agent":"codex","outcome":"ok"}']
    assert page["recording_mode"] == "full"
    assert page["file_recording_enabled"] is True
    catalog = logs.list_log_sources(state)
    row = next(row for row in catalog["sources"] if row["id"] == "agent_telemetry")
    assert row["family"] == "agent_telemetry"
    assert row["archived"] is False
    assert row["available"] is True
    assert row["recording_mode"] == "full"
    assert row["file_recording_enabled"] is True
    assert str(external) not in json.dumps([page, catalog])
    assert "private unrelated" not in json.dumps([page, catalog])


@pytest.mark.parametrize("destination", ["directory", "hub", "cwd"])
def test_agent_telemetry_uses_the_writer_directory_precedence(monkeypatch, tmp_path, destination):
    monkeypatch.delenv("LOCAL_AI_TELEMETRY_LOG", raising=False)
    monkeypatch.delenv("LOCAL_AI_TELEMETRY_DIR", raising=False)
    monkeypatch.delenv("LOCAL_AI_HUB_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    if destination == "directory":
        monkeypatch.setenv("LOCAL_AI_TELEMETRY_DIR", str(tmp_path / "configured"))
        relative = "configured/agents.jsonl"
    elif destination == "hub":
        monkeypatch.setenv("LOCAL_AI_HUB_DIR", str(tmp_path / "install"))
        relative = "install/.local-ai-hub/telemetry/agents.jsonl"
    else:
        relative = ".local-ai-hub/telemetry/agents.jsonl"
    _write(tmp_path, relative, f"{destination}\n")
    assert logs.read_log_tail(tmp_path / "state", source="agent_telemetry")["lines"] == [destination]


def test_agent_telemetry_uses_existing_recorder_destination_and_live_mode(monkeypatch, tmp_path):
    from local_ai_hub import agent_telemetry

    path = _write(tmp_path, "live-recorder.jsonl", "existing recorder\n")
    monkeypatch.setattr(agent_telemetry, "_RECORDER", SimpleNamespace(log_path=path, mode="compact"))
    page = logs.read_log_tail(tmp_path, source="agent_telemetry")
    assert page["lines"] == ["existing recorder"]
    assert page["recording_mode"] == "compact"
    assert page["file_recording_enabled"] is True


@pytest.mark.parametrize("mode", ["off", "minimal", "compact", "full"])
def test_agent_recording_state_is_distinct_from_retained_file_availability(monkeypatch, tmp_path, mode):
    from local_ai_hub import agent_telemetry

    monkeypatch.setenv("LOCAL_AI_TELEMETRY_MODE", mode)
    missing = logs.read_log_tail(tmp_path, source="agent_telemetry")
    assert missing["available"] is False
    assert missing["recording_mode"] == mode
    assert missing["file_recording_enabled"] == (mode in {"compact", "full"})
    if mode == "off":
        assert "off" in missing["reason"]
    if mode == "minimal":
        assert "memory" in missing["reason"]
    assert agent_telemetry._RECORDER is None  # Reading must not initialize a writer.
    _write(tmp_path, "agents.jsonl", "retained history\n")
    retained = logs.read_log_tail(tmp_path, source="agent_telemetry")
    assert retained["available"] is True
    assert retained["lines"] == ["retained history"]
    assert retained["file_recording_enabled"] == missing["file_recording_enabled"]


def test_unknown_agent_mode_is_explicit_instead_of_inventing_recording_state(monkeypatch, tmp_path):
    (tmp_path / "telemetry-test.toml").write_text('[telemetry]\nmode="unrecognized"\n', encoding="utf-8")
    row = next(row for row in logs.list_log_sources(tmp_path)["sources"] if row["id"] == "agent_telemetry")
    assert row["recording_mode"] == "off"
    assert row["file_recording_enabled"] is False


def test_agent_source_does_not_create_directories_or_infer_rotations(monkeypatch, tmp_path):
    configured = tmp_path / "not-created" / "agents.jsonl"
    monkeypatch.setenv("LOCAL_AI_TELEMETRY_LOG", str(configured))
    assert logs.read_log_tail(tmp_path, source="agent_telemetry")["available"] is False
    assert not configured.parent.exists()
    _write(tmp_path, "not-created/agents.jsonl.1", "not a writer-managed rotation\n")
    assert not any(row["id"].startswith("agent_telemetry.") for row in logs.list_log_sources(tmp_path)["sources"])
    with pytest.raises(logs.LogReadError, match="Unknown operational"):
        logs.read_log_tail(tmp_path, source="agent_telemetry.1")


def _symlink_or_mark_reparse(monkeypatch, link: Path, target: Path, *, directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=directory)
        return
    except NotImplementedError:
        pytest.skip("symlink creation is unavailable")
    except OSError as exc:
        if os.name != "nt" or getattr(exc, "winerror", None) != 1314:
            raise

    # Keep a readable fixture in place to prove the Windows reparse check rejects it.
    if directory:
        shutil.copytree(target, link)
    else:
        shutil.copyfile(target, link)
    original_lstat = Path.lstat

    def lstat(path):
        metadata = original_lstat(path)
        if path == link:
            return SimpleNamespace(st_mode=metadata.st_mode, st_file_attributes=metadata.st_file_attributes | 0x400)
        return metadata

    monkeypatch.setattr(Path, "lstat", lstat)


@pytest.mark.parametrize("kind", ["symlink", "directory"])
def test_agent_source_rejects_symlink_and_non_regular_configured_file(monkeypatch, tmp_path, kind):
    configured = tmp_path / "agents.jsonl"
    if kind == "symlink":
        private = _write(tmp_path, "private.jsonl", "do not disclose\n")
        _symlink_or_mark_reparse(monkeypatch, configured, private)
    else:
        configured.mkdir()
    with pytest.raises(logs.LogReadError, match="unavailable"):
        logs.read_log_tail(tmp_path, source="agent_telemetry")


def test_agent_history_is_bounded_and_cursor_rejects_reconfigured_destination(monkeypatch, tmp_path):
    monkeypatch.setattr(logs, "MAX_PAGE_BYTES", 64)
    expected = [json.dumps({"agent": "codex", "index": index}) for index in range(50)]
    _write(tmp_path, "agents.jsonl", "\n".join(expected) + "\n")
    pages = _history(tmp_path, source="agent_telemetry", lines=10)
    assert [line for page in reversed(pages) for line in page["lines"]] == expected
    replacement = _write(tmp_path, "replacement.jsonl", "other recorder\n")
    monkeypatch.setenv("LOCAL_AI_TELEMETRY_LOG", str(replacement))
    with pytest.raises(logs.LogReadError) as raised:
        logs.read_log_tail(tmp_path, source="agent_telemetry", before=pages[0]["next_cursor"])
    assert raised.value.code == "log_cursor_stale"


def test_unavailable_and_empty_logs_are_distinct(tmp_path):
    missing = logs.read_log_tail(tmp_path)
    assert missing["success"] is True
    assert missing["available"] is False
    assert missing["lines"] == []
    assert missing["next_cursor"] is None
    assert missing["has_more"] is False
    _write(tmp_path, "logs/hub.log", "")
    empty = logs.read_log_tail(tmp_path)
    assert empty["available"] is True
    assert empty["lines"] == []
    assert empty["next_cursor"] is None
    rows = {row["id"]: row for row in logs.list_log_sources(tmp_path)["sources"]}
    assert len(rows) == 5
    assert rows["hub"]["size_bytes"] == 0
    assert rows["supervisor"]["size_bytes"] is None


def test_retained_history_preserves_multiline_unicode_and_blank_lines(tmp_path):
    expected = [f"řádek {index} 🦙" for index in range(217)]
    expected[32:36] = ["Traceback (most recent call last):", "  File test.py", "", "ValueError: žluťoučký"]
    _write(tmp_path, "logs/hub.log", "\r\n".join(expected) + "\r\n")
    pages = _history(tmp_path, lines=7)
    assert [line for page in reversed(pages) for line in page["lines"]] == expected
    assert not any(page["truncated"] for page in pages)
    assert all(len(page["lines"]) <= 7 for page in pages)
    assert pages[-1]["range_start"] == 0


def test_bounded_pages_leave_partial_leading_line_for_next_page(monkeypatch, tmp_path):
    monkeypatch.setattr(logs, "MAX_PAGE_BYTES", 64)
    expected = [f"entry {index:02} — history" for index in range(40)]
    _write(tmp_path, "logs/hub.log", "\n".join(expected))
    pages = _history(tmp_path, lines=100)
    assert [line for page in reversed(pages) for line in page["lines"]] == expected
    assert any(page["byte_limit_reached"] for page in pages)
    assert not any(page["truncated"] for page in pages)


def test_oversized_unicode_line_is_bounded_and_all_fragments_are_reachable(monkeypatch, tmp_path):
    content = "Příliš 🦙 žluťoučký " * 65000
    _write(tmp_path, "logs/hub.log", content + "\n")
    reads = []
    original = logs._read_at

    def bounded_read(handle, start, length):
        reads.append(length)
        assert length <= logs.MAX_PAGE_BYTES + 4
        return original(handle, start, length)

    monkeypatch.setattr(logs, "_read_at", bounded_read)
    pages = _history(tmp_path, lines=1000)
    assert len(pages) > 2
    assert "".join(line for page in reversed(pages) for line in page["lines"]) == content
    assert all(page["truncated"] for page in pages)
    assert pages[0]["truncated_start"] is True
    assert pages[-1]["truncated_end"] is True
    assert max(reads) <= logs.MAX_PAGE_BYTES + 4
    assert all("�" not in line for page in pages for line in page["lines"])


def test_cursor_keeps_original_snapshot_when_new_logs_are_appended(tmp_path):
    path = _write(tmp_path, "logs/hub.log", "one\ntwo\nthree\n")
    first = logs.read_log_tail(tmp_path, lines=1)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("four\nfive\n")
    older = logs.read_log_tail(tmp_path, lines=20, before=first["next_cursor"])
    assert older["lines"] == ["one", "two"]
    assert older["snapshot_end"] == first["snapshot_end"]
    assert logs.read_log_tail(tmp_path)["lines"] == ["one", "two", "three", "four", "five"]


@pytest.mark.parametrize("change", ["rotate", "truncate", "rewrite", "remove"])
def test_cursor_rejects_replaced_or_changed_retained_file(tmp_path, change):
    path = _write(tmp_path, "logs/hub.log", "one\ntwo\nthree\n")
    before = logs.read_log_tail(tmp_path, lines=1)["next_cursor"]
    if change == "rotate":
        path.rename(path.with_name("hub.log.1"))
        _write(tmp_path, "logs/hub.log", "new\nentries\n")
    elif change == "remove":
        path.unlink()
    else:
        path.write_text("x" if change == "truncate" else "new\nlog\nlines\n", encoding="utf-8")
    with pytest.raises(logs.LogReadError) as raised:
        logs.read_log_tail(tmp_path, before=before)
    assert raised.value.status == 409
    assert raised.value.response()["error_code"] == "log_cursor_stale"
    assert raised.value.response()["reset_required"] is True
    assert str(tmp_path) not in str(raised.value.response())


@pytest.mark.parametrize("source", ["../supervisor.log", "hub.log", "/etc/passwd", "hub.0", "hub.01", "hub.65", "hub_stderr.4", "llama_cpp.1", "", None])
def test_source_id_never_accepts_paths_or_unknown_rotations(tmp_path, source):
    with pytest.raises(logs.LogReadError, match="Unknown operational"):
        logs.read_log_tail(tmp_path, source=source)


@pytest.mark.parametrize("before", ["", "a", "../supervisor.log", "e30", "x" * 1025, 5])
def test_malformed_cursor_is_rejected_before_file_read(monkeypatch, tmp_path, before):
    monkeypatch.setattr(logs, "_open_log", lambda *_args: pytest.fail("invalid input opened a file"))
    with pytest.raises(logs.LogReadError, match="Invalid log history"):
        logs.read_log_tail(tmp_path, before=before)


@pytest.mark.parametrize("field,value", [("source", "supervisor"), ("end", -1), ("end", True), ("snapshot_end", "5"), ("device", 2 ** 129), ("head", "bad")])
def test_cursor_fields_are_typed_and_bound_to_one_source(tmp_path, field, value):
    _write(tmp_path, "logs/hub.log", "one\ntwo\n")
    before = logs.read_log_tail(tmp_path, lines=1)["next_cursor"]
    cursor = json.loads(base64.urlsafe_b64decode(before + "=" * (-len(before) % 4)))
    cursor[field] = value
    altered = base64.urlsafe_b64encode(json.dumps(cursor).encode()).decode().rstrip("=")
    with pytest.raises(logs.LogReadError, match="Invalid log history"):
        logs.read_log_tail(tmp_path, before=altered)


@pytest.mark.parametrize("target", ["file", "directory", pytest.param(
    "junction", marks=pytest.mark.skipif(os.name != "nt", reason="Windows directory junction"),
)])
def test_sources_cannot_follow_symlinks_outside_managed_root(monkeypatch, tmp_path, target):
    root = tmp_path / "state"
    root.mkdir()
    private = tmp_path / "private"
    private.mkdir()
    _write(private, "hub.log", "do not disclose\n")
    if target == "junction":
        subprocess.run([
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "$ErrorActionPreference='Stop'; New-Item -ItemType Junction "
            "-Path $env:LAH_LOG_TEST_LINK -Target $env:LAH_LOG_TEST_TARGET | Out-Null",
        ], env={**os.environ, "LAH_LOG_TEST_LINK": str(root / "logs"), "LAH_LOG_TEST_TARGET": str(private)},
            check=True, capture_output=True, timeout=10)
        # Path.is_junction() was added in Python 3.12. samefile() works on
        # supported 3.11+ Windows and proves the link resolves to the target.
        assert os.path.samefile(root / "logs", private)
    elif target == "directory":
        _symlink_or_mark_reparse(monkeypatch, root / "logs", private, directory=True)
    else:
        (root / "logs").mkdir()
        _symlink_or_mark_reparse(monkeypatch, root / "logs" / "hub.log", private / "hub.log")
    with pytest.raises(logs.LogReadError, match="unavailable"):
        logs.read_log_tail(root)
    catalog = logs.list_log_sources(root)
    assert not next(row for row in catalog["sources"] if row["id"] == "hub")["available"]
    assert "do not disclose" not in json.dumps(catalog)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="POSIX FIFO test")
def test_non_regular_files_are_rejected_without_blocking(tmp_path):
    (tmp_path / "logs").mkdir()
    os.mkfifo(tmp_path / "logs" / "hub.log")
    with pytest.raises(logs.LogReadError, match="unavailable"):
        logs.read_log_tail(tmp_path)


def test_discovery_is_bounded_when_retention_exceeds_catalog_limit(monkeypatch, tmp_path):
    _write(tmp_path, "logs/hub.log.64", "last visible archive\n")
    _write(tmp_path, "logs/hub.log.65", "beyond catalog bound\n")
    probes = []
    original = logs._metadata

    def probe(root, parts):
        probes.append(parts)
        return original(root, parts)

    monkeypatch.setattr(logs, "_metadata", probe)
    catalog = logs.list_log_sources(tmp_path, hub_backup_count=1000000)
    assert catalog["sources_truncated"] is True
    assert len(probes) == 76
    assert "hub.64" in {row["id"] for row in catalog["sources"]}
    assert "hub.65" not in {row["id"] for row in catalog["sources"]}


def _dispatch(monkeypatch, tmp_path, path, *, detailed=True, peer="127.0.0.1"):
    app = SimpleNamespace(
        config={"server": {"state_dir": str(tmp_path)}, "security": {}},
        debug_traces=SimpleNamespace(enabled=detailed), recovery=None,
        telemetry=SimpleNamespace(record_system=lambda *_args, **_kwargs: True),
    )
    monkeypatch.setattr(http_server, "APP", app)
    monkeypatch.setattr(http_server, "_http_mode_gate_error", lambda *_args: None)
    handler = object.__new__(http_server.Handler)
    handler.path = path
    handler.command = "GET"
    handler.headers = {}
    handler.client_address = (peer, 12345)
    handler.server = SimpleNamespace(check_rate_limit=lambda: True)
    handler._validate_host_and_origin = lambda: True
    handler._begin_trace = lambda *_args: None
    handler._finish_debug_trace = lambda *_args, **_kwargs: None
    handler._close_trace_context = lambda: None
    responses = []
    handler._send = lambda status, payload, **_kwargs: responses.append((status, payload))
    handler.do_GET()
    assert len(responses) == 1
    return responses[0]


def test_http_default_tail_compatibility_and_source_history(monkeypatch, tmp_path):
    _write(tmp_path, "logs/hub.log", "legacy default\n")
    _write(tmp_path, "supervisor.log", "older\nlatest\n")
    assert _dispatch(monkeypatch, tmp_path, "/api/logs/tail?limit=5")[1]["lines"] == ["legacy default"]
    status, page = _dispatch(monkeypatch, tmp_path, "/api/logs/tail?source=supervisor&lines=1")
    assert status == 200
    assert page["lines"] == ["latest"]
    status, older = _dispatch(monkeypatch, tmp_path, f"/api/logs/tail?source=supervisor&before={page['next_cursor']}")
    assert status == 200
    assert older["lines"] == ["older"]
    assert older["before"] == page["next_cursor"]
    status, catalog = _dispatch(monkeypatch, tmp_path, "/api/logs/sources")
    assert status == 200
    assert len(catalog["sources"]) == 5
    assert str(tmp_path) not in json.dumps(catalog)


def test_http_agent_telemetry_catalog_tail_and_detailed_gate(monkeypatch, tmp_path):
    monkeypatch.setenv("LOCAL_AI_TELEMETRY_MODE", "full")
    _write(tmp_path, "agents.jsonl", '{"agent":"codex","outcome":"ok"}\n')
    status, catalog = _dispatch(monkeypatch, tmp_path, "/api/logs/sources")
    assert status == 200
    source = next(row for row in catalog["sources"] if row["id"] == "agent_telemetry")
    assert source["available"] is True
    assert source["recording_mode"] == "full"
    assert source["file_recording_enabled"] is True
    status, page = _dispatch(monkeypatch, tmp_path, "/api/logs/tail?source=agent_telemetry&lines=100")
    assert status == 200
    assert page["source"] == "agent_telemetry"
    assert page["lines"] == ['{"agent":"codex","outcome":"ok"}']
    assert page["recording_mode"] == "full"
    assert page["file_recording_enabled"] is True
    assert str(tmp_path) not in json.dumps([catalog, page])
    monkeypatch.setattr(logs, "_source_location", lambda *_args: pytest.fail("disabled diagnostics resolved a log source"))
    for path in ("/api/logs/sources", "/api/logs/tail?source=agent_telemetry"):
        status, denied = _dispatch(monkeypatch, tmp_path, path, detailed=False)
        assert status == 409
        assert denied["error_code"] == "detailed_diagnostics_disabled"


@pytest.mark.parametrize("query", ["source=../secret", "source=hub&source=supervisor", "before=", "source=", "lines=", "lines=abc", "lines=1&lines=2"])
def test_http_invalid_selectors_are_rejected(monkeypatch, tmp_path, query):
    status, payload = _dispatch(monkeypatch, tmp_path, f"/api/logs/tail?{query}")
    assert status == 400
    assert payload["success"] is False
    assert str(tmp_path) not in json.dumps(payload)


@pytest.mark.parametrize("path", ["/api/logs/sources", "/api/logs/tail"])
def test_log_routes_keep_authorization_diagnostics_and_monitor_policy(monkeypatch, tmp_path, path):
    monkeypatch.setattr(logs, "_open_log", lambda *_args: pytest.fail("denied route read retained logs"))
    status, payload = _dispatch(monkeypatch, tmp_path, path, detailed=False)
    assert status == 409
    assert payload["error_code"] == "detailed_diagnostics_disabled"
    status, payload = _dispatch(monkeypatch, tmp_path, path, peer="203.0.113.1")
    assert status == 403
    assert http_server._http_admin_action("GET", path) == "logs.read"
    assert diagnostic_http_operation("GET", path)
    assert path in http_server.MONITOR_PATHS
    assert path in http_server.HTTP_MODE_OPERATOR_GET_PATHS
    assert path in TELEMETRY_SAFE_GET_ROUTE_LABELS
