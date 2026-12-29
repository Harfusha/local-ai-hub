from __future__ import annotations

from copy import deepcopy
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path
import subprocess

import pytest

from tools.benchmark_git_change_evaluation import _group_pair_counts, evaluate


def test_evaluation_reader_bounds_all_input_files(tmp_path):
    from tools.benchmark_git_change_evaluation import _MAX_BYTES, _read_json_file

    path = tmp_path / "corpus.json"
    path.write_bytes(b" " * (_MAX_BYTES + 1))
    with pytest.raises(ValueError, match="Corpus file exceeds byte budget"):
        _read_json_file(path, "Corpus")
    path.write_text('{"ok": true}', encoding="utf-8")
    assert _read_json_file(path, "Corpus") == {"ok": True}


@pytest.mark.parametrize("groups", [[[["unhashable"]]], [None], ["not-a-group"]])
def test_evaluation_rejects_malformed_expected_groups(paired_results, groups):
    invalid = deepcopy(paired_results)
    invalid["cases"][0]["expected_commit_groups"] = groups
    with pytest.raises(ValueError, match="Expected commit groups"):
        evaluate(invalid)


def test_group_pair_counts_matches_explicit_pairs():
    def pairs(groups):
        return {tuple(sorted(pair)) for group in groups for pair in combinations(group, 2)}

    partitions = [
        [["a", "b", "c", "d"]],
        [["a", "b"], ["c", "d"]],
        [["a", "c"], ["b", "d"]],
        [["a"], ["b", "c"], ["d"]],
    ]
    for predicted in partitions:
        for expected in partitions:
            actual_pairs, expected_pairs = pairs(predicted), pairs(expected)
            assert _group_pair_counts(predicted, expected) == (
                len(actual_pairs & expected_pairs),
                len(actual_pairs - expected_pairs),
                len(expected_pairs - actual_pairs),
            )


def test_group_pair_counts_handles_large_groups():
    groups = [[f"{group}/{path}" for path in range(256)] for group in range(64)]
    assert _group_pair_counts(groups, groups) == (64 * 256 * 255 // 2, 0, 0)


def _evaluation_corpus(results):
    case = results["cases"][0]
    task = "Review the exact change for correctness and propose commit groups."
    paths = sorted({path for group in case["expected_commit_groups"] for path in group})
    task_digest = hashlib.sha256(json.dumps(
        {"task": task, "changed_paths": paths}, sort_keys=True, separators=(",", ":"),
    ).encode()).hexdigest()
    results["cases"][0]["task_digest"] = task_digest
    for arm in ("raw", "compact"):
        case[arm]["identity"]["task_digest"] = task_digest
    return {
        "schema": 1,
        "repository": "owner/repo",
        "protocol": {
            "pairing": "same_task_snapshot_model_and_settings",
            "raw_arm": "standard_git_diff_and_repository_tools",
            "compact_arm": "gci_summary_delta_semantics_dependency_review_targeted_details",
            "usage_source": "provider_reported_required",
            "adjudication": "independent_of_evaluated_model_outputs",
        },
        "cases": [{
            "case_id": case["case_id"], "task": task, "task_digest": task_digest,
            "revision": case["revision"],
            "source": {"kind": "historical_git", "base": "c" * 40, "head": case["revision"]},
            "cost_scenario": "ordinary",
            "changed_paths": paths,
            "expected_finding_ids": case["expected_finding_ids"],
            "expected_commit_groups": case["expected_commit_groups"],
            "findings": [{"id": finding_id, "severity": "moderate",
                          "summary": "fixture adjudication", "evidence": [
                              {"path": paths[0], "revision": case["revision"],
                               "start_line": 1, "end_line": 1,
                               "snippet": "fixture",
                               "basis": "Pinned source and regression evidence"},
                          ]} for finding_id in case["expected_finding_ids"]],
            "adjudication": {
                "method": "independent_source_and_test_review",
                "independent_of_model_outputs": True,
                "rationale": "Gold labels were set from source and tests before either paired run.",
                "evidence_refs": [{"path": paths[0], "revision": case["revision"],
                                   "start_line": 1, "end_line": 1,
                                   "snippet": "fixture",
                                   "basis": "Pinned source and regression evidence"}],
            },
        }],
    }


@pytest.fixture
def paired_results():
    shared = {
        "input_tokens": 1000,
        "output_tokens": 100,
        "cached_input_tokens": 100,
        "calls": 2,
        "retry_calls": 0,
        "retry_input_tokens": 0,
        "retry_output_tokens": 0,
        "detail_followup_calls": 1,
        "tool_schema_input_tokens_est": 50,
        "elapsed_ms": 1200,
        "local_cpu_ms": 500,
        "peak_memory_bytes": 1000000,
        "finding_ids": ["F-001"],
        "commit_groups": [["src/a.py", "tests/a_test.py"], ["docs/readme.md"]],
        "commit_message_scores": [4, 5],
        "result_correct": True,
        "completed": True,
        "usage_source": "provider_reported",
    }
    compact = {
        **shared, "input_tokens": 600, "cached_input_tokens": 50, "output_tokens": 120,
        "commit_groups": [["src/a.py"], ["tests/a_test.py"], ["docs/readme.md"]],
        "commit_message_scores": [3, 4, 5], "result_correct": False,
    }
    result = {
        "schema": 3,
        "cases": [{
            "case_id": "case-1",
            "task_digest": "a" * 64,
            "revision": "b" * 40,
            "provider_model": "model-v1",
            "provider_settings_digest": "c" * 64,
            "expected_finding_ids": ["F-001", "F-002"],
            "expected_commit_groups": [["src/a.py", "tests/a_test.py"], ["docs/readme.md"]],
            "raw": shared,
            "compact": compact,
        }],
    }
    case = result["cases"][0]
    identity = {key: case[key] for key in (
        "case_id", "task_digest", "revision", "provider_model", "provider_settings_digest"
    )}
    for arm in ("raw", "compact"):
        case[arm]["identity"] = dict(identity)
    return result


@pytest.mark.parametrize("field,value", [
    ("case_id", "other-case"), ("task_digest", "d" * 64), ("revision", "d" * 40),
    ("provider_model", "other-model"), ("provider_settings_digest", "d" * 64),
])
def test_evaluation_rejects_each_unpaired_run_identity(paired_results, field, value):
    paired_results["cases"][0]["compact"]["identity"][field] = value
    with pytest.raises(ValueError, match="identity does not match"):
        evaluate(paired_results)


def test_paired_cli_with_synthetic_corpus_and_billing(paired_results, tmp_path):
    import sys

    corpus = _evaluation_corpus(paired_results)
    case = corpus["cases"][0]
    files = []
    for path in case["changed_paths"]:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"fixture\n")
        files.append({"path": path, "fixture": path, "sha256": hashlib.sha256(target.read_bytes()).hexdigest()})
    revision = hashlib.sha256(json.dumps(
        sorted((item["path"], item["sha256"]) for item in files),
        separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()
    case["source"] = {"kind": "synthetic_fixture", "files": files}
    case["revision"] = paired_results["cases"][0]["revision"] = revision
    for arm in ("raw", "compact"):
        paired_results["cases"][0][arm]["identity"]["revision"] = revision
    refs = case["adjudication"]["evidence_refs"] + [ref for f in case["findings"] for ref in f["evidence"]]
    for ref in refs:
        ref["revision"] = revision
    charges = [
        {"identity": paired_results["cases"][0][arm]["identity"], "arm": arm, "currency": "USD",
         "amount_microunits": amount, "calls": paired_results["cases"][0][arm]["calls"],
         "source": "provider_reported"}
        for arm, amount in (("raw", 100), ("compact", 120))
    ]
    for name, value in (("corpus", corpus), ("results", paired_results), ("billing", {"schema": 1, "charges": charges})):
        (tmp_path / (name + ".json")).write_text(json.dumps(value), encoding="utf-8")
    script = Path(__file__).parents[1] / "tools" / "benchmark_git_change_evaluation.py"
    command = [sys.executable, str(script), str(tmp_path / "results.json"), "--corpus", str(tmp_path / "corpus.json"),
               "--billing", str(tmp_path / "billing.json"), "--repository-root", str(tmp_path)]
    completed = subprocess.run(command, capture_output=True, text=True, check=True)
    report = json.loads(completed.stdout)
    assert report["input_token_difference"] == 400
    assert report["billing"]["pairs"][0]["raw_minus_compact_microunits"] == -20
    assert report["all_pairs_completed"] is True
    assert report["corpus_sha256"]
    charges[1]["identity"] = {**charges[1]["identity"], "provider_model": "different"}
    (tmp_path / "billing.json").write_text(json.dumps({"schema": 1, "charges": charges}), encoding="utf-8")
    failed = subprocess.run(command, capture_output=True, text=True, check=False)
    assert failed.returncode != 0
    assert "Billing identity does not match" in failed.stderr


def test_paired_evaluation_reports_provider_tokens_and_adjudicated_quality(paired_results):
    report = evaluate(paired_results)

    assert report["input_token_difference"] == 400
    assert report["uncached_input_token_difference"] == 350
    assert report["aggregate"]["raw"]["false_negative"] == 1
    assert report["aggregate"]["compact"]["false_negative"] == 1
    assert report["aggregate"]["compact"]["precision"] == 1.0
    assert report["aggregate"]["compact"]["recall"] == 0.5
    assert report["all_pairs_completed"] is True
    assert report["compact_no_additional_missed_findings_per_case"] is True
    assert "not_independently_authenticated" in report["usage_provenance"]
    pair = report["pairs"][0]
    assert pair["raw_grouping_precision"] == pair["raw_grouping_recall"] == 1.0
    assert pair["compact_grouping_recall"] == 0.0
    assert pair["raw_commit_message_mean"] == 4.5
    assert pair["compact_result_correct"] is False
    assert report["aggregate"]["compact"]["retry_calls"] == 0
    assert report["aggregate"]["compact"]["detail_followup_calls"] == 1
    assert report["aggregate"]["compact"]["tool_schema_input_tokens_est"] == 50
    assert report["aggregate"]["compact"]["elapsed_ms"] == 1200
    assert report["aggregate"]["compact"]["local_cpu_ms"] == 500
    assert report["aggregate"]["compact"]["peak_memory_bytes"] == 1000000
    assert report["aggregate"]["compact"]["completion_rate"] == 1.0
    assert report["aggregate"]["compact"]["result_correct_rate"] == 0.0
    assert report["aggregate"]["compact"]["average_elapsed_ms"] == 1200.0
    assert report["aggregate"]["compact"]["average_local_cpu_ms"] == 500.0


def test_evaluation_rejects_estimated_usage_as_provider_evidence(paired_results):
    invalid = deepcopy(paired_results)
    invalid["cases"][0]["compact"]["usage_source"] = "estimated"

    with pytest.raises(ValueError, match="Provider-reported usage"):
        evaluate(invalid)


def test_evaluation_rejects_changed_revision_pairing(paired_results):
    invalid = deepcopy(paired_results)
    invalid["cases"][0]["revision"] = "not-a-revision"

    with pytest.raises(ValueError, match="Invalid or duplicate evaluation identity"):
        evaluate(invalid)


def test_evaluation_records_and_requires_one_shared_provider_settings_digest(paired_results):
    report = evaluate(paired_results)
    assert report["pairs"][0]["provider_settings_digest"] == "c" * 64

    invalid = deepcopy(paired_results)
    invalid["cases"][0].pop("provider_settings_digest")
    with pytest.raises(ValueError, match="shared task, revision, model, settings"):
        evaluate(invalid)

    invalid = deepcopy(paired_results)
    invalid["cases"][0]["provider_settings_digest"] = "not-a-digest"
    with pytest.raises(ValueError, match="Invalid or duplicate evaluation identity"):
        evaluate(invalid)


def test_evaluation_rejects_legacy_schema_one(paired_results):
    invalid = deepcopy(paired_results)
    invalid["schema"] = 1

    with pytest.raises(ValueError, match="schema 3"):
        evaluate(invalid)


def test_evaluation_requires_commit_groups_to_partition_changed_paths(paired_results):
    invalid = deepcopy(paired_results)
    invalid["cases"][0]["compact"]["commit_groups"] = [["src/a.py"], ["src/a.py"]]

    with pytest.raises(ValueError, match="partition"):
        evaluate(invalid)


def test_evaluation_keeps_no_savings_and_higher_compact_cost_visible(paired_results):
    paired_results["cases"][0]["compact"]["input_tokens"] = 1100

    report = evaluate(paired_results)

    assert report["input_token_difference"] == -100


def test_evaluation_accepts_unicode_and_space_in_git_paths(paired_results):
    case = paired_results["cases"][0]
    expected = [["src/naïve file.py", "tests/naïve file_test.py"], ["docs/readme.md"]]
    case["expected_commit_groups"] = expected
    for name in ("raw", "compact"):
        case[name]["commit_groups"] = expected
        case[name]["commit_message_scores"] = [4, 5]

    report = evaluate(paired_results)

    assert report["aggregate"]["raw"]["grouping_recall"] == 1.0

def test_context_benchmark_is_explicitly_an_estimate(tmp_path):
    from tools.benchmark_git_change_context import measure

    report = measure(tmp_path, files=2, lines=10)

    assert report["fixture"] == {"files": 2, "lines_per_file": 10}
    assert report["estimated_net_difference"] == (
        report["estimated_tokens"]["raw_total"] - report["estimated_tokens"]["compact_scenario_total"]
    )
    assert "no provider tokenizer" in report["limitations"]
    assert report["git_subprocesses"] >= 4
    performance = report["performance"]
    assert performance["observation_initial_ms"] >= 0
    assert performance["observation_repeat_ms"] >= 0
    assert performance["process_cpu_ms"] >= 0
    if os.name == "nt":
        assert performance["peak_memory_bytes"] > 0
    else:
        assert performance["peak_memory_bytes"] is None or performance["peak_memory_bytes"] > 0


def test_context_benchmark_reports_measured_local_pipeline_costs(tmp_path):
    from tools.benchmark_git_change_context import measure

    report = measure(tmp_path, files=2, lines=10)

    assert report["tool_requests"] == {"raw": 2, "compact": 4}
    costs = report["estimated_tokens"]
    assert costs["summary_refresh"] > 0
    assert costs["compact_scenario_total"] == sum(costs[key] for key in (
        "compact_initial", "summary_refresh", "delta_repeat", "targeted_raw_followup",
    ))
    assert report["cache"]["backend"] == "sqlite_l2"
    assert report["cache"]["get_calls"] > 0
    assert report["cache"]["set_calls"] > 0
    assert report["cache"]["size_bytes"] > 0
    assert report["database_operations"] > 0
    assert report["local_inference_calls"] == 0
    assert report["desktop_responsiveness_ms"] is None
    assert report["commit_sequence"]["success"] is True
    assert report["commit_sequence"]["commit_ready"] is False
    assert report["performance"]["commit_plan_ms"] >= 0
    assert report["performance"]["warm_delta_ms"] >= 0
    assert report["performance"]["warm_cache_hits"] >= 1
    for phase in ("atom_analysis_ms", "grouping_ms", "dependency_graph_ms"):
        assert report["performance"][phase] >= 0
    patch_reads = report["patch_batch_read_benchmark"]
    assert patch_reads["identical_patch_bytes"] is True
    assert patch_reads["individual"]["git_calls_per_run"] == 2
    assert patch_reads["batched"]["git_calls_per_run"] == 1


def test_patch_batch_benchmark_skips_scopes_over_its_bound():
    from tools.benchmark_git_change_context import _measure_patch_batch_reads

    calls = []
    result = _measure_patch_batch_reads([f"file-{index}.txt" for index in range(129)], lambda *args: calls.append(args))

    assert result == {"available": False, "path_count": 129, "reason": "bounded_to_128_paths"}
    assert calls == []


def test_context_benchmark_accepts_large_dirty_worktree_scenario(tmp_path):
    from tools.benchmark_git_change_context import measure

    report = measure(tmp_path, files=20, lines=10)

    assert report["fixture"] == {"files": 20, "lines_per_file": 10}
    assert report["commit_sequence"]["success"] is False
    assert report["commit_sequence"]["error"] == "Dependency order unavailable or exceeds sequence step budget"


def test_context_benchmark_uses_server_sessions_above_one_hundred_paths(tmp_path):
    from tools.benchmark_git_change_context import measure

    report = measure(tmp_path, files=101, lines=10)

    assert report["fixture"] == {"files": 101, "lines_per_file": 10}
    assert report["observed_files"] == 101
    assert report["performance"]["snapshot_continuations"] > 0
    assert report["performance"]["staged_observation_ms"] is None
    assert report["performance"]["commit_plan_ms"] is None
    assert report["tool_requests"]["compact"] >= 16 + report["performance"]["snapshot_continuations"]


def test_context_benchmark_cli_reports_invalid_scale_as_argument_error(monkeypatch, capsys):
    from tools.benchmark_git_change_context import main

    monkeypatch.setattr("sys.argv", ["benchmark_git_change_context.py", "--files", "2049"])

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 2
    assert "--files must be between 2 and 2048" in capsys.readouterr().err


def test_context_benchmark_refuses_nonempty_fixture_root_without_touching_files(tmp_path):
    from tools.benchmark_git_change_context import measure

    sentinel = tmp_path / "keep.txt"
    sentinel.write_text("user data", encoding="utf-8")

    with pytest.raises(ValueError, match="fixture root must be empty"):
        measure(tmp_path, files=2, lines=10)

    assert sentinel.read_text(encoding="utf-8") == "user data"
    assert not (tmp_path / ".git").exists()


def test_historical_benchmark_reports_measured_request_and_cache_costs(tmp_path):
    from tools.benchmark_git_change_context import measure_history

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    (tmp_path / "module.py").write_text("value = 1\n", encoding="utf-8")
    git("add", "--", ".")
    git("commit", "-m", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "module.py").write_text("value = 2\n", encoding="utf-8")
    (tmp_path / "new.py").write_text("value = 3\n", encoding="utf-8")
    git("add", "--", ".")
    git("commit", "-m", "change")

    report = measure_history(tmp_path, base, git("rev-parse", "HEAD"))

    assert not (tmp_path / ".git" / "hub-change-benchmark.sqlite3").exists()
    assert report["tool_requests"]["raw"] == report["transport"]["raw_diff_batches"]
    assert report["tool_requests"]["compact"] > 0
    assert report["cache"]["backend"] == "sqlite_l2"
    assert report["cache"]["set_calls"] > 0
    assert report["database_operations"] > 0
    assert report["local_inference_calls"] == 0
    assert report["desktop_responsiveness_ms"] is None
    assert report["performance"]["atom_analysis_ms"] >= 0


def test_corpus_evaluation_rejects_result_drift(paired_results, tmp_path):
    from tools.benchmark_git_change_evaluation import evaluate_with_corpus

    corpus = _evaluation_corpus(paired_results)
    case = corpus["cases"][0]
    paths = case["changed_paths"]
    for path in paths:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("fixture\n", encoding="utf-8")
    files = [{"path": path, "fixture": path,
              "sha256": hashlib.sha256((tmp_path / path).read_bytes()).hexdigest()} for path in paths]
    revision = hashlib.sha256(json.dumps(
        sorted((item["path"], item["sha256"]) for item in files),
        separators=(",", ":"), ensure_ascii=False,
    ).encode()).hexdigest()
    case["source"] = {"kind": "synthetic_fixture", "files": files}
    case["revision"] = paired_results["cases"][0]["revision"] = revision
    for arm in ("raw", "compact"):
        paired_results["cases"][0][arm]["identity"]["revision"] = revision
    for ref in case["adjudication"]["evidence_refs"] + [ref for f in case["findings"] for ref in f["evidence"]]:
        ref["revision"] = revision
    assert evaluate_with_corpus(corpus, paired_results, repository_root=tmp_path)["case_count"] == 1

    wrong_revision = deepcopy(paired_results)
    wrong_revision["cases"][0]["revision"] = "d" * 40
    for arm in ("raw", "compact"):
        wrong_revision["cases"][0][arm]["identity"]["revision"] = "d" * 40
    with pytest.raises(ValueError, match="does not match pinned corpus"):
        evaluate_with_corpus(corpus, wrong_revision, repository_root=tmp_path)

    wrong_gold = deepcopy(paired_results)
    wrong_gold["cases"][0]["expected_finding_ids"] = ["F-002"]
    with pytest.raises(ValueError, match="does not match pinned corpus"):
        evaluate_with_corpus(corpus, wrong_gold, repository_root=tmp_path)

    (tmp_path / paths[0]).write_text("changed source\n", encoding="utf-8")
    with pytest.raises(ValueError, match="content digest changed"):
        evaluate_with_corpus(corpus, paired_results, repository_root=tmp_path)


def test_historical_corpus_pins_deleted_evidence_to_base(paired_results, tmp_path, monkeypatch):
    from tools.benchmark_git_change_evaluation import validate_corpus_sources

    def git(*args):
        return subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    git("init")
    git("config", "user.name", "Fixture")
    git("config", "user.email", "fixture@example.invalid")
    corpus = _evaluation_corpus(paired_results)
    case = corpus["cases"][0]
    paths = case["changed_paths"]
    for path in paths:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("fixture\n", encoding="utf-8")
    git("add", "--", ".")
    git("commit", "-m", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / paths[0]).unlink()
    for path in paths[1:]:
        (tmp_path / path).write_text("updated\n", encoding="utf-8")
    git("add", "--", ".")
    git("commit", "-m", "delete and modify")
    head = git("rev-parse", "HEAD")
    case["revision"] = head
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "nonexistent-git-dir"))
    case["source"] = {"kind": "historical_git", "base": base, "head": head}
    refs = case["adjudication"]["evidence_refs"] + [ref for f in case["findings"] for ref in f["evidence"]]
    for ref in refs:
        ref["revision"] = base
    validate_corpus_sources(corpus, tmp_path)
    for ref in refs:
        ref["revision"] = head
    with pytest.raises(ValueError, match="evidence revision"):
        validate_corpus_sources(corpus, tmp_path)

    for ref in refs:
        ref["path"] = paths[1]
        ref["revision"] = base
    with pytest.raises(ValueError, match="evidence revision"):
        validate_corpus_sources(corpus, tmp_path)
    for ref in refs:
        ref["revision"] = head
        ref["snippet"] = "updated"
    validate_corpus_sources(corpus, tmp_path)


def test_checked_in_corpus_has_synthetic_and_historical_adjudicated_cases():
    from tools.benchmark_git_change_evaluation import validate_corpus, validate_corpus_sources

    root = Path(__file__).parents[1]
    path = root / "benchmarks" / "git_change_evaluation_corpus.json"
    corpus = validate_corpus(json.loads(path.read_text(encoding="utf-8")))
    validate_corpus_sources(corpus, root)
    kinds = {case["source"]["kind"] for case in corpus["cases"]}
    assert {"synthetic_fixture", "historical_git"} <= kinds
    assert any(case["expected_finding_ids"] for case in corpus["cases"])
    assert any(not case["expected_finding_ids"] for case in corpus["cases"])
    assert any(case["cost_scenario"] == "small_change_may_cost_more" for case in corpus["cases"])
    assert all(case["adjudication"]["independent_of_model_outputs"] is True for case in corpus["cases"])
    payment = next(case for case in corpus["cases"] if case["case_id"] == "synthetic-negative-payment-amount")
    assert len(payment["expected_commit_groups"]) == 2
    assert set(payment["expected_commit_groups"][0]) == {"src/payments.py", "tests/test_payments.py"}
    assert payment["expected_commit_groups"][1] == ["docs/quickstart.md"]


def test_pinned_corpus_checkout_preserves_bytes_with_crlf_git_defaults(tmp_path):
    from tools.benchmark_git_change_evaluation import validate_corpus_sources

    root = Path(__file__).parents[1]
    corpus = json.loads((root / "benchmarks/git_change_evaluation_corpus.json").read_text(encoding="utf-8"))
    corpus["cases"] = [case for case in corpus["cases"] if case["source"]["kind"] == "synthetic_fixture"]
    fixtures = {
        item["fixture"]: subprocess.check_output(["git", "show", f"HEAD:{item['fixture']}"], cwd=root)
        for case in corpus["cases"] for item in case["source"]["files"]
    }
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True, capture_output=True)
    (tmp_path / ".gitattributes").write_bytes((root / ".gitattributes").read_bytes())
    for path, content in fixtures.items():
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    # Seed the exact reviewed bytes, then perform a real checkout with Windows
    # line-ending defaults. No history copy or platform-specific shell is needed.
    subprocess.run(
        ["git", "-c", "core.autocrlf=false", "add", "--", ".gitattributes", *fixtures],
        cwd=tmp_path, check=True, capture_output=True,
    )
    for path in fixtures:
        (tmp_path / path).unlink()
    subprocess.run(
        ["git", "-c", "core.autocrlf=true", "-c", "core.eol=crlf", "checkout-index", "--all", "--force"],
        cwd=tmp_path, check=True, capture_output=True,
    )
    for path, content in fixtures.items():
        assert (tmp_path / path).read_bytes() == content, f"Checkout changed pinned fixture {path}"
    validate_corpus_sources(corpus, tmp_path)


@pytest.mark.parametrize("alteration", ["line_endings", "source_text"])
def test_pinned_corpus_rejects_changed_bytes_without_normalizing_them(tmp_path, alteration):
    from tools.benchmark_git_change_evaluation import validate_corpus_sources

    root = Path(__file__).parents[1]
    corpus = json.loads((root / "benchmarks/git_change_evaluation_corpus.json").read_text(encoding="utf-8"))
    corpus["cases"] = [case for case in corpus["cases"] if case["source"]["kind"] == "synthetic_fixture"]
    for case in corpus["cases"]:
        for item in case["source"]["files"]:
            target = tmp_path / item["fixture"]
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(subprocess.check_output(["git", "show", f"HEAD:{item['fixture']}"], cwd=root))
    validate_corpus_sources(corpus, tmp_path)

    target = tmp_path / "benchmarks/fixtures/git_change_evaluation/payments.py"
    original = target.read_bytes()
    changed = original.replace(b"\n", b"\r\n") if alteration == "line_endings" else original.replace(b"== 0", b"<= 0")
    assert changed != original
    target.write_bytes(changed)

    with pytest.raises(ValueError, match="Synthetic fixture content digest changed"):
        validate_corpus_sources(corpus, tmp_path)


def test_corpus_rejects_unsafe_fixture_and_unverifiable_evidence():
    from tools.benchmark_git_change_evaluation import validate_corpus, validate_corpus_sources

    root = Path(__file__).parents[1]
    source = json.loads((root / "benchmarks" / "git_change_evaluation_corpus.json").read_text(encoding="utf-8"))
    invalid_path = deepcopy(source)
    invalid_path["cases"][1]["source"]["files"][0]["fixture"] = "../outside.py"
    with pytest.raises(ValueError, match="fixture mapping"):
        validate_corpus(invalid_path)

    invalid_source = deepcopy(source)
    invalid_source["cases"][1]["source"]["kind"] = []
    with pytest.raises(ValueError, match="Corpus source"):
        validate_corpus(invalid_source)

    invalid_evidence = deepcopy(source)
    invalid_evidence["cases"][1]["findings"][0]["evidence"][0]["snippet"] = "not in fixture"
    with pytest.raises(ValueError, match="does not match its source lines"):
        validate_corpus_sources(validate_corpus(invalid_evidence), root)
