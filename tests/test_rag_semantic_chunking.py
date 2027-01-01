from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock
import pytest

from local_ai_hub.rag import RAGStore


def test_text_chunking_bounds_overlap_to_chunk_size(tmp_path: Path) -> None:
    engine = RAGStore(config={"server": {"state_dir": str(tmp_path)}})

    chunks = engine._text_chunks("x" * 1000, size=32, overlap=450)

    assert len(chunks) < 100
    assert chunks[-1].endswith("x")


def test_python_ast_chunking_with_parent_headers(tmp_path: Path) -> None:
    config = {
        "server": {"state_dir": str(tmp_path)},
        "rag": {"chunk_chars": 200, "chunk_overlap_chars": 20},
    }
    engine = RAGStore(config=config)

    code = (
        "import os\nimport sys\n\n"
        "class HeavyService:\n"
        "    def method_one(self):\n"
        "        x = 1\n"
        "        y = 2\n"
        "        return x + y\n\n"
        "    def method_two(self):\n"
        "        a = 'alpha'\n"
        "        b = 'beta'\n"
        "        return a + b\n"
    )

    chunks = engine._chunks(code, path="service.py")
    assert len(chunks) >= 2
    # Check that method chunks contain class context header
    assert any("class HeavyService" in c and "method_one" in c for c in chunks)
    assert any("class HeavyService" in c and "method_two" in c for c in chunks)


def test_python_ast_chunking_large_function_has_enclosing_header(tmp_path: Path) -> None:
    config = {
        "server": {"state_dir": str(tmp_path)},
        "rag": {"chunk_chars": 150, "chunk_overlap_chars": 10},
    }
    engine = RAGStore(config=config)

    long_func = (
        "def compute_heavy_pipeline(data: list[int]) -> int:\n"
        + "".join([f"    step_{i} = data[{i % 5}] * {i}\n" for i in range(25)])
        + "    return sum(data)\n"
    )

    chunks = engine._chunks(long_func, path="pipeline.py")
    assert len(chunks) > 1
    # Subsequent sub-slices of the large function should contain the enclosing signature header
    for c in chunks[1:]:
        assert "[Enclosing:" in c or "def compute_heavy_pipeline" in c


def test_brace_language_chunking_with_context(tmp_path: Path) -> None:
    config = {
        "server": {"state_dir": str(tmp_path)},
        "rag": {"chunk_chars": 200, "chunk_overlap_chars": 20},
    }
    engine = RAGStore(config=config)

    ts_code = (
        "import { Router } from 'express';\n\n"
        "export class OrderController {\n"
        "    async getOrder(id: string) {\n"
        "        const order = await db.find(id);\n"
        "        return order;\n"
        "    }\n"
        "    async cancelOrder(id: string) {\n"
        "        await db.cancel(id);\n"
        "        return true;\n"
        "    }\n"
    )

    chunks = engine._chunks(ts_code, path="order.ts")
    assert len(chunks) >= 1
    assert any("OrderController" in c for c in chunks)


@pytest.mark.parametrize("cap", [200, 220])
def test_markdown_keeps_fitting_fenced_exception_and_return_together(cap: int) -> None:
    from local_ai_hub.rag_chunking import _markdown_heading_chunks

    fence = (
        "```python\nif count > 7:\n    raise ValueError('bad')\n\n"
        "else:\n    return count\n```\n"
    )
    source = "# Limits\n" + "Context detail " * 8 + "\n\n" + fence + "\n" + "Other context " * 8 + "\n"
    chunks = _markdown_heading_chunks(source, cap, 0)
    assert sum(fence in chunk for chunk in chunks) == 1
    assert all(len(chunk) <= cap for chunk in chunks)
    assert "Context detail " * 8 in "".join(chunks)
    assert "Other context " * 8 in "".join(chunks)


@pytest.mark.parametrize("marker", ["```", "~~~"])
def test_markdown_fence_info_string_does_not_create_false_heading(marker: str) -> None:
    from local_ai_hub.rag_chunking import _markdown_heading_chunks

    fence = f"{marker}text\nfirst\n{marker}not-closing\n# Inside fence\nsecond\n{marker}  \n"
    source = "# Actual\nIntro " + "a " * 60 + "\n\n" + fence + "\n" + "tail " * 40 + "\n# End\nlast\n"
    chunks = _markdown_heading_chunks(source, 120, 0)
    assert sum(fence in chunk for chunk in chunks) == 1
    assert not any("[Section: Inside fence]" in chunk for chunk in chunks)
    assert all(len(chunk) <= 120 for chunk in chunks)
    assert "# End\nlast" in "".join(chunks)


def test_markdown_oversize_fence_keeps_all_content_under_existing_bounds() -> None:
    from local_ai_hub.rag_chunking import _markdown_heading_chunks

    code_lines = [f"    value_{i:02} = {i}\n" for i in range(24)]
    source = "# Example\n\n```python\n" + "".join(code_lines) + "```\n"
    for overlap in (0, 20):
        chunks = _markdown_heading_chunks(source, 120, overlap)
        assert len(chunks) > 1
        assert all(len(chunk) <= 120 for chunk in chunks)
        assert all(line.rstrip() in "".join(chunks) for line in code_lines)
        assert "```python\n" in "".join(chunks)
        assert "```\n" in "".join(chunks)


def test_markdown_paragraph_units_preserve_exact_source_text() -> None:
    from local_ai_hub.rag_chunking import _markdown_paragraph_units

    samples = [
        "ordinary\n\nprose\n",
        "before\n\n````text\nfirst\n\n```\n# inside\n````\nafter\n",
        "~~~text\nfirst\n~~~not-closing\n\nsecond\n~~~  \n",
        "before\n```text\nunclosed\n\nlast",
        "before\r\n\r\n~~~text\r\nline\r\n~~~\r\nafter",
    ]
    for source in samples:
        assert "".join(_markdown_paragraph_units(source)) == source
    assert list(_markdown_paragraph_units(samples[0])) == ["ordinary", "\n\n", "prose\n"]
