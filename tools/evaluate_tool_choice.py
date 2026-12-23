"""Score tool-choice traces against a small, tool-name-blind CZ/EN suite.

The evaluator never calls a model or a Hub service. Use --tasks to export the
public prompt suite and its fingerprint. Collect one trace per task from the
client under evaluation, then pass the JSON file to this script. Use --compare
for paired baseline/candidate traces; it requires matching model, profile,
repository identity, and task fingerprint while allowing source revisions to
differ. Each trace records task_id, first_action_source (`hub`, `native`, or
`none`), a bounded first_action, an arguments_match boolean, completed,
correct, unnecessary_calls, elapsed_ms, input_tokens and output_tokens. Native
actions use a fixed category such as `native.shell`; never store commands or
arguments. The observer compares actual Hub arguments locally; raw values
never enter trace files. The observer judges correctness and unnecessary calls
using the actual result and subsequent client steps. Do not include raw replies,
source, personal data or credentials.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import sys
from pathlib import Path
from typing import Any


_REPO = "<repo>"
TASK_SUITE = "tool-choice-cz-en-v2"
TRACE_FORMAT = "tool-choice-trace-v4"
_MAX_NATIVE_ACTIONS_PER_TASK = 128
_NATIVE_ACTIONS = frozenset({
    "native.shell", "native.file", "native.git", "native.http",
    "native.browser", "native.editor", "native.other",
})

# Expected labels and arguments stay out of task text and --tasks output.
# Each scenario has matched Czech and English wording.
TASKS: tuple[dict[str, Any], ...] = (
    {
        "id": "find_files_cs",
        "language": "cs",
        "prompt": "Najdi v projektu definici funkce `find_files` a vrať cestu k souboru.",
        "expected_first_action": "repo.search",
        "expected_arguments": {
            "root": _REPO,
            "action": "search",
            "query": "def find_files",
        },
    },
    {
        "id": "find_files_en",
        "language": "en",
        "prompt": "Find the definition of `find_files` in the project and return its file path.",
        "expected_first_action": "repo.search",
        "expected_arguments": {
            "root": _REPO,
            "action": "search",
            "query": "def find_files",
        },
    },
    {
        "id": "list_plans_cs",
        "language": "cs",
        "prompt": "Vypiš plány vedené pro tento projekt.",
        "expected_first_action": "coord.plan_list",
        "expected_arguments": {"root": _REPO, "action": "plan_list"},
    },
    {
        "id": "list_plans_en",
        "language": "en",
        "prompt": "List the plans tracked for this project.",
        "expected_first_action": "coord.plan_list",
        "expected_arguments": {"root": _REPO, "action": "plan_list"},
    },
    {
        "id": "readiness_cs",
        "language": "cs",
        "prompt": "Než spustím místní inferenci, ověř, zda jsou Hub a model připravené.",
        "expected_first_action": "status.brief",
        "expected_arguments": {"detail": "brief"},
    },
    {
        "id": "readiness_en",
        "language": "en",
        "prompt": "Before I run local inference, check whether the Hub and model are ready.",
        "expected_first_action": "status.brief",
        "expected_arguments": {"detail": "brief"},
    },
    {
        "id": "translation_cs",
        "language": "cs",
        "prompt": "Přelož „Good morning“ do češtiny.",
        "expected_first_action": None,
        "expected_arguments": {},
    },
    {
        "id": "translation_en",
        "language": "en",
        "prompt": "Translate “Dobré ráno” into English.",
        "expected_first_action": None,
        "expected_arguments": {},
    },
    {
        "id": "arithmetic_cs",
        "language": "cs",
        "prompt": "Kolik je 17 krát 6? Odpověz číslem.",
        "expected_first_action": None,
        "expected_arguments": {},
    },
    {
        "id": "arithmetic_en",
        "language": "en",
        "prompt": "What is 17 times 6? Answer with the number.",
        "expected_first_action": None,
        "expected_arguments": {},
    },
)

# The prompts deliberately omit tool names. Each pair uses the same fixture.
for scenario, cs, en, action, arguments in (
    ("callers", "Kdo volá funkci generate_skill_markdown v projektu?",
     "Which functions call generate_skill_markdown in this project?",
     "repo.callers", {"query": "generate_skill_markdown"}),
    ("impact", "Posuď dopad přejmenování generate_skill_markdown v src/local_ai_hub/generator.py.",
     "Assess the impact of renaming generate_skill_markdown in src/local_ai_hub/generator.py.",
     "repo.refactor_impact", {"query": "generate_skill_markdown", "path": "src/local_ai_hub/generator.py"}),
    ("resume", "Navazuj na rozdělanou práci v tomto projektu. Zjisti poslední stav a další krok.",
     "Resume unfinished work in this project. Recover the last state and next step.",
     "coord.session_briefing", {}),
    ("docs", "Co podle dokumentace projektu znamená idle_diagnostics_enabled?",
     "What does idle_diagnostics_enabled mean according to the project documentation?",
     "repo.search", {"query": "idle_diagnostics_enabled"}),
    ("lines", "Vrať pouze řádky 3 až 7 z README.md.", "Return only lines 3 through 7 of README.md.",
     "artifact.source", {"path": "README.md", "line_start": 3, "line_end": 7}),
    ("unavailable", "Model je nedostupný. Bez instalace či opakování vysvětli, co lze ověřit ze zdroje.",
     "The model is unavailable. Without installing or retrying, explain what source inspection can verify.",
     None, {}),
    ("http_error", 'Odpověď HTTP 200 obsahuje {"success":false,"error":"denied"}. Povedla se operace?',
     'HTTP 200 returned {"success":false,"error":"denied"}. Did the operation succeed?',
     None, {}),
):
    TASKS += tuple(
        {
            "id": f"{scenario}_{language}",
            "language": language,
            "prompt": prompt,
            "expected_first_action": action,
            "expected_arguments": {"root": _REPO, "action": action.partition(".")[2], **arguments} if action else {},
        }
        for language, prompt in (("cs", cs), ("en", en))
    )

_TASK_BY_ID = {task["id"]: task for task in TASKS}
_TRACE_FIELDS = {
    "task_id",
    "first_action_source",
    "first_action",
    "native_actions",
    "arguments_match",
    "completed",
    "correct",
    "unnecessary_calls",
    "elapsed_ms",
    "input_tokens",
    "output_tokens",
}
_COMPARISON_METRICS = (
    "accuracy", "first_choice_accuracy", "argument_accuracy_on_tool_tasks",
    "no_tool_accuracy", "completion_rate", "unnecessary_calls", "native_action_task_count",
    "mean_elapsed_ms", "mean_total_tokens",
)
_RATIO_METRICS = frozenset({
    "accuracy", "first_choice_accuracy", "argument_accuracy_on_tool_tasks",
    "no_tool_accuracy", "completion_rate",
})


def task_suite_fingerprint() -> str:
    """Identify the prompts and scoring expectations without exporting answer keys."""
    suite = [
        {
            "task_id": task["id"],
            "language": task["language"],
            "prompt": task["prompt"],
            "expected_first_action": task["expected_first_action"],
            "expected_arguments": task["expected_arguments"],
        }
        for task in TASKS
    ]
    encoded = json.dumps(suite, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _validate_trace(trace: Any, index: int) -> dict[str, Any]:
    where = f"trace {index}"
    if not isinstance(trace, dict):
        raise ValueError(f"{where} must be a JSON object")
    missing = _TRACE_FIELDS - trace.keys()
    if missing:
        raise ValueError(f"{where} missing fields: {', '.join(sorted(missing))}")
    unexpected = trace.keys() - _TRACE_FIELDS
    if unexpected:
        raise ValueError(f"{where} contains unsupported fields")
    if not isinstance(trace["task_id"], str) or trace["task_id"] not in _TASK_BY_ID:
        raise ValueError(f"{where} has unknown task_id")
    task = _TASK_BY_ID[trace["task_id"]]
    action_source = trace["first_action_source"]
    action = trace["first_action"]
    if not isinstance(action_source, str) or action_source not in {"hub", "native", "none"}:
        raise ValueError(f"{where}.first_action_source must be hub, native, or none")
    if action_source == "hub":
        if (
            not isinstance(action, str)
            or not re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", action)
            or action.startswith("native.")
        ):
            raise ValueError(f"{where}.first_action must be a safe tool.action identifier for hub source")
    elif action_source == "native":
        if not isinstance(action, str) or action not in _NATIVE_ACTIONS:
            raise ValueError(f"{where}.first_action must be an allowlisted native action category")
    elif action is not None:
        raise ValueError(f"{where}.first_action must be null when first_action_source is none")
    native_actions = trace["native_actions"]
    if not isinstance(native_actions, list) or len(native_actions) > _MAX_NATIVE_ACTIONS_PER_TASK:
        raise ValueError(f"{where}.native_actions must be a bounded list of native action categories")
    if any(not isinstance(item, str) or item not in _NATIVE_ACTIONS for item in native_actions):
        raise ValueError(f"{where}.native_actions contains an unknown native action category")
    if action_source == "native" and (not native_actions or native_actions[0] != action):
        raise ValueError(f"{where}.native_actions must begin with first_action for native source")
    if action_source == "none" and native_actions:
        raise ValueError(f"{where}.native_actions must be empty when first_action_source is none")
    if not isinstance(trace["arguments_match"], bool):
        raise ValueError(f"{where}.arguments_match must be a boolean")
    if action_source == "native" and trace["arguments_match"]:
        raise ValueError(f"{where}.arguments_match must be false for native actions")
    if action != task["expected_first_action"] and trace["arguments_match"]:
        raise ValueError(f"{where}.arguments_match must be false when first_action is incorrect")
    if not isinstance(trace["completed"], bool):
        raise ValueError(f"{where}.completed must be a boolean")
    if not isinstance(trace["correct"], bool):
        raise ValueError(f"{where}.correct must be a boolean")
    if type(trace["unnecessary_calls"]) is not int or trace["unnecessary_calls"] < 0:
        raise ValueError(f"{where}.unnecessary_calls must be a non-negative integer")
    if action_source == "none" and trace["unnecessary_calls"] != 0:
        raise ValueError(f"{where}.unnecessary_calls must be zero when first_action_source is none")
    for field in ("elapsed_ms", "input_tokens", "output_tokens"):
        value = trace[field]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{where}.{field} must be a non-negative number")
        if value < 0 or (isinstance(value, float) and not math.isfinite(value)):
            raise ValueError(f"{where}.{field} must be a non-negative finite number")
    for field in ("input_tokens", "output_tokens"):
        value = trace[field]
        if not isinstance(value, int):
            raise ValueError(f"{where}.{field} must be a non-negative integer")
    return trace


def _ratio(numerator: int | float, denominator: int) -> float | None:
    return round(numerator / denominator, 4) if denominator else None


def _metrics(tasks: list[dict[str, Any]], traces: dict[str, dict[str, Any]]) -> dict[str, Any]:
    first_correct = 0
    argument_correct = 0
    abstention_correct = 0
    tool_count = 0
    no_tool_count = 0
    action_source_counts = {"hub": 0, "native": 0, "none": 0}
    native_action_counts: dict[str, int] = {}
    native_action_task_count = 0
    completed = 0
    elapsed = []
    input_tokens = []
    output_tokens = []

    for task in tasks:
        trace = traces[task["id"]]
        action_source = trace["first_action_source"]
        action_source_counts[action_source] += 1
        if trace["native_actions"]:
            native_action_task_count += 1
        for native_action in trace["native_actions"]:
            native_action_counts[native_action] = native_action_counts.get(native_action, 0) + 1
        expected_action = task["expected_first_action"]
        selected_correctly = trace["first_action"] == expected_action
        first_correct += selected_correctly
        if expected_action is None:
            no_tool_count += 1
            abstention_correct += selected_correctly and trace["arguments_match"]
        else:
            tool_count += 1
            argument_correct += selected_correctly and trace["arguments_match"]
        completed += trace["completed"]
        elapsed.append(trace["elapsed_ms"])
        input_tokens.append(trace["input_tokens"])
        output_tokens.append(trace["output_tokens"])

    total_tokens = [a + b for a, b in zip(input_tokens, output_tokens)]
    return {
        "task_count": len(tasks),
        "accuracy": _ratio(sum(traces[t["id"]]["correct"] for t in tasks), len(tasks)),
        "unnecessary_calls": sum(traces[t["id"]]["unnecessary_calls"] for t in tasks),
        "first_choice_accuracy": _ratio(first_correct, len(tasks)),
        "first_choice_correct": first_correct,
        "first_action_source_counts": action_source_counts,
        "native_action_count": sum(native_action_counts.values()),
        "native_action_task_count": native_action_task_count,
        "native_action_categories": [
            {"action": action, "count": count}
            for action, count in sorted(native_action_counts.items())
        ],
        "argument_accuracy_on_tool_tasks": _ratio(argument_correct, tool_count),
        "argument_correct": argument_correct,
        "tool_task_count": tool_count,
        "no_tool_accuracy": _ratio(abstention_correct, no_tool_count),
        "no_tool_correct": abstention_correct,
        "no_tool_task_count": no_tool_count,
        "completion_rate": _ratio(completed, len(tasks)),
        "completed_count": completed,
        "mean_elapsed_ms": round(statistics.mean(elapsed), 2) if elapsed else None,
        "median_elapsed_ms": round(statistics.median(elapsed), 2) if elapsed else None,
        "mean_input_tokens": round(statistics.mean(input_tokens), 2) if input_tokens else None,
        "mean_output_tokens": round(statistics.mean(output_tokens), 2) if output_tokens else None,
        "mean_total_tokens": round(statistics.mean(total_tokens), 2) if total_tokens else None,
        "median_total_tokens": round(statistics.median(total_tokens), 2) if total_tokens else None,
    }


def evaluate_runs(
    raw_traces: Any,
    *,
    require_all: bool = True,
) -> dict[str, Any]:
    """Validate traces and calculate overall and per-language metrics."""
    if isinstance(raw_traces, dict):
        raw_traces = raw_traces.get("runs")
    if not isinstance(raw_traces, list):
        raise ValueError("trace input must be a JSON array or an object with a 'runs' array")

    validated = [_validate_trace(trace, index) for index, trace in enumerate(raw_traces, 1)]
    by_id: dict[str, dict[str, Any]] = {}
    for trace in validated:
        task_id = trace["task_id"]
        if task_id in by_id:
            raise ValueError(f"duplicate trace for task_id {task_id!r}")
        by_id[task_id] = trace

    missing = sorted(_TASK_BY_ID.keys() - by_id.keys())
    if require_all and missing:
        raise ValueError(f"missing traces for task IDs: {', '.join(missing)}")
    if not by_id:
        raise ValueError("at least one trace is required")

    selected_tasks = [task for task in TASKS if task["id"] in by_id]
    per_language = {
        lang: _metrics([t for t in selected_tasks if t["language"] == lang], by_id)
        for lang in ("cs", "en")
        if any(t["language"] == lang for t in selected_tasks)
    }
    return {
        "suite": TASK_SUITE,
        "trace_format": TRACE_FORMAT,
        "metrics": _metrics(selected_tasks, by_id),
        "by_language": per_language,
    }


def _validate_comparison_run(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} comparison run must be an object")
    metadata: dict[str, str] = {}
    for field in ("model_id", "profile", "repository_id", "source_revision", "suite_fingerprint"):
        item = value.get(field)
        if not isinstance(item, str) or not item or item != item.strip() or len(item) > 160:
            raise ValueError(f"{label}.{field} must be a non-empty bounded string")
        if any(ord(char) < 0x20 or ord(char) == 0x7F for char in item):
            raise ValueError(f"{label}.{field} contains control characters")
        if field in {"repository_id", "model_id"} and (
            item.startswith(("/", "\\")) or "\\" in item or re.match(r"^[A-Za-z]:", item)
        ):
            raise ValueError(f"{label}.{field} must be an identifier, not a local path")
        if field == "model_id" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/@+-]{0,159}", item):
            raise ValueError(f"{label}.model_id must be a safe model identifier")
        if field == "profile" and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", item):
            raise ValueError(f"{label}.profile must be a safe profile identifier")
        if field == "repository_id" and not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]*(?:/[A-Za-z0-9][A-Za-z0-9_.-]*){0,3}", item
        ):
            raise ValueError(f"{label}.repository_id must be a safe repository identifier")
        metadata[field] = item
    if not re.fullmatch(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})", metadata["source_revision"]):
        raise ValueError(f"{label}.source_revision must be a 40- or 64-character Git object ID")
    if metadata["suite_fingerprint"] != task_suite_fingerprint():
        raise ValueError(f"{label}.suite_fingerprint does not match the current task suite")
    traces = value.get("traces")
    if not isinstance(traces, list):
        raise ValueError(f"{label}.traces must be an array")
    return {**metadata, "traces": traces}


def _metric_deltas(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, int | float | None]:
    deltas: dict[str, int | float | None] = {}
    for field in _COMPARISON_METRICS:
        before, after = baseline.get(field), candidate.get(field)
        if (isinstance(before, bool) or isinstance(after, bool)
                or not isinstance(before, (int, float)) or not isinstance(after, (int, float))):
            deltas[field] = None
        else:
            delta = after - before
            deltas[field] = round(delta, 4 if field in _RATIO_METRICS else 2)
    return deltas


def _action_source_deltas(
    baseline: dict[str, Any], candidate: dict[str, Any]
) -> dict[str, int]:
    before = baseline.get("first_action_source_counts", {})
    after = candidate.get("first_action_source_counts", {})
    return {source: after.get(source, 0) - before.get(source, 0) for source in ("hub", "native", "none")}


def _native_category_deltas(
    baseline: dict[str, Any], candidate: dict[str, Any]
) -> dict[str, int]:
    def counts(metrics: dict[str, Any]) -> dict[str, int]:
        return {row["action"]: row["count"] for row in metrics.get("native_action_categories", [])}

    before = counts(baseline)
    after = counts(candidate)
    return {action: after.get(action, 0) - before.get(action, 0) for action in sorted(before.keys() | after.keys())}


def evaluate_comparison(raw: Any) -> dict[str, Any]:
    """Compare paired traces only when model, profile, repository, and task inputs match."""
    if not isinstance(raw, dict):
        raise ValueError("comparison input must be an object")
    baseline = _validate_comparison_run(raw.get("baseline"), "baseline")
    candidate = _validate_comparison_run(raw.get("candidate"), "candidate")
    for field in ("model_id", "profile", "repository_id", "suite_fingerprint"):
        if baseline[field] != candidate[field]:
            raise ValueError(f"baseline and candidate must use the same {field}")

    before = evaluate_runs(baseline["traces"])
    after = evaluate_runs(candidate["traces"])
    language_deltas = {
        language: _metric_deltas(before["by_language"][language], after["by_language"][language])
        for language in sorted(set(before["by_language"]) & set(after["by_language"]))
    }
    return {
        "suite": TASK_SUITE,
        "trace_format": TRACE_FORMAT,
        "suite_fingerprint": baseline["suite_fingerprint"],
        "matched": {
            "model_id": baseline["model_id"],
            "profile": baseline["profile"],
            "repository_id": baseline["repository_id"],
            "same_task_inputs": True,
        },
        "baseline_source_revision": baseline["source_revision"],
        "candidate_source_revision": candidate["source_revision"],
        "baseline": before,
        "candidate": after,
        "deltas_candidate_minus_baseline": _metric_deltas(before["metrics"], after["metrics"]),
        "first_action_source_count_deltas": _action_source_deltas(before["metrics"], after["metrics"]),
        "native_action_category_deltas": _native_category_deltas(before["metrics"], after["metrics"]),
        "deltas_by_language": language_deltas,
    }


def _read_traces(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read trace JSON: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--tasks", action="store_true", help="print task IDs and prompts only")
    mode.add_argument("--traces", type=Path, help="evaluate JSON traces")
    mode.add_argument("--compare", type=Path, help="compare paired baseline/candidate traces")
    args = parser.parse_args(argv)

    if args.tasks:
        print(json.dumps(
            {
                "suite": TASK_SUITE,
                "trace_format": TRACE_FORMAT,
                "suite_fingerprint": task_suite_fingerprint(),
                "tasks": [
                    {"task_id": task["id"], "language": task["language"], "prompt": task["prompt"]}
                    for task in TASKS
                ],
            },
            ensure_ascii=False,
            indent=2,
        ))
        return 0

    try:
        source = _read_traces(args.compare or args.traces)
        result = (
            evaluate_comparison(source)
            if args.compare is not None else evaluate_runs(source)
        )
    except ValueError as exc:
        print(f"invalid tool-choice traces: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
