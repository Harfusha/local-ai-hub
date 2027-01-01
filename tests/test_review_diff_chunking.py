from pathlib import Path
import json
import sys
import unittest
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_ai_hub.budget import estimate_tokens
from local_ai_hub.model_policy import ModelExecutionPolicy
from local_ai_hub.router import ModelRouter
from local_ai_hub.services import (
    LocalAIServices,
    _merge_review_segment_results,
    _review_text_error,
    _split_review_diff,
)


class ReviewDiffChunkingTests(unittest.TestCase):
    def _services(self, diff_text, estimated_tokens, changed_files=None):
        services = MagicMock(spec=LocalAIServices)
        config = {
            "models": {
                "fast_code": "qwen2.5-coder:3b-instruct-q5_K_M",
                "heavy_code": "qwen2.5-coder:7b-instruct-q5_K_M",
                "reasoning": "qwen2.5-coder:7b-instruct-q5_K_M",
                "general": "qwen2.5-coder:3b-instruct-q5_K_M",
            },
            "routing": {"prefer_resident_model": False},
            "model_execution": {
                "fast": {"context_tokens": 8192, "large_context_tokens": 8192, "max_context_tokens": 8192},
                "smart": {"context_tokens": 8192, "large_context_tokens": 8192, "max_context_tokens": 8192},
            },
            "token_saving": {"max_local_input_tokens": 8192, "max_local_output_tokens": 2400},
        }
        services.config = config
        services.router = ModelRouter(config)
        services.model_policy = ModelExecutionPolicy(config)
        services._resident_optimize = lambda route, task_type, complexity: route
        services.vram_balancer = None
        services.deterministic = MagicMock()
        services.deterministic.diff_facts.return_value = {
            "risk": {"level": "low", "score": 0},
            "breaking_changes": [],
        }
        services.repo_diff.return_value = {
            "success": True,
            "diff": diff_text,
            "changed_files": changed_files or ["sample.py"],
            "truncated": False,
            "estimated_tokens": estimated_tokens,
            "original_estimated_tokens": estimated_tokens,
        }
        return services

    def test_unchunked_segment_merge_preserves_review_without_synthesis(self):
        calls = []

        text, metadata = _merge_review_segment_results(
            [{"text": "SUMMARY: No findings."}],
            label="Review segment",
            task_type="review",
            chunked=False,
            synthesis_context_budget=100,
            synthesis_task="unused",
            max_output_tokens=100,
            complexity="fast",

            delegate=lambda payload: calls.append(payload),
        )

        self.assertEqual(text, "SUMMARY: No findings.")
        self.assertEqual(metadata, {"enabled": False})
        self.assertEqual(calls, [])

    def test_small_diff_stays_single_request(self):
        diff_text = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
        services = self._services(diff_text, estimate_tokens(diff_text))
        calls = []
        services.delegate = lambda payload: calls.append(payload) or {
            "success": True, "text": "SUMMARY: No findings.", "model": "3b"
        }

        result = LocalAIServices.review_diff(services, {"root": "."})

        self.assertTrue(result["success"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["context"], diff_text)
        self.assertEqual(calls[0]["complexity"], "fast")
        self.assertEqual(result["diff"]["review_chunks"], 1)
        self.assertFalse(result["review_consistency"]["usable"])
        self.assertFalse(result["review_consistency"]["semantic_truth_verified"])
        self.assertTrue(result["advisory_only"])

    def test_review_prompt_receives_project_knowledge_context(self):
        diff_text = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
        services = self._services(diff_text, estimate_tokens(diff_text), changed_files=["a.py"])
        services._hybrid_context.return_value = {
            "success": True,
            "context": "BUSINESS RULE: paid orders cannot be rescheduled.",
            "evidence": [{"evidence_id": "ev-business-rule"}],
        }
        calls = []
        services.delegate = lambda payload: calls.append(payload) or {
            "success": True, "text": "SUMMARY: No findings.", "model": "3b"
        }

        LocalAIServices.review_diff(services, {"root": "."})

        assert calls
        assert "BUSINESS RULE: paid orders cannot be rescheduled." in calls[0]["static_facts"]

    def test_structured_single_diff_review_grounds_exact_citation(self):
        diff_text = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
        services = self._services(diff_text, estimate_tokens(diff_text), changed_files=['a.py'])
        report = {'verdict':'fail', 'findings':[{'title':'Incorrect value', 'body':'The new value breaks the expected behavior.', 'citation':{'path':'a.py', 'line':1, 'quote':'new'}}]}
        services.delegate = lambda payload: {'success':True, 'text':'SUMMARY: One issue.\n```json\n'+json.dumps(report)+'\n```', 'model':'3b'}
        result = LocalAIServices.review_diff(services, {'root':'.'})
        self.assertTrue(result['review_consistency']['usable'])
        self.assertFalse(result['review_consistency']['semantic_truth_verified'])

    def test_malformed_model_text_is_not_reported_as_success(self):
        diff_text = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
        services = self._services(diff_text, estimate_tokens(diff_text))
        services.delegate = MagicMock(return_value={
            "success": True, "text": "1**", "model": "7b"
        })

        result = LocalAIServices.review_diff(services, {"root": "."})

        self.assertFalse(result["success"])
        self.assertTrue(result["invalid_model_output"])
        self.assertIn("SUMMARY:", result["error"])

    def test_structured_review_does_not_trigger_format_recovery(self):
        diff_text = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
        services = self._services(diff_text, estimate_tokens(diff_text))
        calls = []

        def fake_delegate(payload):
            calls.append(payload)
            return {"success": True, "text": '{"verdict":"pass","findings":[]}', "model": "fixture"}

        services.delegate = fake_delegate
        result = LocalAIServices.review_diff(services, {"root": "."})
        self.assertTrue(result["success"])
        self.assertEqual(len(calls), 1)
        self.assertNotIn("format_recoveries", result)

    def test_malformed_review_gets_one_bounded_format_recovery(self):
        diff_text = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
        services = self._services(diff_text, estimate_tokens(diff_text))
        calls = []

        def fake_delegate(payload):
            calls.append(payload)
            if len(calls) == 1:
                return {"success": True, "text": "1**", "model": "qwen2.5-coder:3b-instruct-q5_K_M"}
            return {
                "success": True,
                "text": "SUMMARY: No actionable findings were identified.",
                "model": "qwen2.5-coder:3b-instruct-q5_K_M",
            }

        services.delegate = fake_delegate
        result = LocalAIServices.review_diff(services, {"root": "."})

        self.assertTrue(result["success"])
        self.assertEqual(len(calls), 2)
        self.assertIn("FORMAT RECOVERY", calls[1]["task"])
        self.assertEqual(calls[1]["model"], "qwen2.5-coder:3b-instruct-q5_K_M")
        self.assertTrue(result["degraded"])
        self.assertEqual(result["format_recoveries"][0]["from_model"], "qwen2.5-coder:3b-instruct-q5_K_M")

    def test_review_format_recovery_preserves_selected_model(self):
        diff_text = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
        services = self._services(diff_text, estimate_tokens(diff_text))
        services.config["models"]["reasoning"] = "qwen3.5:9b-nvfp4"
        calls = []

        def fake_delegate(payload):
            calls.append(payload)
            if len(calls) == 1:
                return {"success": True, "text": "1**", "model": "qwen2.5-coder:7b-instruct-q5_K_M"}
            return {
                "success": True,
                "text": "SUMMARY: No actionable findings were identified.",
                "model": "qwen2.5-coder:7b-instruct-q5_K_M",
            }

        services.delegate = fake_delegate
        result = LocalAIServices.review_diff(services, {"root": "."})

        self.assertTrue(result["success"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["model"], "qwen2.5-coder:7b-instruct-q5_K_M")

    def test_malformed_synthesis_falls_back_to_valid_segment_reviews(self):
        changed_lines = [f"+    value_{index} = {index}\n" for index in range(500)]
        diff_text = (
            "diff --git a/sample.py b/sample.py\n--- a/sample.py\n+++ b/sample.py\n"
            f"@@ -1,0 +1,{len(changed_lines)} @@\n"
            + "".join(changed_lines)
        )
        services = self._services(diff_text, estimate_tokens(diff_text))
        calls = []

        def fake_delegate(payload):
            calls.append(payload)
            text = (
                "SUMMARY: No actionable findings in this segment."
                if payload["context"].startswith("diff --git")
                else "1**"
            )
            return {"success": True, "text": text, "model": "7b"}

        services.delegate = fake_delegate

        result = LocalAIServices.review_diff(services, {"root": "."})

        self.assertTrue(result["success"])
        self.assertTrue(result["review_synthesis"]["degraded"])
        self.assertIn("No actionable findings", result["text"])
        self.assertNotIn("1**", result["text"])
        self.assertGreater(result["diff"]["review_chunks"], 1)

    def test_large_hunk_is_split_under_budget_and_keeps_heavy_route(self):
        changed_lines = [f"+    value_{index} = {index}  # changed\n" for index in range(500)]
        diff_text = (
            "diff --git a/sample.py b/sample.py\n"
            "index 0000000..1111111 100644\n"
            "--- a/sample.py\n+++ b/sample.py\n"
            f"@@ -1,0 +1,{len(changed_lines)} @@\n"
            + "".join(changed_lines)
        )
        services = self._services(diff_text, estimate_tokens(diff_text))
        calls = []
        services.delegate = lambda payload: calls.append(payload) or {
            "success": True, "text": "SUMMARY: No actionable findings in this segment.", "model": "7b"
        }

        result = LocalAIServices.review_diff(services, {"root": "."})

        self.assertTrue(result["success"])
        segment_calls = [call for call in calls if call["context"].startswith("diff --git")]
        self.assertGreater(len(segment_calls), 1)
        self.assertTrue(
            all(
                estimate_tokens(call["context"]) <= result["diff"]["review_chunk_token_budget"]
                for call in segment_calls
            )
        )
        self.assertTrue(all(call["complexity"] == "heavy" for call in calls))
        self.assertTrue(all(call["max_tokens"] <= 700 for call in segment_calls))
        self.assertTrue(result["review_synthesis"]["enabled"])
        self.assertFalse(result["review_synthesis"]["degraded"])
        self.assertEqual(result["diff"]["review_chunks"], len(segment_calls))
        self.assertLessEqual(
            result["diff"]["largest_review_chunk_tokens"],
            result["diff"]["review_chunk_token_budget"],
        )
        self.assertEqual(
            [line for call in segment_calls for line in call["context"].splitlines()
             if line.startswith("+") and not line.startswith("+++")],
            [line.rstrip("\r\n") for line in changed_lines],
        )

    def test_file_and_hunk_boundaries_are_preserved(self):
        one_file = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-a\n+b\n"
        two_file = "diff --git a/b.py b/b.py\n--- a/b.py\n+++ b/b.py\n@@ -2 +2 @@\n-c\n+d\n"
        chunks = _split_review_diff(one_file + two_file, max_tokens=256)

        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0], one_file + two_file)

    def test_many_small_files_are_packed_by_tokens_not_file_count(self):
        diff_text = "".join(
            f"diff --git a/file_{i}.py b/file_{i}.py\n--- a/file_{i}.py\n+++ b/file_{i}.py\n"
            f"@@ -1 +1 @@\n-value = {i}\n+value = {i + 1}\n"
            for i in range(30)
        )
        services = self._services(
            diff_text, estimate_tokens(diff_text), changed_files=[f"file_{i}.py" for i in range(30)]
        )
        services.config["model_execution"]["smart"].update(
            {"context_tokens": 16384, "large_context_tokens": 16384, "max_context_tokens": 16384}
        )
        services.config["token_saving"]["max_local_input_tokens"] = 56000
        services.model_policy = ModelExecutionPolicy(services.config)
        calls = []
        services.delegate = lambda payload: calls.append(payload) or {
            "success": True, "text": "SUMMARY: No findings.", "model": "3b"
        }

        result = LocalAIServices.review_diff(services, {"root": "."})

        self.assertTrue(result["success"])
        segment_calls = [call for call in calls if call["context"].startswith("diff --git")]
        self.assertEqual(len(segment_calls), 1)
        self.assertEqual(result["diff"]["review_chunks"], 1)
        self.assertEqual(result["diff"]["review_model"], "qwen2.5-coder:7b-instruct-q5_K_M")
        self.assertGreater(result["diff"]["review_chunk_token_budget"], 2400)
        self.assertLessEqual(
            result["diff"]["review_chunk_token_budget"],
            result["diff"]["effective_prompt_budget_tokens"] * 0.5,
        )

    def test_consensus_reviews_each_large_diff_segment(self):
        changed_lines = [f"+    value_{index} = {index}\n" for index in range(500)]
        diff_text = (
            "diff --git a/sample.py b/sample.py\n--- a/sample.py\n+++ b/sample.py\n"
            f"@@ -1,0 +1,{len(changed_lines)} @@\n"
            + "".join(changed_lines)
        )
        services = self._services(diff_text, estimate_tokens(diff_text))
        calls = []

        def fake_delegate(payload):
            calls.append(payload)
            return {
                "success": True,
                "text": f"SUMMARY: {payload['task_type']} checked; no actionable defect.",
                "model": "7b" if payload["task_type"] == "review" else "reasoning-7b",
            }

        services.delegate = fake_delegate
        result = LocalAIServices.review_diff(
            services, {"root": ".", "consensus": True}
        )

        chunk_count = result["diff"]["review_chunks"]
        self.assertGreater(chunk_count, 1)
        primary_segments = [
            call for call in calls
            if call["task_type"] == "review" and call["context"].startswith("diff --git")
        ]
        counter_segments = [
            call for call in calls
            if call["task_type"] == "reasoning" and call["context"].startswith("diff --git")
        ]
        self.assertEqual(len(primary_segments), chunk_count)
        self.assertEqual(len(counter_segments), chunk_count)
        self.assertEqual(len(calls), chunk_count * 2 + 2)
        self.assertEqual(result["consensus"]["enabled"], True)
        self.assertEqual(result["consensus"]["secondary_model"], "reasoning-7b")
        self.assertTrue(result["consensus"]["synthesis"]["enabled"])

    def test_unsplittable_large_line_is_rejected_instead_of_exceeding_budget(self):
        diff_text = (
            "diff --git a/minified.js b/minified.js\n--- a/minified.js\n+++ b/minified.js\n"
            "@@ -1 +1 @@\n-" + "a" * 9000 + "\n+" + "b" * 9000 + "\n"
        )
        services = self._services(diff_text, estimate_tokens(diff_text))
        services.delegate = MagicMock(return_value={"success": True, "text": "Should not run."})

        result = LocalAIServices.review_diff(services, {"root": "."})

        self.assertFalse(result["success"])
        self.assertIn("cannot be split safely", result["error"])
        self.assertIs(result.get("retryable"), False)
        self.assertIs(result.get("terminal"), True)
        services.delegate.assert_not_called()

    def test_async_review_segment_limit_is_terminal_known_failure(self):
        sections = []
        for index in range(9):
            sections.append(
                f"diff --git a/file_{index}.py b/file_{index}.py\n"
                f"--- a/file_{index}.py\n+++ b/file_{index}.py\n"
                "@@ -1 +1 @@\n-" + "oldword " * 300 + "\n+" + "newword " * 300 + "\n"
            )
        diff_text = "".join(sections)
        services = self._services(diff_text, estimate_tokens(diff_text), changed_files=[f"file_{i}.py" for i in range(9)])
        services.config["token_saving"]["max_local_input_tokens"] = 2048
        services.config["review"] = {"max_async_chunks": 8}
        services.delegate = MagicMock(return_value={"success": True, "text": "Should not run."})

        result = LocalAIServices.review_diff(services, {"root": ".", "_async_job": True})

        self.assertFalse(result["success"])
        self.assertGreater(result["review_chunks"], 8)
        self.assertIs(result.get("retryable"), False)
        self.assertIs(result.get("terminal"), True)
        services.delegate.assert_not_called()

    def test_async_review_allows_bounded_large_diff(self):
        files = []
        for file_index in range(25):
            lines = "".join(f"+value_{line_index} = {line_index}\n" for line_index in range(160))
            files.append(
                f"diff --git a/file_{file_index}.py b/file_{file_index}.py\n"
                f"--- a/file_{file_index}.py\n+++ b/file_{file_index}.py\n"
                f"@@ -1,0 +1,160 @@\n{lines}"
            )
        diff_text = "".join(files)
        services = self._services(diff_text, estimate_tokens(diff_text), changed_files=[f"file_{i}.py" for i in range(25)])
        services.config["review"] = {"max_async_chunks": 32}
        calls = []
        services.delegate = lambda payload: calls.append(payload) or {
            "success": True, "text": "SUMMARY: No actionable findings.", "model": "7b"
        }

        result = LocalAIServices.review_diff(services, {"root": ".", "_async_job": True, "priority": 1})

        assert result["success"] is True
        assert result["diff"]["review_chunks"] > 8
        assert all(call["priority"] == 1 for call in calls)

    def test_review_text_error_tolerance(self):
        # Valid forms including markdown headers, bold, bullets, code fences, openers
        self.assertIsNone(_review_text_error("SUMMARY: No findings."))
        self.assertIsNone(_review_text_error("**SUMMARY:** Clean diff."))
        self.assertIsNone(_review_text_error("**SUMMARY**: Approved."))
        self.assertIsNone(_review_text_error("## SUMMARY:\nAll good."))
        self.assertIsNone(_review_text_error("### Summary: Minor bug."))
        self.assertIsNone(_review_text_error("# SUMMARY\nLGTM."))
        self.assertIsNone(_review_text_error("- **SUMMARY:** Approved."))
        self.assertIsNone(_review_text_error("```markdown\nSUMMARY: Clean diff.\n```"))
        self.assertIsNone(_review_text_error("Here is the review:\n\nSUMMARY: No defects."))
        self.assertIsNone(_review_text_error("SUMMARY: None."))
        self.assertIsNone(_review_text_error("1. SUMMARY:\n   - No actionable defect was identified in the changed hunk."))
        self.assertIsNone(_review_text_error("1. **SUMMARY:** No defect found."))
        self.assertIsNone(_review_text_error("1) SUMMARY: Clean code."))
        self.assertIsNone(_review_text_error("## 1. SUMMARY: No defect found."))

        # Invalid forms
        self.assertEqual(_review_text_error(""), "Model returned empty review output.")
        self.assertEqual(_review_text_error(None), "Model returned empty review output.")
        self.assertIn("incomplete or malformed", _review_text_error("SUMMARY:"))
        self.assertIn("did not start with the required SUMMARY", _review_text_error("Random text without summary."))


if __name__ == "__main__":
    unittest.main()


def test_pending_review_text_is_not_a_completed_result():
    fixture = ReviewDiffChunkingTests()
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
    for flag in ("in_progress", "outcome_unknown", "cleanup_unconfirmed", "partial", "preempted"):
        services = fixture._services(diff, estimate_tokens(diff))
        calls = []
        services.delegate = lambda payload: calls.append(payload) or {
            "success": True, flag: True, "text": "SUMMARY: No findings.", "output_truncated": True,
        }
        result = LocalAIServices.review_diff(services, {"root": "."})
        assert result["success"] is False
        assert result[flag] is True
        assert len(calls) == 1


def test_pending_synthesis_preserves_raw_findings():
    raw = [{"text": "SUMMARY: First."}, {"text": "SUMMARY: Second."}]
    text, meta = _merge_review_segment_results(
        raw, label="Review", task_type="review", chunked=True, synthesis_context_budget=4096,
        synthesis_task="Merge", max_output_tokens=100, complexity="fast",
        delegate=lambda _: {"success": True, "in_progress": True, "text": "SUMMARY: Premature."},
    )
    assert meta["degraded"] is True
    assert "First." in text and "Second." in text and "Premature." not in text


def test_truncated_review_with_valid_header_is_not_complete():
    fixture = ReviewDiffChunkingTests()
    diff = "diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new\n"
    services = fixture._services(diff, estimate_tokens(diff))
    services.delegate = lambda _: {
        "success": True, "stop_reason": "length", "text": "SUMMARY: No findings.",
    }
    result = LocalAIServices.review_diff(services, {"root": "."})
    assert result["success"] is False


def _typed_review_segment(*findings, **status):
    return {"success": True, "text": json.dumps({"verdict": "fail" if findings else "pass",
                                                 "findings": list(findings)}), **status}


def _merge_typed_fixture(segments, delegate, max_tokens=1024, synthesis_budget=4096):
    return _merge_review_segment_results(
        segments, label="Review segment", task_type="review", chunked=True,
        synthesis_context_budget=synthesis_budget, synthesis_task="Merge",
        max_output_tokens=max_tokens, complexity="fast", delegate=delegate,
    )


def test_typed_review_union_preserves_exact_distinct_findings_without_synthesis():
    first = {"title": "Incorrect value", "body": "The new value changes expected behavior.",
             "citation": {"path": "a.py", "line": 1, "quote": "value = 0"}}
    # Reordering JSON object keys does not make an identical finding distinct.
    duplicate = {"citation": dict(reversed(list(first["citation"].items()))),
                 "body": first["body"], "title": first["title"]}
    distinct = {**first, "body": "The new zero also changes the reported count."}
    calls = []
    text, meta = _merge_typed_fixture(
        [_typed_review_segment(first, duplicate), _typed_review_segment(),
         _typed_review_segment(distinct, first)],
        lambda payload: calls.append(payload) or _typed_review_segment(),
        synthesis_budget=0,
    )
    assert json.loads(text) == {"verdict": "fail", "findings": [first, distinct]}
    assert meta == {"enabled": True, "degraded": False, "method": "deterministic_exact_findings"}
    assert calls == []


def test_typed_review_union_all_pass_and_unfit_findings_preserve_raw():
    calls = []
    delegate = lambda payload: calls.append(payload) or _typed_review_segment()
    text, meta = _merge_typed_fixture([_typed_review_segment(), _typed_review_segment()], delegate)
    assert json.loads(text) == {"verdict": "pass", "findings": []}
    assert meta["method"] == "deterministic_exact_findings"
    findings = [{"title": f"Finding {i}", "body": "The new count changes expected behavior.",
                 "citation": {"path": "a.py", "line": i + 1, "quote": f"value = {i}"}}
                for i in range(33)]
    for segments, max_tokens in (
        ([_typed_review_segment(*findings[:32]), _typed_review_segment(findings[-1])], 1800),
        ([_typed_review_segment(findings[0]), _typed_review_segment(findings[1])], 10),
    ):
        text, meta = _merge_typed_fixture(segments, delegate, max_tokens=max_tokens)
        assert meta["degraded"] is True
        assert all(segment["text"] in text for segment in segments)
        assert "Review segment 2/2" in text
    assert calls == []


def test_typed_review_union_does_not_merge_incomplete_or_schema_invalid_segments():
    calls = []
    delegate = lambda payload: calls.append(payload) or _typed_review_segment()
    finding = {"title": "Incorrect value", "body": "The new count changes expected behavior.",
               "citation": {"path": "a.py", "line": 1, "quote": "value = 0"}}
    valid = _typed_review_segment(finding)
    for invalid in (
        _typed_review_segment(partial=True), _typed_review_segment(stop_reason="length"),
        _typed_review_segment(outcome_unknown=True), _typed_review_segment(success=False),
        {"text": '{"verdict":"pass","findings":[]}'},
        {"success": True, "text": '{"verdict":"pass","findings":[],"extra":true}'},
        {"success": True, "text": '{"verdict":"fail","findings":[]}'},
    ):
        text, meta = _merge_typed_fixture([valid, invalid], delegate)
        assert meta["degraded"] is True
        assert valid["text"] in text and invalid["text"] in text
    assert calls == []


def test_chunked_review_diff_cannot_synthesize_away_an_exact_cited_finding():
    changed_lines = [f"+    value_{index} = {index}\n" for index in range(500)]
    diff_text = (
        "diff --git a/sample.py b/sample.py\n--- a/sample.py\n+++ b/sample.py\n"
        f"@@ -0,0 +1,{len(changed_lines)} @@\n" + "".join(changed_lines)
    )
    fixture = ReviewDiffChunkingTests()
    services = fixture._services(diff_text, estimate_tokens(diff_text))
    finding = {"title": "Incorrect initial value", "body": "The initial value changes expected behavior.",
               "citation": {"path": "sample.py", "line": 1, "quote": "    value_0 = 0"}}
    calls = []

    def delegate(payload):
        calls.append(payload)
        if payload.get("operation") == "review_diff" and "+    value_0 = 0\n" in payload["context"]:
            return _typed_review_segment(finding)
        return _typed_review_segment()

    services.delegate = delegate
    result = LocalAIServices.review_diff(services, {"root": "."})
    assert result["success"] is True
    assert result["diff"]["review_chunks"] > 1
    assert len(calls) == result["diff"]["review_chunks"]
    assert json.loads(result["text"]) == {"verdict": "fail", "findings": [finding]}
    assert result["review_synthesis"]["method"] == "deterministic_exact_findings"
    assert result["review_consistency"]["usable"] is True
    assert result["review_consistency"]["semantic_truth_verified"] is False
    assert result["advisory_only"] is True
