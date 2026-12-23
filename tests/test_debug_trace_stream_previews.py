"""Live trace previews keep advancing without reconstructing retained history."""
from __future__ import annotations

import json
from contextlib import closing
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import pytest

from local_ai_hub.debug_traces import DebugTraceStore
from tools import desktop


@pytest.fixture
def store(tmp_path):
    return DebugTraceStore({
        "server": {"state_dir": str(tmp_path)},
        "telemetry": {
            "mode": "full",
            "max_session_text_bytes": 8 * 1024 * 1024,
            "max_event_bytes": 4 * 1024 * 1024,
        },
    })


def collect_content(store, trace_id, field):
    parts = []
    offset = 0
    while True:
        result = store.detail(
            trace_id, full_payload=True, content_field=field, content_offset=offset,
        )
        assert result["success"] is True, result
        content = result["content_page"]
        assert content["offset"] == offset
        assert content["storage_truncated"] is False
        parts.append(content["text"])
        if not content["has_more"]:
            return "".join(parts)
        assert content["next_offset"] > offset
        offset = content["next_offset"]


@pytest.mark.parametrize("full_payload", [False, True])
def test_long_unicode_output_preview_advances_and_preserves_complete_paging(store, full_payload):
    trace_id = store.start(kind="async_job", action="reason")
    output = "original beginning · " + "Výsledek 秘密 😀\n" * 20_000 + "first ending"
    assert store.update(trace_id, output=output, state="running")
    first = store.detail(trace_id, full_payload=full_payload)
    addition = "\nNewly streamed text · " + "nový 😀\n" * 200 + "latest ending"
    assert store.append_output(trace_id, addition)
    latest = store.detail(trace_id, full_payload=full_payload)
    complete = output + addition

    for result, captured in [(first, output), (latest, complete)]:
        assert result["success"] is True, result
        preview = result["session"]["output"]
        if full_payload:
            assert preview["preview_position"] == "tail"
            assert preview["has_more"] is True
            assert preview["offset"] == len(captured) - store.CONTENT_PREVIEW_CHARS
            assert preview["original_chars"] == len(captured)
            assert result["payload_truncated"] is False
            preview = preview["preview"]
        assert preview == captured[-store.CONTENT_PREVIEW_CHARS:]
        assert result["session"]["content_previews"]["output"] == {
            "offset": len(captured) - len(preview),
            "shown_chars": len(preview),
            "total_chars": len(captured),
            "has_earlier": True,
            "storage_truncated": False,
        }
        assert result["response_bytes"] == len(store._encode(result).encode("utf-8"))
        assert result["response_bytes"] <= result["max_bytes"]
    assert collect_content(store, trace_id, "output") == complete


def test_thinking_tail_uses_complete_chunks_even_when_event_json_preview_cannot_decode(store):
    trace_id = store.start(kind="async_job", action="reason")
    first = "First recorded reasoning · " + "uvažuji 秘密 😀\n" * 20_000 + "first end"
    latest = "\nContinuing thought · " + "další 😀\n" * 200 + "latest thought"
    assert store.event(trace_id, "thinking", {"text": first}) == 1
    before = store.detail(trace_id)
    assert before["session"]["thinking"] == first[-store.CONTENT_PREVIEW_CHARS:]
    assert store.event(trace_id, "thinking", {"text": latest}) == 2
    # The stream is independent of the requested event window.
    detail = store.detail(trace_id, since_seq=2, full_payload=True)
    complete = first + latest
    assert detail["success"] is True
    assert detail["events"] == []
    assert detail["session"]["thinking"] == complete[-store.CONTENT_PREVIEW_CHARS:]
    assert detail["session"]["content_previews"]["thinking"] == {
        "offset": len(complete) - store.CONTENT_PREVIEW_CHARS,
        "shown_chars": store.CONTENT_PREVIEW_CHARS,
        "total_chars": len(complete),
        "has_earlier": True,
        "storage_truncated": False,
    }
    assert json.loads(collect_content(store, trace_id, "event:1"))["text"] == first
    assert json.loads(collect_content(store, trace_id, "event:2"))["text"] == latest


def test_live_tail_and_offsets_share_a_snapshot_during_concurrent_append(store, monkeypatch):
    trace_id = store.start(kind="async_job", action="reason")
    original = "old 😀\n" * 2000 + "original end"
    addition = " · appended after the read started"
    assert store.update(trace_id, output=original)
    read_tail = store._stream_tail
    appended = False

    def append_during_read(con, selected_trace, field, total_chars):
        nonlocal appended
        if field == "output" and not appended:
            appended = True
            assert store.append_output(trace_id, addition)
        return read_tail(con, selected_trace, field, total_chars)

    monkeypatch.setattr(store, "_stream_tail", append_during_read)
    first = store.detail(trace_id)
    later = store.detail(trace_id)
    assert first["session"]["output"] == original[-store.CONTENT_PREVIEW_CHARS:]
    assert first["session"]["content_previews"]["output"]["total_chars"] == len(original)
    assert later["session"]["output"] == (original + addition)[-store.CONTENT_PREVIEW_CHARS:]
    assert later["session"]["content_previews"]["output"]["total_chars"] == len(original + addition)


def test_retained_page_reads_text_and_offsets_from_one_snapshot(store, monkeypatch):
    trace_id = store.start(kind="async_job", action="reason")
    original = "original č " * 800
    replacement = "replacement 😀 " * 900
    assert store.update(trace_id, output=original)
    connect = store._connect
    replaced = None

    def replace_before_reading_chunks(sql):
        nonlocal replaced
        if replaced is None and sql.startswith("SELECT chunk_index,chunk_text FROM trace_content_chunks"):
            replaced = store.update(trace_id, output=replacement)

    def connect_with_replacement():
        con = connect()
        con.set_trace_callback(replace_before_reading_chunks)
        return con

    monkeypatch.setattr(store, "_connect", connect_with_replacement)
    first = store.detail(
        trace_id, full_payload=True, content_field="output", content_offset=8193,
    )["content_page"]
    assert replaced is True
    assert first["text"] == original[first["offset"]:first["next_offset"]]
    assert first["total_chars"] == len(original)

    later = store.detail(
        trace_id, full_payload=True, content_field="output", content_offset=8193,
    )["content_page"]
    assert later["text"] == replacement[later["offset"]:later["next_offset"]]
    assert later["total_chars"] == len(replacement)


def test_stream_preview_retains_explicit_wire_budget_failure(store):
    trace_id = store.start(kind="async_job", action="reason")
    assert store.update(trace_id, output="😀" * 10_000)
    detail = store.detail(trace_id, full_payload=True, max_bytes=1024)
    assert detail["success"] is False
    assert detail["error_code"] == "trace_detail_oversize"
    assert detail["required_bytes"] > detail["max_bytes"]
    assert detail["response_bytes"] == len(store._encode(detail).encode("utf-8"))
    assert detail["response_bytes"] <= 1024
    assert collect_content(store, trace_id, "output") == "😀" * 10_000


def test_missing_stream_chunks_return_an_incomplete_read_instead_of_empty_output(store):
    trace_id = store.start(kind="async_job", action="reason")
    assert store.update(trace_id, output="Recorded output")
    with closing(store._connect()) as con:
        con.execute(
            "DELETE FROM trace_content_chunks WHERE trace_id=? AND content_field='output'",
            (trace_id,),
        )
        con.commit()
    detail = store.detail(trace_id)
    assert detail["success"] is False
    assert detail["error_code"] == "trace_content_incomplete"
    assert detail["retryable"] is True
    assert "session" not in detail


def test_desktop_detail_requests_preview_metadata_without_autostart(monkeypatch):
    factory = MagicMock()
    client = factory.return_value
    client._online.return_value = True
    result = {"success": True, "session": {"trace_id": "trace_exact", "output": {
        "preview": "latest output", "preview_position": "tail", "offset": 40,
    }}, "events": []}
    client.get.return_value = result
    monkeypatch.setattr(desktop, "HubClient", factory)
    returned = desktop.dispatch(desktop.HubControl(), {
        "op": "trace_detail", "args": {"id": "trace_exact", "after": 17},
    })
    assert returned == result
    route = next(urlsplit(call.args[0]) for call in client.get.call_args_list
                 if urlsplit(call.args[0]).path == "/api/debug-traces/trace_exact")
    assert route.path == "/api/debug-traces/trace_exact"
    assert parse_qs(route.query) == {
        "since_seq": ["17"], "before_seq": ["0"], "limit": ["100"],
        "max_bytes": ["4000000"], "full": ["1"],
    }
    assert client.get.call_args.kwargs["requires_heavy_work"] is False
    client.close.assert_called_once()


@pytest.mark.parametrize("field", ["output", "request", "effective_payload", "event:1"])
def test_desktop_retained_reader_preserves_exact_unicode_offsets_and_field_pages(store, monkeypatch, field):
    trace_id = store.start(kind="async_job", action="reason")
    text = "captured token=literal · č秘密😀\n" * 1000
    payload = {"text": text}
    assert store.update(trace_id, output=text, request=payload, effective_payload=payload)
    assert store.event(trace_id, "thinking", payload) == 1
    complete = text if field == "output" else store._encode(payload)
    offset = 8193
    factory = MagicMock()
    client = factory.return_value
    client._online.return_value = True

    def read_exact_content(route, **kwargs):
        parsed = urlsplit(route)
        assert parsed.path == f"/api/debug-traces/{trace_id}"
        assert parse_qs(parsed.query) == {
            "full": ["1"], "content_field": [field], "content_offset": [str(offset)], "limit": ["1"],
        }
        assert kwargs["requires_heavy_work"] is False
        return store.detail(trace_id, full_payload=True, content_field=field, content_offset=offset)

    client.get.side_effect = read_exact_content
    monkeypatch.setattr(desktop, "HubClient", factory)
    result = desktop.dispatch(desktop.HubControl(), {
        "op": "trace_content",
        "args": {"id": trace_id, "field": field, "offset": offset, "confirmed": True},
    })
    page = result["content_page"]
    assert result["success"] is True
    assert result["trace_id"] == trace_id
    assert page["field"] == field
    assert page["offset"] == offset
    assert page["text"] == complete[offset:page["next_offset"]]
    assert page["total_chars"] == len(complete)
    assert page["storage_truncated"] is False
    client.get.assert_called_once()
    client.close.assert_called_once()
