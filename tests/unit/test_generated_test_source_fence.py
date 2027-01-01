from __future__ import annotations

import re
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from local_ai_hub.budget import estimate_tokens
from local_ai_hub.service_code_assist import generate_tests, generate_tests_for_diff


class TestGeneratedSourceFence(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.services = SimpleNamespace(
            config={"models": {"fast_code": "fixture"}}, deterministic=None,
            _generate=self.generate,
        )

    def generate(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return {"success": True, "text": "def test_fixture():\n    assert True\n"}

    def assert_source_block(self, source, *, diff=False):
        self.assertEqual(len(self.calls), 1)
        args, kwargs = self.calls[0]
        self.assertEqual(args[0], "fixture")
        self.assertEqual(args[2:], ("You are an expert test engineer.", 1500, 0.2))
        self.assertEqual(kwargs, {"source": "generate_tests", "priority": 5,
                                  "adaptive_output": True})
        prompt = args[1]
        heading = "Git diff:\n" if diff else "File: example.py\nSymbol: example\n\n"
        start = prompt.index(heading) + len(heading)
        opening = re.match(r"(`{3,})(diff)?\n", prompt[start:])
        self.assertIsNotNone(opening)
        fence = opening.group(1)
        self.assertEqual(opening.group(2), "diff" if diff else None)
        source_start = start + opening.end()
        closing = re.search(r"(?m)^[ ]{0,3}" + fence + r"`*[ \t]*\r?$",
                            prompt[source_start:])
        self.assertIsNotNone(closing)
        self.assertEqual(prompt[source_start:source_start + closing.start()], source + "\n")
        # No content or generated requirement was inserted inside the source.
        self.assertIn("\n\nRequirements:\n", prompt[source_start + closing.end():])
        return prompt, fence

    def direct(self, code, **kwargs):
        return generate_tests(self.services, {
            "code": code, "path": "example.py", "symbol": "example",
            "framework": "pytest", **kwargs,
        })

    def test_normal_source_prompt_is_unchanged(self):
        source = "def example():\n    return 42\n"
        self.assertTrue(self.direct(source)["success"])
        prompt, fence = self.assert_source_block(source)
        self.assertEqual(fence, "```")
        self.assertEqual(prompt, (
            "Generate idiomatic, self-contained unit tests using pytest for this code:\n\n"
            "File: example.py\nSymbol: example\n\n```\n" + source + "\n```\n\n"
            "Requirements:\n"
            "- Cover happy path, edge cases, and error conditions\n"
            "- Use proper assertions\n"
            "- Return ONLY the executable test code inside markdown code blocks\n"
        ))

    def test_markdown_example_in_multiline_documentation(self):
        source = ('def example():\n    """Rendered sample:\n```text\nsample\n```\n'
                  '    """\n    return 42\n')
        self.assertTrue(self.direct(source)["success"])
        _, fence = self.assert_source_block(source)
        self.assertEqual(fence, "````")

    def test_crlf_unicode_and_longer_nested_fences_preserve_literal_source(self):
        source = ('def example():\r\n    """Příklad:\r\n``````text\r\nřádek\r\n'
                  '``````\r\n    """\r\n    return 42')
        self.assertTrue(self.direct(source)["success"])
        _, fence = self.assert_source_block(source)
        self.assertEqual(fence, "```````")

    def test_diff_with_markdown_context_line_keeps_tail(self):
        source = ('diff --git a/readme.md b/readme.md\n--- a/readme.md\n+++ b/readme.md\n'
                  '@@ -1,3 +1,3 @@\n ```text\n-old\n+new\n ```\n')
        with patch("local_ai_hub.repository_scope.authorized_repository_root", return_value="/synthetic"), \
             patch("local_ai_hub.repo_knowledge.build_knowledge_context",
                   return_value={"status": "uninitialized"}):
            result = generate_tests_for_diff(self.services, "/synthetic", diff=source)
        self.assertTrue(result["success"])
        _, fence = self.assert_source_block(source, diff=True)
        self.assertEqual(fence, "````")

    def test_reviewed_advisory_context_keeps_source_intact_and_budgeted(self):
        source = ('def example():\n    """Example:\n```python\nvalue = 1\n```\n'
                  '    """\n    return 42')
        advisory = "Reviewed declaration fixture."
        with patch("local_ai_hub.repository_scope.authorized_repository_root", return_value="/synthetic"), \
             patch("local_ai_hub.repo_knowledge.build_knowledge_context", return_value={
                 "status": "available", "text": advisory, "context_records": [],
             }) as knowledge:
            result = self.direct(source, root="/synthetic")
        self.assertTrue(result["success"])
        prompt, fence = self.assert_source_block(source)
        self.assertEqual(knowledge.call_count, 1)
        self.assertEqual(knowledge.call_args.kwargs["token_budget"], 398)
        self.assertEqual(prompt.count(advisory), 1)
        source_context = "File: example.py\nSymbol: example\n\n" + fence + "\n" + source + "\n" + fence + "\n\n"
        technical = prompt.split(advisory + "\n\n", 1)[1].split("Requirements:\n", 1)[0]
        self.assertEqual(technical, source_context)
        self.assertLessEqual(estimate_tokens(advisory + "\n\n" + technical),
                             estimate_tokens(source_context) + 640)
        self.assertEqual(result["business_logic_context"]["declaration_context"]["included_count"], 0)

    def test_ordinary_no_model_paths_unchanged(self):
        cancel = threading.Event()
        cancel.set()
        result = generate_tests(self.services, {"code": "value = 1"}, cancel_event=cancel)
        self.assertTrue(result["cancelled"])
        self.assertEqual(generate_tests(self.services, {})["error_code"], "source_unavailable")
        result = self.direct("value = 1", template_only=True)
        self.assertTrue(result["requires_review"])
        self.assertEqual(result["method"], "template-scaffold")
        self.assertEqual(self.calls, [])
