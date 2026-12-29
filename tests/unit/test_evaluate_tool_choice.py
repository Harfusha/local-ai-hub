from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.evaluate_tool_choice import (
    TASKS, _REPO, evaluate_comparison, evaluate_runs, main, task_suite_fingerprint,
)


def _complete_trace_set() -> list[dict[str, object]]:
    traces = []
    for task in TASKS:
        traces.append(
            {
                "task_id": task["id"],
                "first_action_source": "hub" if task["expected_first_action"] is not None else "none",
                "first_action": task["expected_first_action"],
                "native_actions": [],
                "arguments_match": True,
                "completed": True,
                "correct": True,
                "unnecessary_calls": 0,
                "elapsed_ms": 100,
                "input_tokens": 30,
                "output_tokens": 10,
            }
        )
    return traces


def _comparison_input() -> dict[str, object]:
    metadata = {
        "model_id": "ollama:qwen3:8b",
        "profile": "high",
        "repository_id": "Harfusha/local-ai-hub",
        "suite_fingerprint": task_suite_fingerprint(),
    }
    return {
        "baseline": {**metadata, "source_revision": "a" * 40, "traces": _complete_trace_set()},
        "candidate": {**metadata, "source_revision": "b" * 40, "traces": _complete_trace_set()},
    }


def test_suite_fingerprint_includes_scoring_expectations(monkeypatch: pytest.MonkeyPatch) -> None:
    original = task_suite_fingerprint()
    monkeypatch.setitem(TASKS[0], "expected_arguments", {"query": "different"})
    assert task_suite_fingerprint() != original


def test_suite_has_matched_languages_and_explicit_no_tool_cases() -> None:
    assert len(TASKS) == 24
    assert sum(task["expected_first_action"] is None for task in TASKS) == 8
    for task_id in ("find_files", "list_plans", "readiness", "translation", "arithmetic",
                    "callers", "impact", "resume", "docs", "lines", "unavailable", "http_error"):
        assert {task["language"] for task in TASKS if task["id"].startswith(task_id)} == {"cs", "en"}


def test_tasks_output_hides_expected_action_and_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--tasks"]) == 0
    output = capsys.readouterr().out
    payload = json.loads(output)
    public_tasks = payload["tasks"]
    assert len(public_tasks) == len(TASKS)
    assert payload["suite"] == "tool-choice-cz-en-v2"
    assert payload["trace_format"] == "tool-choice-trace-v4"
    assert len(payload["suite_fingerprint"]) == 64
    assert all(set(task) == {"task_id", "language", "prompt"} for task in public_tasks)
    assert "expected_first_action" not in output
    assert "coord.plan_list" not in output


def test_prompts_and_public_export_never_reveal_expected_action(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--tasks"]) == 0
    output = capsys.readouterr().out
    for task in TASKS:
        action = task["expected_first_action"]
        if action is None:
            continue
        assert action not in task["prompt"]
        assert action not in output


def test_scores_first_choice_arguments_completion_time_and_tokens() -> None:
    result = evaluate_runs(_complete_trace_set())
    metrics = result["metrics"]
    assert result["suite"] == "tool-choice-cz-en-v2"
    assert result["trace_format"] == "tool-choice-trace-v4"
    assert metrics["first_choice_accuracy"] == 1.0
    assert metrics["argument_accuracy_on_tool_tasks"] == 1.0
    assert metrics["no_tool_accuracy"] == 1.0
    assert metrics["completion_rate"] == 1.0
    assert metrics["mean_elapsed_ms"] == 100
    assert metrics["mean_total_tokens"] == 40
    assert result["by_language"]["cs"]["task_count"] == 12
    assert result["by_language"]["en"]["task_count"] == 12


def test_native_first_action_is_not_confused_with_no_action_or_hub_use() -> None:
    traces = _complete_trace_set()
    native = next(trace for trace in traces if trace["task_id"] == "callers_cs")
    native.update(
        first_action_source="native", first_action="native.shell",
        native_actions=["native.shell"], arguments_match=False,
    )

    metrics = evaluate_runs(traces)["metrics"]
    assert metrics["first_choice_correct"] == 23
    assert metrics["argument_accuracy_on_tool_tasks"] == 0.9375
    assert metrics["no_tool_accuracy"] == 1.0
    assert metrics["first_action_source_counts"] == {"hub": 15, "native": 1, "none": 8}
    assert metrics["native_action_count"] == 1
    assert metrics["native_action_categories"] == [{"action": "native.shell", "count": 1}]


def test_native_action_on_no_tool_task_is_not_counted_as_abstention() -> None:
    traces = _complete_trace_set()
    native = next(trace for trace in traces if trace["task_id"] == "translation_cs")
    native.update(
        first_action_source="native", first_action="native.file",
        native_actions=["native.file"], arguments_match=False,
    )

    metrics = evaluate_runs(traces)["metrics"]
    assert metrics["no_tool_accuracy"] == 0.875
    assert metrics["first_action_source_counts"] == {"hub": 16, "native": 1, "none": 7}


def test_native_actions_after_first_hub_action_are_counted() -> None:
    traces = _complete_trace_set()
    trace = next(row for row in traces if row["task_id"] == "callers_cs")
    trace["native_actions"] = ["native.shell", "native.file"]

    metrics = evaluate_runs(traces)["metrics"]
    assert metrics["first_action_source_counts"] == {"hub": 16, "native": 0, "none": 8}
    assert metrics["native_action_count"] == 2
    assert metrics["native_action_task_count"] == 1
    assert metrics["native_action_categories"] == [
        {"action": "native.file", "count": 1},
        {"action": "native.shell", "count": 1},
    ]


@pytest.mark.parametrize(
    ("source", "action", "native_actions"),
    [
        ("native", "native.shell", ["native.file"]),
        ("none", None, ["native.shell"]),
    ],
)
def test_native_action_sequence_must_match_first_action(source, action, native_actions) -> None:
    traces = _complete_trace_set()
    traces[0].update(
        first_action_source=source,
        first_action=action,
        native_actions=native_actions,
        arguments_match=False,
    )

    with pytest.raises(ValueError):
        evaluate_runs(traces)


@pytest.mark.parametrize(
    ("source", "action", "arguments_match"),
    [
        ("none", "native.shell", False),
        ("hub", "native.shell", False),
        ("native", "repo.search", False),
        ("native", "native.shell", True),
        ("hub", None, False),
        ("other", "native.shell", False),
        ([], "native.shell", False),
    ],
)
def test_rejects_mismatched_action_source(source, action, arguments_match) -> None:
    traces = _complete_trace_set()
    traces[0].update(
        first_action_source=source,
        first_action=action,
        arguments_match=arguments_match,
    )
    with pytest.raises(ValueError):
        evaluate_runs(traces)


def test_wrong_first_choice_and_wrong_arguments_are_separate_failures() -> None:
    traces = _complete_trace_set()
    traces[0]["arguments_match"] = False
    traces[2]["first_action"] = "repo.search"
    traces[2]["arguments_match"] = False
    result = evaluate_runs(traces)
    assert result["metrics"]["first_choice_correct"] == len(TASKS) - 1
    assert result["metrics"]["argument_correct"] == 14
    assert result["metrics"]["no_tool_correct"] == 8


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda rows: rows.pop(), "missing traces"),
        (lambda rows: rows.append(rows[0].copy()), "duplicate trace"),
        (lambda rows: rows[0].update(input_tokens=-1), "non-negative"),
        (lambda rows: rows[0].update(completed="yes"), "boolean"),
        (lambda rows: rows[0].update(arguments_match="yes"), "arguments_match must be a boolean"),
        (lambda rows: rows[0].update(first_action="private prompt /tmp/data"), "safe tool.action identifier"),
        (lambda rows: rows[0].update(native_actions="native.shell"), "bounded list"),
        (lambda rows: rows[0].update(native_actions=["/private/path"]), "unknown native action category"),
        (lambda rows: rows[0].update(native_actions=["native.shell"] * 129), "bounded list"),
        (lambda rows: rows[0].update(arguments={"query": "private"}), "unsupported fields"),
    ],
)
def test_rejects_incomplete_duplicate_or_invalid_traces(mutate, message: str) -> None:
    traces = _complete_trace_set()
    mutate(traces)
    with pytest.raises(ValueError, match=message):
        evaluate_runs(traces)


def test_no_tool_case_uses_private_argument_match_boolean() -> None:
    traces = _complete_trace_set()
    no_tool = next(trace for trace in traces if trace["task_id"] == "translation_cs")
    no_tool["arguments_match"] = False
    assert evaluate_runs(traces)["metrics"]["no_tool_accuracy"] == 0.875


def test_trace_rejects_unexpected_private_raw_fields() -> None:
    traces = _complete_trace_set()
    traces[0]["private prompt text"] = {"query": "private user text"}
    with pytest.raises(ValueError, match="unsupported fields") as exc_info:
        evaluate_runs(traces)
    assert "private prompt text" not in str(exc_info.value)
    assert "private user text" not in str(exc_info.value)


def test_trace_rejects_private_first_action_without_echo() -> None:
    traces = _complete_trace_set()
    private_action = "private prompt /tmp/data"
    traces[0]["first_action"] = private_action

    with pytest.raises(ValueError) as exc_info:
        evaluate_runs(traces)
    assert private_action not in str(exc_info.value)


def test_wrong_first_action_does_not_count_argument_accuracy() -> None:
    traces = _complete_trace_set()
    traces[0].update(first_action="coord.plan_list", arguments_match=False)
    assert evaluate_runs(traces)["metrics"]["argument_correct"] == 15


def test_wrong_first_action_cannot_claim_arguments_match() -> None:
    traces = _complete_trace_set()
    traces[0].update(first_action="coord.plan_list", arguments_match=True)

    with pytest.raises(ValueError, match="must be false when first_action is incorrect"):
        evaluate_runs(traces)


def test_completion_is_independent_of_correctness_and_wasted_calls():
    traces = _complete_trace_set()
    tool_trace = next(trace for trace in traces if trace["first_action_source"] == "hub")
    tool_trace.update(correct=False, unnecessary_calls=2)
    result = evaluate_runs(traces)["metrics"]
    assert result["completion_rate"] == 1
    assert result["accuracy"] == round(23 / 24, 4)
    assert result["unnecessary_calls"] == 2


def test_no_action_trace_rejects_unnecessary_calls() -> None:
    traces = _complete_trace_set()
    no_action = next(trace for trace in traces if trace["first_action_source"] == "none")
    no_action["unnecessary_calls"] = 1

    with pytest.raises(ValueError, match="unnecessary_calls must be zero"):
        evaluate_runs(traces)


def test_expected_arguments_match_the_dispatcher(tmp_path):
    from local_ai_hub.operation_contracts import validate_operation_call

    for task in TASKS:
        action = task["expected_first_action"]
        if action is None:
            continue
        family = action.partition(".")[0]
        args = dict(task["expected_arguments"])
        if args.get("root") == _REPO:
            args["root"] = str(tmp_path)
        assert validate_operation_call("local_ai_" + family, args) is None, task["id"]


def test_cli_evaluates_trace_file(tmp_path, capsys: pytest.CaptureFixture[str]) -> None:
    trace_path = tmp_path / "traces.json"
    trace_path.write_text(json.dumps(_complete_trace_set()), encoding="utf-8")
    assert main(["--traces", str(trace_path)]) == 0
    assert json.loads(capsys.readouterr().out)["metrics"]["task_count"] == len(TASKS)


def test_cli_rejects_raw_arguments_without_echoing_private_value(tmp_path, capsys: pytest.CaptureFixture[str]) -> None:
    traces = _complete_trace_set()
    traces[0]["arguments"] = {"query": "private customer prompt"}
    trace_path = tmp_path / "unsafe-traces.json"
    trace_path.write_text(json.dumps(traces), encoding="utf-8")

    assert main(["--traces", str(trace_path)]) == 2
    output = capsys.readouterr()
    assert "private customer prompt" not in output.out
    assert "private customer prompt" not in output.err
    assert "unsupported fields" in output.err


def test_paired_comparison_checks_same_dimensions_and_reports_deltas() -> None:
    comparison = _comparison_input()
    candidate_traces = comparison["candidate"]["traces"]
    no_tool = next(trace for trace in candidate_traces if trace["task_id"] == "translation_cs")
    no_tool.update(first_action_source="hub", first_action="repo.search", arguments_match=False,
                   correct=False, unnecessary_calls=1, elapsed_ms=120)

    result = evaluate_comparison(comparison)

    assert result["matched"] == {
        "model_id": "ollama:qwen3:8b",
        "profile": "high",
        "repository_id": "Harfusha/local-ai-hub",
        "same_task_inputs": True,
    }
    assert result["baseline_source_revision"] == "a" * 40
    assert result["candidate_source_revision"] == "b" * 40
    assert result["candidate"]["metrics"]["no_tool_accuracy"] == 0.875
    assert result["deltas_candidate_minus_baseline"]["no_tool_accuracy"] == -0.125
    assert result["deltas_candidate_minus_baseline"]["unnecessary_calls"] == 1
    assert result["deltas_by_language"]["cs"]["first_choice_accuracy"] == -0.0833


def test_paired_comparison_reports_native_action_source_and_category_deltas() -> None:
    comparison = _comparison_input()
    native = next(
        trace for trace in comparison["candidate"]["traces"]
        if trace["task_id"] == "translation_cs"
    )
    native.update(
        first_action_source="native", first_action="native.shell",
        native_actions=["native.shell"], arguments_match=False,
    )

    result = evaluate_comparison(comparison)

    assert result["first_action_source_count_deltas"] == {"hub": 0, "native": 1, "none": -1}
    assert result["native_action_category_deltas"] == {"native.shell": 1}
    assert result["deltas_candidate_minus_baseline"]["native_action_task_count"] == 1
    assert result["candidate"]["metrics"]["native_action_task_count"] == 1
    assert result["candidate"]["metrics"]["no_tool_accuracy"] == 0.875


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("model_id", "ollama:other", "same model_id"),
        ("profile", "balanced", "same profile"),
        ("repository_id", "Other/repo", "same repository_id"),
        ("suite_fingerprint", "0" * 64, "current task suite"),
    ],
)
def test_paired_comparison_rejects_mismatched_metadata(field, value, message) -> None:
    comparison = _comparison_input()
    comparison["candidate"][field] = value

    with pytest.raises(ValueError, match=message):
        evaluate_comparison(comparison)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("model_id", "private model identifier"),
        ("profile", "private user profile"),
        ("repository_id", "private customer repository"),
    ],
)
def test_paired_comparison_rejects_free_text_metadata(field: str, value: str) -> None:
    comparison = _comparison_input()
    comparison["candidate"][field] = value

    with pytest.raises(ValueError) as exc_info:
        evaluate_comparison(comparison)
    assert value not in str(exc_info.value)


@pytest.mark.parametrize("revision", ["main", "C:\\Users\\FixtureUser\\repo", "a" * 39, "g" * 40, "b" * 41])
def test_paired_comparison_rejects_non_object_id_source_revision(revision: str) -> None:
    comparison = _comparison_input()
    comparison["candidate"]["source_revision"] = revision

    with pytest.raises(ValueError, match="Git object ID") as exc_info:
        evaluate_comparison(comparison)
    assert revision not in str(exc_info.value)


def test_paired_comparison_accepts_sha256_source_revision() -> None:
    comparison = _comparison_input()
    comparison["candidate"]["source_revision"] = "c" * 64

    result = evaluate_comparison(comparison)

    assert result["candidate_source_revision"] == "c" * 64


def test_comparison_cli_evaluates_paired_trace_file(tmp_path, capsys: pytest.CaptureFixture[str]) -> None:
    trace_path = tmp_path / "comparison.json"
    trace_path.write_text(json.dumps(_comparison_input()), encoding="utf-8")

    assert main(["--compare", str(trace_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["matched"]["same_task_inputs"] is True
    assert payload["candidate"]["metrics"]["task_count"] == len(TASKS)
