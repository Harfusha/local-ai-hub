"""Exact source-window projection without repeated whole-file StringIO allocations."""
from __future__ import annotations

import hashlib
import io
import random
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_ai_hub import source_slice


def reference(content, start, end, size, offset):
    """The original source line/range semantics, kept as an independent oracle."""
    lines = list(io.StringIO(content, newline=""))
    if start > len(lines) and not (not lines and start == 1):
        return "line_start exceeds the source line count"
    selected = "".join(lines[start - 1:end])
    if offset > len(selected):
        return "offset exceeds the selected source range"
    text = selected[offset:offset + size]
    next_offset = offset + len(text) if offset + len(text) < len(selected) else None
    returned_end = offset + len(text)
    start_breaks = end_breaks = 0
    for match in re.finditer(r"\r\n|[\r\n]", selected):
        if match.end() > returned_end:
            break
        start_breaks += match.end() <= offset
        end_breaks += match.end() < returned_end
    first = start + start_breaks
    last = start + end_breaks if text else first - 1
    truncated = offset != 0 or next_offset is not None
    return {
        "text": text, "line_start": first, "line_end": last,
        "total_lines": len(lines), "requested_line_start": start,
        "requested_line_end": end, "offset": offset, "next_offset": next_offset,
        "truncated": truncated, "complete": not truncated,
    }


class SourceWindowEfficiencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "source.txt"

    def read(self, content, start=1, end=3, size=100, offset=0):
        data = content.encode("utf-8")
        self.path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        return source_slice.read_source_slice(
            str(self.root), self.path.name, line_start=start, line_end=end, max_chars=size,
            offset=offset, expected_file_sha256=digest if offset else "",
        )

    def assert_reference(self, content, start, end, size, offset):
        expected = reference(content, start, end, size, offset)
        actual = self.read(content, start, end, size, offset)
        if isinstance(expected, str):
            self.assertFalse(actual["success"])
            self.assertEqual(actual["error"], expected)
            self.assertIs(actual["terminal"], True)
            self.assertIs(actual["retryable"], False)
        else:
            self.assertTrue(actual["success"], actual)
            self.assertEqual({key: actual[key] for key in expected}, expected)
            self.assertEqual(actual["file_sha256"], hashlib.sha256(content.encode()).hexdigest())
            self.assertEqual(actual["relative_path"], self.path.name)
            self.assertNotIn("_content", actual)

    def test_direct_page_never_constructs_whole_file_stringio(self):
        content = "\r\n" + "α🐱\u2028\v\r" + "line\n" * 2000
        self.path.write_bytes(content.encode())
        with patch.object(io, "StringIO", wraps=io.StringIO) as copies:
            result = source_slice.read_source_slice(
                str(self.root), self.path.name, line_start=1771, line_end=1780, max_chars=64
            )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["line_start"], 1771)
        self.assertEqual(copies.call_count, 0)

    def test_all_cr_lf_crlf_and_unicode_separator_page_boundaries(self):
        for content in (
            "", "one", "\r", "\n", "\r\n", "a\rb\r\nc\n",
            "a\v\f\x85\u2028\u2029🐱\r\r\n\nend",
            "α🐱\r\nβ\r\nlast",
        ):
            lines = list(io.StringIO(content, newline=""))
            for start in range(1, len(lines) + 2):
                for end in (start, start + 2):
                    for offset in range(0, len("".join(lines[start - 1:end])) + 2):
                        for size in (1, 2, 5):
                            self.assert_reference(content, start, end, size, offset)

    def test_seeded_randomized_exact_page_projection(self):
        rng = random.Random(20261227)
        alphabet = ["a", "β", "🐱", "\r", "\n", "\r\n", "\u2028", "\v"]
        for _ in range(350):
            content = "".join(rng.choices(alphabet, k=rng.randrange(0, 250)))
            lines = list(io.StringIO(content, newline=""))
            start = rng.randint(1, len(lines) + 2)
            end = start + rng.randrange(0, 20)
            chars = len("".join(lines[start - 1:end]))
            offset = rng.randint(0, chars + 1)
            self.assert_reference(content, start, end, rng.randrange(1, 70), offset)

    def test_deep_mixed_newline_page_and_exact_line_boundaries(self):
        content = "α\r\nβ\rγ\n\n" * 1800 + "end🐱"
        for start in (199, 200, 201, 202, 997, 4096, 7199, 7200, 7201, 7202):
            for offset in (0, 1, 3, 10, 11):
                self.assert_reference(content, start, start + 7, 9, offset)

    def test_full_bound_dense_and_giant_line_without_false_truncation(self):
        dense = "\n" * source_slice.MAX_SOURCE_BYTES
        self.path.write_bytes(dense.encode())
        result = source_slice.read_source_slice(
            str(self.root), self.path.name,
            line_start=source_slice.MAX_SOURCE_BYTES - 4,
            line_end=source_slice.MAX_SOURCE_BYTES, max_chars=3,
        )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["total_lines"], source_slice.MAX_SOURCE_BYTES)
        self.assertEqual(result["text"], "\n" * 3)
        self.assertEqual(result["next_offset"], 3)
        self.assertEqual(result["line_end"], source_slice.MAX_SOURCE_BYTES - 2)
        giant = "x" * (source_slice.MAX_SOURCE_BYTES - 2) + "\r\n"
        self.path.write_bytes(giant.encode())
        digest = hashlib.sha256(giant.encode()).hexdigest()
        result = source_slice.read_source_slice(
            str(self.root), self.path.name, line_start=1, line_end=1,
            max_chars=1, offset=source_slice.MAX_SOURCE_BYTES - 1, expected_file_sha256=digest,
        )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["text"], "\n")
        self.assertEqual((result["line_start"], result["line_end"]), (1, 1))
        self.assertIsNone(result["next_offset"])

    def test_revisions_and_confinement_stay_fenced_without_extra_read(self):
        self.path.write_bytes(b"first\nsecond\n")
        with (
            patch.object(source_slice.os, "fdopen", wraps=source_slice.os.fdopen) as reads,
            patch.object(source_slice.hashlib, "sha256", wraps=source_slice.hashlib.sha256) as hashes,
        ):
            initial = source_slice.read_source_slice(str(self.root), self.path.name, max_chars=2)
            self.assertTrue(initial["success"])
            self.assertEqual(reads.call_count, 1)
            self.assertEqual(hashes.call_count, 1)
        self.path.write_bytes(b"changed\n")
        stale = source_slice.read_source_slice(
            str(self.root), self.path.name, offset=2, expected_file_sha256=initial["file_sha256"]
        )
        self.assertFalse(stale["success"])
        self.assertNotIn("text", stale)
        self.assertIn("revision changed", stale["error"])
        missing = source_slice.read_source_slice(str(self.root), self.path.name, offset=2)
        self.assertFalse(missing["success"])
        workspace = self.root / "sub"
        workspace.mkdir()
        denied = source_slice.read_source_slice(str(workspace), str(self.path))
        self.assertFalse(denied["success"])
        self.assertNotIn("text", denied)

    def test_query_window_and_public_bounds_unchanged(self):
        self.path.write_bytes(b"first\n" * 100 + b"def needle():\n    return 42\n")
        with (
            patch.object(source_slice.os, "fdopen", wraps=source_slice.os.fdopen) as reads,
            patch.object(source_slice.hashlib, "sha256", wraps=source_slice.hashlib.sha256) as hashes,
        ):
            result = source_slice.read_source_query_slice(str(self.root), self.path.name, query="needle")
            self.assertTrue(result["query_match"])
            self.assertIn("def needle():", result["text"])
            self.assertEqual(result["line_start"], 81)
            self.assertEqual(reads.call_count, 1)
            self.assertEqual(hashes.call_count, 1)
        invalid = source_slice.read_source_slice(str(self.root), self.path.name, line_end=201)
        self.assertFalse(invalid["success"])
        self.assertIn("200", invalid["error"])
        self.path.write_bytes(b"x" * (source_slice.MAX_SOURCE_BYTES + 1))
        oversize = source_slice.read_source_slice(str(self.root), self.path.name)
        self.assertFalse(oversize["success"])
        self.assertIn("4 MiB", oversize["error"])
