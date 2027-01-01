from __future__ import annotations

import re
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from local_ai_hub.budget import estimate_tokens
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.diagnostic_compression import compress_diagnostic_text
from local_ai_hub.service_code_assist import compress


MARKER = "[... diagnostic excerpt truncated ...]"


def source_rows(result):
    return [(int(match.group(1)), match.group(2)) for line in result["text"].splitlines()
            if (match := re.fullmatch(r"(\d+): (.*)", line))]


class TestDiagnosticPriority(unittest.TestCase):
    def assert_bounded_excerpt(self, result, original, target=128):
        self.assertTrue(result["success"])
        self.assertTrue(result["deterministic"])
        self.assertTrue(result["excerpt_truncated"])
        self.assertEqual(result["text"].splitlines()[-1], MARKER)
        self.assertEqual(result["text"].count(MARKER), 1)
        self.assertEqual(result["original_lines"], len(original))
        self.assertEqual(result["selected_lines"], len(result["text"].splitlines()) - 1)
        self.assertLessEqual(estimate_tokens(result["text"]), target)
        rows = source_rows(result)
        self.assertEqual([number for number, _ in rows], sorted({number for number, _ in rows}))
        for number, text in rows:
            if text.endswith("... [line truncated]"):
                self.assertTrue(original[number - 1].startswith(text[:-len("... [line truncated]")]))
            else:
                self.assertEqual(text, original[number - 1])

    def test_line_limit_keeps_later_unique_failure_before_successes(self):
        lines = [f"SUCCESS stage {i}" for i in range(35)] + ["ERROR final commit failed"]
        result = compress_diagnostic_text("\n".join(lines), 128)
        self.assertIn((36, lines[-1]), source_rows(result))
        self.assert_bounded_excerpt(result, lines)
        self.assertGreaterEqual(result["confidence"], 0.88)

    def test_distinct_critical_lines_precede_repeated_critical_lines(self):
        lines = [f"ERROR stage {i}" for i in range(6) for _ in range(2)] + ["ERROR final issue"]
        result = compress_diagnostic_text("\n".join(lines), 128)
        self.assertIn((13, lines[-1]), source_rows(result))
        retained = {text for _, text in source_rows(result)}
        self.assertTrue({f"ERROR stage {i}" for i in range(6)} <= retained)
        self.assert_bounded_excerpt(result, lines)

    def test_byte_limit_prioritizes_late_error_over_long_warnings(self):
        lines = ["WARNING stage " + str(i) + ": " + "界" * 250 for i in range(3)]
        lines.append("ERROR failed after warnings")
        result = compress_diagnostic_text("\n".join(lines), 128)
        self.assertIn((4, lines[-1]), source_rows(result))
        self.assert_bounded_excerpt(result, lines)

    def test_service_uses_actual_deterministic_compressor_without_model(self):
        lines = [f"PASSED step {i}" for i in range(30)] + ["FATAL final dispatch failed"]
        generate = Mock(side_effect=AssertionError("unexpected model call"))
        service = SimpleNamespace(
            config={"models": {"general": "fixture"}}, deterministic=object.__new__(DeterministicEngine),
            _generate=generate,
        )
        result = compress(service, {"text": "\n".join(lines), "target_tokens": 128})
        self.assertEqual(result["compression"]["ollama_calls"], 0)
        generate.assert_not_called()
        self.assertIn((31, lines[-1]), source_rows(result))
        self.assert_bounded_excerpt(result, lines)

    def test_small_selection_and_coordinates_are_exactly_unchanged(self):
        text = "boot\nINFO ready\nERROR disk full\nretry\nERROR disk full\nclosed"
        result = compress_diagnostic_text(text, 1)
        self.assertEqual(result, {
            "success": True, "text": "1: boot\n2: INFO ready\n3: ERROR disk full\n4: retry\n5: ERROR disk full\n6: closed",
            "confidence": 0.8533, "deterministic": True, "original_lines": 6, "selected_lines": 6,
        })

    def test_small_repeated_line_summary_stays_exact(self):
        result = compress_diagnostic_text("same\nsame\nsame\nERROR stopped")
        self.assertEqual(result["text"], "1: same\n2: same\n4: ERROR stopped\nREPEATED: 3x same")
        self.assertNotIn("excerpt_truncated", result)

    def test_lossless_json_and_narrative_contracts_stay_exact(self):
        result = compress_diagnostic_text('{\n  "literal": "ERROR  message",\n  "n": 1.2300e+04\n}', 128)
        self.assertEqual(result["text"], '{"literal":"ERROR  message","n":1.2300e+04}')
        self.assertTrue(result["lossless"])
        self.assertEqual(result["confidence"], 1.0)
        self.assertNotIn("excerpt_truncated", result)
        self.assertEqual(compress_diagnostic_text("A calm day in the garden.\nThe sun is warm."), {
            "success": False, "confidence": 0.2, "reason": "narrative/non-diagnostic input",
        })


if __name__ == "__main__":
    unittest.main()
