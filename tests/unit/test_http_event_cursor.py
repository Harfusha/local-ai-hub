from local_ai_hub.http_event_cursor import (
    MAX_EVENT_SEQUENCE,
    encode_agent_event_cursor,
    parse_agent_event_cursor,
)
import local_ai_hub.http_server as http_server


def test_cursor_helpers_live_only_in_their_canonical_module():
    assert not hasattr(http_server, "MAX_EVENT_SEQUENCE")
    assert not hasattr(http_server, "_encode_agent_event_cursor")
    assert not hasattr(http_server, "_parse_agent_event_cursor")


def test_cursor_encoder_clamps_sequence_bounds():
    assert parse_agent_event_cursor(encode_agent_event_cursor("stream", -1)) == (
        "stream",
        0,
    )
    assert parse_agent_event_cursor(
        encode_agent_event_cursor("stream", MAX_EVENT_SEQUENCE + 1)
    ) == ("stream", MAX_EVENT_SEQUENCE)


def test_cursor_parser_rejects_malformed_or_out_of_range_values():
    for value in ("", "stream", ":1", "stream:", "stream:+1", "stream:١", "stream:1\n"):
        assert parse_agent_event_cursor(value) is None
    assert parse_agent_event_cursor(f"stream:{MAX_EVENT_SEQUENCE + 1}") is None
