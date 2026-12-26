import time

from local_ai_hub import treesitter_parser as parser


def test_native_parser_failure_preserves_other_inputs(monkeypatch):
    calls = []

    def parse(items, *, timeout):
        calls.append(items)
        if any(text == "bad" for text, _ in items):
            return {"status": "parser_unavailable", "results": []}
        return {"status": "ok", "results": [
            {"status": "ok", "module_links": {"name": text}} for text, _ in items
        ]}

    monkeypatch.setattr(parser, "_parse_module_links_uncached", parse)
    result = parser._parse_module_links_isolated(
        [(text, "rust") for text in ("one", "bad", "two")], deadline=time.monotonic() + 5,
    )
    assert result["status"] == "ok"
    assert [row["status"] for row in result["results"]] == ["ok", "unavailable", "ok"]
    assert len(calls) <= 8


def test_parser_failure_recovery_respects_deadline_and_attempt_cap(monkeypatch):
    calls = []

    def fail(items, *, timeout):
        calls.append(timeout)
        return {"status": "parser_unavailable", "results": []}

    monkeypatch.setattr(parser, "_parse_module_links_uncached", fail)
    items = [(str(i), "csharp") for i in range(128)]
    result = parser._parse_module_links_isolated(items, deadline=time.monotonic() + 5)
    assert len(calls) == 8
    assert len(result["results"]) == len(items)
    assert all(row["status"] == "unavailable" for row in result["results"])
    assert parser._parse_module_links_isolated(items, deadline=time.monotonic() - 1)["status"] == "scan_limit"
