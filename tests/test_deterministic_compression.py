import unittest

from local_ai_hub.diagnostic_compression import compress_diagnostic_text
from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.budget import estimate_tokens


class DiagnosticCompressionTests(unittest.TestCase):
    def test_empty_input_keeps_success_shape(self):
        self.assertEqual(
            compress_diagnostic_text(""),
            {"success": True, "text": "", "confidence": 1.0, "deterministic": True},
        )

    def test_narrative_without_diagnostics_is_rejected(self):
        result = compress_diagnostic_text("A calm day in the garden.\nThe sun is warm.")

        self.assertEqual(result, {"success": False, "confidence": 0.2, "reason": "narrative/non-diagnostic input"})

    def test_diagnostic_lines_keep_context_and_original_numbers(self):
        result = compress_diagnostic_text("boot\nINFO ready\nERROR disk full\nretry\nERROR disk full\nclosed", target_tokens=1)

        self.assertEqual(result["text"], "1: boot\n2: INFO ready\n3: ERROR disk full\n4: retry\n5: ERROR disk full\n6: closed")
        self.assertEqual(result["confidence"], 0.8533)
        self.assertEqual(result["original_lines"], 6)
        self.assertEqual(result["selected_lines"], 6)

    def test_repeated_lines_are_summarized_after_selected_excerpt(self):
        result = compress_diagnostic_text("same\nsame\nsame\nERROR stopped")

        self.assertTrue(result["success"])
        self.assertIn("REPEATED: 3x same", result["text"])

    def test_engine_method_preserves_compressor_behavior(self):
        text = "boot\nERROR stopped"

        self.assertEqual(DeterministicEngine.compress_text(object.__new__(DeterministicEngine), text), compress_diagnostic_text(text))


    def test_long_unicode_lines_respect_budget_and_keep_errors(self):
        text = "startup " + "ž" * 10000 + "\nERROR disk failed " + "界" * 10000
        result = compress_diagnostic_text(text, target_tokens=128)
        self.assertTrue(result["excerpt_truncated"])
        self.assertIn("ERROR disk failed", result["text"])
        self.assertIn("diagnostic excerpt truncated", result["text"])
        self.assertLessEqual(estimate_tokens(result["text"]), 128)


if __name__ == "__main__":
    unittest.main()


def _pretty_json_fixture():
    # Keep lexical forms, object order, literal string spaces and escapes.
    indent = " " * 95
    lines = [
        '{',
        indent + r'"z": "  žluťoučký  kůň\t\n\"x\" \\ y \u00e9  ",',
        indent + '"b": 1.2300e+04,',
        indent + '"a": -0,',
        indent + '"items": [ true, null, {"m": 0.000100} ]',
        '}',
    ]
    text = " \r\n" + "\r\n".join(lines) + "\r\n\t"
    compact = r'{"z":"  žluťoučký  kůň\t\n\"x\" \\ y \u00e9  ","b":1.2300e+04,"a":-0,"items":[true,null,{"m":0.000100}]}'
    return text, compact


def test_lossless_json_compression_preserves_lexemes_escapes_and_order():
    import json

    text, compact = _pretty_json_fixture()
    assert estimate_tokens(text) > 128
    assert estimate_tokens(compact) <= 128
    result = compress_diagnostic_text(text, 128)
    assert result["text"] == compact
    assert result["lossless"] is True
    assert result["confidence"] == 1.0
    assert result["deterministic"] is True
    assert result["compression_kind"] == "json_whitespace"
    assert json.loads(result["text"]) == json.loads(text)
    array = compress_diagnostic_text('[ {"n": 2.000}, "  white space  " ]', 128)
    assert array["text"] == '[{"n":2.000},"  white space  "]'
    assert array["lossless"] is True


def test_lossless_json_compression_does_not_claim_invalid_or_over_budget():
    for value in (
        '{"a": 1, "a": 2}', r'{"a": 1, "\u0061": 2}', '{"x": {"b": 1, "b": 2}}',
        '{"a": NaN}', '{"a": Infinity}', '[ -Infinity ]', '[1 2]', '{"a": 1} trailing',
        '{"a": 1,}', '{"a": "x}', '42', '"not an object"', '{"a": "' + 'x' * 600 + '"}',
        '{' + ' ' * 1_000_001 + '"a": 1}',
    ):
        result = compress_diagnostic_text(value, 128)
        assert not result.get("lossless")
        assert result.get("compression_kind") != "json_whitespace"


def test_default_json_compression_avoids_model_but_explicit_selection_stays_intact():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from local_ai_hub.service_code_assist import compress

    text, compact = _pretty_json_fixture()
    for override in ({}, {"model": "fast-local"}, {"model_role": "fast_code"},
                     {"instruction": "Keep only the numeric fields."}):
        engine = object.__new__(DeterministicEngine)
        generate = Mock(return_value={"success": True, "text": "Model fixture."})
        service = SimpleNamespace(
            config={"models": {"general": "general-local", "fast_code": "fast-local"}},
            deterministic=engine, laya_advisory_available=lambda: False, _generate=generate,
            artifacts=SimpleNamespace(compact=lambda value, **kwargs: value),
        )
        result = compress(service, {"text": text, "target_tokens": 128, **override})
        assert result["success"] is True
        if not override:
            assert result["text"] == compact
            assert result["lossless"] is True
            assert result["compression"]["ollama_calls"] == 0
            generate.assert_not_called()
        else:
            assert result["text"] == "Model fixture."
            assert generate.call_count == 1


def test_json_minification_does_not_replace_unfit_or_disabled_compression_model_route():
    from types import SimpleNamespace
    from unittest.mock import Mock

    from local_ai_hub.service_code_assist import compress

    text, _ = _pretty_json_fixture()
    for payload, config in (
        ({"text": '{"a":"' + 'x' * 600 + '"}'}, {}),
        ({"text": text}, {"deterministic": {"compression": False}}),
        ({"text": '{"a":1,"a":2}'}, {}),
    ):
        generate = Mock(return_value={"success": True, "text": "Model fixture."})
        service = SimpleNamespace(
            config={"models": {"general": "general-local"}, **config},
            deterministic=object.__new__(DeterministicEngine),
            laya_advisory_available=lambda: False, _generate=generate,
            artifacts=SimpleNamespace(compact=lambda value, **kwargs: value),
        )
        result = compress(service, {"target_tokens": 128, **payload})
        assert result["success"] is True
        assert result["text"] == "Model fixture."
        assert generate.call_count == 1
