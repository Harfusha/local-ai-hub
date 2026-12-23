from collections import OrderedDict

from local_ai_hub import treesitter_parser as parser


def test_module_links_cache_is_content_addressed_and_returns_independent_values(monkeypatch):
    monkeypatch.setattr(parser, "_MODULE_LINK_CACHE", OrderedDict())
    monkeypatch.setattr(parser, "_MODULE_LINK_CACHE_BYTES", 0)
    calls = []

    def parse(items, *, timeout):
        calls.append(items)
        return {"status": "ok", "results": [
            {"status": "ok", "module_links": {"marker": [text, language]}}
            for text, language in items
        ]}

    monkeypatch.setattr(parser, "_parse_module_links_uncached", parse)
    first = parser.parse_module_links_batch([("one", "typescript"), ("one", "typescript")], timeout=5)
    assert len(calls) == 1 and len(calls[0]) == 1
    first["results"][0]["module_links"]["marker"].append("changed")
    assert first["results"][1]["module_links"]["marker"] == ["one", "typescript"]
    second = parser.parse_module_links_batch(
        [("one", "typescript"), ("two", "typescript"), ("one", "javascript")], timeout=5
    )
    assert second["results"][0]["module_links"]["marker"] == ["one", "typescript"]
    assert calls[1] == [("two", "typescript"), ("one", "javascript")]


def test_module_links_batches_are_bounded_and_failures_are_not_cached(monkeypatch):
    monkeypatch.setattr(parser, "_MODULE_LINK_CACHE", OrderedDict())
    monkeypatch.setattr(parser, "_MODULE_LINK_CACHE_BYTES", 0)
    sizes = []

    def parse(items, *, timeout):
        sizes.append(len(items))
        return {"status": "ok", "results": [
            {"status": "failed", "module_links": {"marker": text}} for text, _ in items
        ]}

    monkeypatch.setattr(parser, "_parse_module_links_uncached", parse)
    items = [(f"source {i}", "csharp") for i in range(600)]
    result = parser.parse_module_links_batch(items, timeout=5)
    assert result["status"] == "ok"
    assert [r["module_links"]["marker"] for r in result["results"]] == [t for t, _ in items]
    assert sizes == [128, 128, 128, 128, 88]
    assert not parser._MODULE_LINK_CACHE
    assert parser.parse_module_links_batch(items[:1], timeout=5)["status"] == "ok"
    assert sizes[-1] == 1
    assert parser.parse_module_links_batch(items * 7, timeout=5)["status"] == "scan_limit"
    assert parser.parse_module_links_batch([("x" * (256 * 1024 + 1), "csharp")], timeout=5)["status"] == "scan_limit"
