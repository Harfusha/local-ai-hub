"""Source quote evidence uses the same physical line boundaries as source paging."""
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


LINE_BREAK = re.compile(r"\r\n|[\r\n]")


def reference(content, quotes, hints=None):
    lines = list(io.StringIO(content, newline=""))
    endings = [m.end() for m in LINE_BREAK.finditer(content)]
    matches = []
    for index, quote in enumerate(quotes):
        hint = hints[index] if hints is not None else None
        if hint is None:
            start, end = 0, len(content)
        elif hint > len(lines):
            matches.append(None)
            continue
        else:
            start = sum(map(len, lines[:hint - 1]))
            extent = len(list(LINE_BREAK.finditer(quote))) + 1
            end = start + sum(map(len, lines[hint - 1:hint - 1 + extent]))
        offset = content.find(quote, start, end)
        if offset < 0 or content.find(quote, offset + 1, end) >= 0:
            matches.append(None)
            continue
        matches.append({
            "start_line": 1 + sum(pos <= offset for pos in endings),
            "end_line": 1 + sum(pos <= offset + len(quote) - 1 for pos in endings),
        })
    return matches


class SourceQuoteHintTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "source.txt"

    def read(self, content, quotes, hints=None):
        data = content.encode()
        self.path.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        result = source_slice.locate_source_quotes(
            str(self.root), self.path.name, quotes, line_starts=hints,
            expected_file_sha256=digest,
        )
        self.assertTrue(result["success"], result)
        self.assertEqual(result["relative_path"], self.path.name)
        self.assertEqual(result["file_sha256"], digest)
        self.assertNotIn("_content", result)
        self.assertNotIn("text", result)
        self.assertEqual(result["total_lines"], len(list(io.StringIO(content, newline=""))))
        return result["matches"]

    def test_unicode_separators_are_not_source_lines_or_fake_uniqueness(self):
        content = "dup text\u2028dup text\v\x85\f\u2029\nactual second\n"
        self.assertEqual(
            self.read(content, ["dup text", "dup text", "actual second"], [1, 2, 2]),
            [None, None, {"start_line": 2, "end_line": 2}],
        )
        self.assertEqual(
            self.read("before\u2028still line\nnext line", ["still line"], [1]),
            [{"start_line": 1, "end_line": 1}],
        )

    def test_cr_only_and_mixed_multiline_quote_locations(self):
        content = "preamble\rmarker one\rmarker two\r\nthird line\nend"
        quotes = ["marker one\rmarker two", "marker two\r\nthird line", "third line"]
        expected = [{"start_line": 2, "end_line": 3},
                    {"start_line": 3, "end_line": 4},
                    {"start_line": 4, "end_line": 4}]
        self.assertEqual(self.read(content, quotes), expected)
        self.assertEqual(self.read(content, quotes, [2, 3, 4]), expected)

    def test_last_character_newline_and_empty_line_are_not_discarded(self):
        content = "preamble\nmarker\r\n\r\nnext\n"
        self.assertEqual(
            self.read(content, ["marker\r\n\r\n", "\nnext", "marker\r"]),
            [{"start_line": 2, "end_line": 3},
             {"start_line": 3, "end_line": 4},
             {"start_line": 2, "end_line": 2}],
        )

    def test_hinted_duplicates_and_mixed_none_preserve_order_and_exact_scope(self):
        content = "one\nrepeated text\nspacer\nrepeated text\nunique end\n"
        quote = "repeated text"
        self.assertEqual(
            self.read(content, [quote, "unique end", quote, quote, quote, quote],
                      [4, None, 2, None, 5, 2]),
            [{"start_line": 4, "end_line": 4}, {"start_line": 5, "end_line": 5},
             {"start_line": 2, "end_line": 2}, None, None,
             {"start_line": 2, "end_line": 2}],
        )
        self.assertEqual(self.read("aaaaaa", ["aaaa"]), [None])

    def test_no_full_splitlines_or_prefix_copy_for_deep_hints(self):
        class TrackedText(str):
            split_calls = 0
            large_slices = 0

            def splitlines(self, *args, **kwargs):
                self.split_calls += 1
                return super().splitlines(*args, **kwargs)

            def __getitem__(self, key):
                if isinstance(key, slice) and (
                    (key.stop if key.stop is not None else len(self)) -
                    (key.start if key.start is not None else 0) > 1024
                ):
                    self.large_slices += 1
                return super().__getitem__(key)

        content = TrackedText("\n" * 8000 + "marker text\n")
        document = {
            "success": True, "action": "source", "path": str(self.path),
            "relative_path": self.path.name, "file_sha256": "synthetic",
            "total_lines": 8001, "_content": content,
        }
        with patch.object(source_slice, "read_source_document", return_value=document):
            result = source_slice.locate_source_quotes(
                str(self.root), self.path.name, ["marker text", "marker text"],
                line_starts=[8001, None],
            )
        self.assertEqual(result["matches"], [{"start_line": 8001, "end_line": 8001}] * 2)
        self.assertEqual(content.split_calls, 0)
        self.assertEqual(content.large_slices, 0)

    def test_seeded_randomized_against_physical_line_oracle(self):
        rng = random.Random(20261227)
        tokens = ["alpha", "β", "🐱", "\r", "\n", "\r\n", "\u2028", "\v"]
        for _ in range(250):
            content = "".join(rng.choices(tokens, k=rng.randrange(5, 100)))
            count = len(list(io.StringIO(content, newline="")))
            quotes, hints = [], []
            for _ in range(8):
                begin = rng.randrange(0, len(content) - 3)
                quote = content[begin:begin + rng.randrange(4, 17)]
                if rng.randrange(5) == 0:
                    quote = "not present synthetic quote"
                quotes.append(quote)
                hints.append(None if rng.randrange(3) == 0 else rng.randint(1, count + 2))
            self.assertEqual(self.read(content, quotes, hints), reference(content, quotes, hints))

    def test_one_file_read_one_digest_and_exact_stale_refusal(self):
        self.path.write_bytes(b"first\nmarker text\n")
        digest = hashlib.sha256(self.path.read_bytes()).hexdigest()
        with (
            patch.object(source_slice.os, "fdopen", wraps=source_slice.os.fdopen) as handles,
            patch.object(source_slice.hashlib, "sha256", wraps=source_slice.hashlib.sha256) as hashes,
        ):
            result = source_slice.locate_source_quotes(
                str(self.root), self.path.name, ["marker text", "first"], line_starts=[2, None],
                expected_file_sha256=digest,
            )
            self.assertTrue(result["success"], result)
            self.assertEqual(handles.call_count, 1)
            self.assertEqual(hashes.call_count, 1)
        self.path.write_bytes(b"changed\n")
        stale = source_slice.locate_source_quotes(
            str(self.root), self.path.name, ["marker text"], expected_file_sha256=digest,
        )
        self.assertFalse(stale["success"])
        self.assertNotIn("matches", stale)
        self.assertNotIn("_content", stale)
        with patch.object(source_slice.os, "open", side_effect=AssertionError("must not read")):
            invalid = source_slice.locate_source_quotes(
                str(self.root), self.path.name, ["marker text"], line_starts=[True],
            )
        self.assertFalse(invalid["success"])

    def test_hints_outside_physical_source_and_empty_source(self):
        self.assertEqual(self.read("one\r\ntwo", ["one\r", "two\r"], [3, 10]), [None, None])
        self.assertEqual(self.read("", ["not found"], [1]), [None])
