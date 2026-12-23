from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

from local_ai_hub.command_broker import CommandBroker, CommandInvocation
from local_ai_hub.repo_state import RepoStateTracker


class _Artifacts:
    def put(self, *_args, **_kwargs):
        return "artifact"


def _percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    position = (len(ordered) - 1) * fraction
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def _command_broker(state_root: Path) -> CommandBroker:
    config = {
        "server": {"state_dir": str(state_root / "state")},
        "workspace_cache": {"fingerprint_ttl_seconds": 60.0},
        "commands": {
            "enabled": True,
            "coalesced_wait_seconds": 2,
            "max_output_chars": 4096,
        },
    }
    return CommandBroker(config, _Artifacts(), RepoStateTracker(config))


def _timed_run(
    broker: CommandBroker,
    command: str | CommandInvocation,
    cwd: Path,
    *,
    force: bool,
) -> tuple[dict, float]:
    starts = time.perf_counter()
    result = broker.run(command, str(cwd), force=force)
    return result, (time.perf_counter() - starts) * 1000


def _assert_git_revision(result: dict) -> None:
    state = result["repo_state"]
    assert state["success"] is True
    assert state["kind"] == "git", state
    assert state["degraded"] is False
    assert state["stale"] is False
    assert result["repository_revision"] == state["fingerprint"]
    assert result["repository_revision"]


def _phase_percentiles(samples: list[dict[str, float]]) -> dict[str, dict[str, float]]:
    names = sorted({name for sample in samples for name in sample})
    return {
        name: {
            "p50": statistics.median(float(sample.get(name, 0.0)) for sample in samples),
            "p95": _percentile(
                [float(sample.get(name, 0.0)) for sample in samples], 0.95
            ),
        }
        for name in names
    }


def _workload_metrics(
    cold_ms: list[float],
    repeat_ms: list[float],
    cold_cache_hits: list[bool | None],
    repeat_cache_hits: list[bool | None],
    cold_phases: list[dict[str, float]],
    repeat_phases: list[dict[str, float]],
    *,
    output_parity: bool,
    same_revision: bool,
) -> dict:
    cold_executions = [
        (elapsed, phases)
        for elapsed, hit, phases in zip(cold_ms, cold_cache_hits, cold_phases)
        if hit is False
    ]
    repeat_executions = [
        (elapsed, phases)
        for elapsed, hit, phases in zip(repeat_ms, repeat_cache_hits, repeat_phases)
        if hit is False
    ]
    cached_repeats = [
        elapsed for elapsed, hit in zip(repeat_ms, repeat_cache_hits) if hit is True
    ]
    cold_execution_ms = [elapsed for elapsed, _ in cold_executions]
    repeat_execution_ms = [elapsed for elapsed, _ in repeat_executions]

    def latency(samples: list[float]) -> dict[str, float] | None:
        if not samples:
            return None
        return {"p50": statistics.median(samples), "p95": _percentile(samples, 0.95)}

    def throughput(count: int, samples: list[float]) -> float | None:
        elapsed = sum(samples)
        return count / (elapsed / 1000) if count and elapsed > 0 else None

    return {
        "cold_requests": len(cold_ms),
        "cold_actual_executions": len(cold_execution_ms),
        "cold_cache_hits": sum(hit is True for hit in cold_cache_hits),
        "cold_cache_status_unknown": sum(hit is None for hit in cold_cache_hits),
        "repeat_requests": len(repeat_ms),
        "repeat_actual_executions": len(repeat_execution_ms),
        "cached_repeats": len(cached_repeats),
        "repeat_cache_status_unknown": sum(hit is None for hit in repeat_cache_hits),
        "repeat_cache_hit_rate": (
            len(cached_repeats) / len(repeat_ms) if repeat_ms else None
        ),
        "cold_request_ms": latency(cold_ms),
        "cold_execution_ms": latency(cold_execution_ms),
        "repeat_request_ms": latency(repeat_ms),
        "repeat_execution_ms": latency(repeat_execution_ms),
        "cached_repeat_ms": latency(cached_repeats),
        "cold_request_commands_per_second": throughput(len(cold_ms), cold_ms),
        "cold_execution_commands_per_second": throughput(
            len(cold_execution_ms), cold_execution_ms
        ),
        "repeat_request_commands_per_second": throughput(len(repeat_ms), repeat_ms),
        "repeat_execution_commands_per_second": throughput(
            len(repeat_execution_ms), repeat_execution_ms
        ),
        "cold_execution_phases_ms": _phase_percentiles(
            [phases for _, phases in cold_executions]
        ),
        "repeat_execution_phases_ms": _phase_percentiles(
            [phases for _, phases in repeat_executions]
        ),
        "output_parity": output_parity,
        "same_revision": same_revision,
    }


def test_workload_metrics_separate_executions_and_cached_repeats() -> None:
    metrics = _workload_metrics(
        [10.0, 20.0],
        [5.0, 10.0, 15.0],
        [False, False],
        [True, False, True],
        [{"fingerprint": 2.0}, {"fingerprint": 4.0}],
        [{"fingerprint": 0.0}, {"fingerprint": 6.0}, {"fingerprint": 0.0}],
        output_parity=True,
        same_revision=True,
    )

    assert metrics["cold_actual_executions"] == 2
    assert metrics["repeat_actual_executions"] == 1
    assert metrics["cached_repeats"] == 2
    assert metrics["repeat_cache_hit_rate"] == 2 / 3
    assert metrics["repeat_execution_ms"] == {"p50": 10.0, "p95": 10.0}
    assert metrics["repeat_execution_phases_ms"]["fingerprint"] == {
        "p50": 6.0,
        "p95": 6.0,
    }
    assert metrics["output_parity"] is True
    assert metrics["same_revision"] is True


def _benchmark_worktree(tmp_path: Path) -> Path:
    worktree = tmp_path / "benchmark-repo"
    worktree.mkdir()
    subprocess.run(["git", "init", str(worktree)], check=True, capture_output=True, text=True)
    subprocess.run(["git", "-C", str(worktree), "config", "user.email", "benchmark@example.invalid"], check=True)
    subprocess.run(["git", "-C", str(worktree), "config", "user.name", "Benchmark"], check=True)
    (worktree / "README.md").write_text("stable command benchmark\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(worktree), "add", "README.md"], check=True)
    subprocess.run(["git", "-C", str(worktree), "commit", "-m", "benchmark baseline"], check=True, capture_output=True, text=True)
    return worktree


def test_command_broker_reports_latency_throughput_and_failure_behavior(tmp_path: Path) -> None:
    worktree = _benchmark_worktree(tmp_path)
    broker = _command_broker(tmp_path)
    cold_elapsed: list[float] = []
    warm_elapsed: list[float] = []
    cold_phases: list[dict[str, float]] = []
    warm_phases: list[dict[str, float]] = []
    structured_cold_elapsed: list[float] = []
    structured_warm_elapsed: list[float] = []
    structured_cold_phases: list[dict[str, float]] = []
    structured_warm_phases: list[dict[str, float]] = []
    revisions: set[str] = set()
    paired_outputs_match = True
    paired_exit_codes_match = True
    paired_revisions_match = True
    structured_outputs_match_shell = True
    structured_exit_codes_match_shell = True
    structured_revisions_match_shell = True

    for pair in range(30):
        command = f'"{sys.executable}" -c "print(\'T15_PAIR_{pair}\')"'
        if pair % 2 == 0:
            broker.repo_state.invalidate(str(worktree))
            starts = time.perf_counter()
            cold = broker.run(command, str(worktree), force=True)
            cold_elapsed.append((time.perf_counter() - starts) * 1000)
            starts = time.perf_counter()
            warm = broker.run(command, str(worktree))
            warm_elapsed.append((time.perf_counter() - starts) * 1000)
        else:
            primed = broker.run(command, str(worktree), force=True)
            assert primed["success"] is True
            starts = time.perf_counter()
            warm = broker.run(command, str(worktree))
            warm_elapsed.append((time.perf_counter() - starts) * 1000)
            broker.repo_state.invalidate(str(worktree))
            starts = time.perf_counter()
            cold = broker.run(command, str(worktree), force=True)
            cold_elapsed.append((time.perf_counter() - starts) * 1000)

        assert cold["success"] is True
        assert warm["success"] is True
        _assert_git_revision(cold)
        _assert_git_revision(warm)
        assert cold["cache_hit"] is False
        assert warm["cache_hit"] is True
        assert cold["stdout"] == warm["stdout"] == f"T15_PAIR_{pair}\n"
        assert cold["stderr"] == warm["stderr"] == ""
        assert cold["exit_code"] == warm["exit_code"] == 0
        assert cold["repository_revision"] == warm["repository_revision"]
        paired_outputs_match = paired_outputs_match and (
            cold["stdout"] == warm["stdout"] and cold["stderr"] == warm["stderr"]
        )
        paired_exit_codes_match = paired_exit_codes_match and (
            cold["exit_code"] == warm["exit_code"]
        )
        paired_revisions_match = paired_revisions_match and (
            cold["repository_revision"] == warm["repository_revision"]
        )
        revisions.add(str(cold["repository_revision"]))
        cold_phases.append(cold.get("phase_timings_ms", {}))
        warm_phases.append(warm.get("phase_timings_ms", {}))

        invocation = CommandInvocation(
            argv=[sys.executable, "-c", f"print('T15_PAIR_{pair}')"],
            cwd=str(worktree),
            shell=False,
        )
        if pair % 2 == 0:
            broker.repo_state.invalidate(str(worktree))
            structured_cold, elapsed = _timed_run(broker, invocation, worktree, force=True)
            structured_cold_elapsed.append(elapsed)
            structured_warm, elapsed = _timed_run(broker, invocation, worktree, force=False)
            structured_warm_elapsed.append(elapsed)
        else:
            primed, _ = _timed_run(broker, invocation, worktree, force=True)
            assert primed["success"] is True
            structured_warm, elapsed = _timed_run(broker, invocation, worktree, force=False)
            structured_warm_elapsed.append(elapsed)
            broker.repo_state.invalidate(str(worktree))
            structured_cold, elapsed = _timed_run(broker, invocation, worktree, force=True)
            structured_cold_elapsed.append(elapsed)

        assert structured_cold["success"] is True
        assert structured_warm["success"] is True
        _assert_git_revision(structured_cold)
        _assert_git_revision(structured_warm)
        assert structured_cold["cache_hit"] is False
        assert structured_warm["cache_hit"] is True
        assert structured_cold["stdout"] == structured_warm["stdout"] == cold["stdout"]
        assert structured_cold["stderr"] == structured_warm["stderr"] == cold["stderr"]
        assert structured_cold["exit_code"] == structured_warm["exit_code"] == cold["exit_code"]
        assert structured_cold["repository_revision"] == structured_warm["repository_revision"] == cold["repository_revision"]
        structured_outputs_match_shell = structured_outputs_match_shell and (
            structured_cold["stdout"] == cold["stdout"]
            and structured_warm["stdout"] == warm["stdout"]
            and structured_cold["stderr"] == cold["stderr"]
            and structured_warm["stderr"] == warm["stderr"]
        )
        structured_exit_codes_match_shell = structured_exit_codes_match_shell and (
            structured_cold["exit_code"] == cold["exit_code"]
            and structured_warm["exit_code"] == warm["exit_code"]
        )
        structured_revisions_match_shell = structured_revisions_match_shell and (
            structured_cold["repository_revision"] == cold["repository_revision"]
            and structured_warm["repository_revision"] == warm["repository_revision"]
        )
        revisions.add(str(structured_cold["repository_revision"]))
        structured_cold_phases.append(structured_cold.get("phase_timings_ms", {}))
        structured_warm_phases.append(structured_warm.get("phase_timings_ms", {}))

    failure_elapsed: list[float] = []
    failure_observations: list[dict] = []
    for attempt in range(5):
        command = (
            f'"{sys.executable}" -c '
            f'"import sys; print(\'T15_EXPECTED_FAILURE_{attempt}\'); sys.exit(7)"'
        )
        starts = time.perf_counter()
        result = broker.run(command, str(worktree), force=True)
        failure_elapsed.append((time.perf_counter() - starts) * 1000)
        failure_observations.append(result)
        assert result["success"] is False
        assert result["exit_code"] == 7
        assert result["stdout"] == f"T15_EXPECTED_FAILURE_{attempt}\n"

    report = {
        "pairs": 30,
        "shell_string_pairs": len(cold_elapsed),
        "structured_argv_pairs": len(structured_cold_elapsed),
        "worktree": str(worktree.resolve()),
        "real_git_revision_verified": True,
        "toolchain": sys.executable,
        "platform": sys.platform,
        "unique_repository_revisions": sorted(revisions),
        "all_pairs_same_revision": len(revisions) == 1,
        "successful_observations": len(cold_elapsed) + len(warm_elapsed) + len(structured_cold_elapsed) + len(structured_warm_elapsed),
        "shell_string_successful_observations": len(cold_elapsed) + len(warm_elapsed),
        "structured_argv_successful_observations": len(structured_cold_elapsed) + len(structured_warm_elapsed),
        "failure_cases": len(failure_observations),
        "cold_latency_ms": {
            "p50": statistics.median(cold_elapsed),
            "p95": _percentile(cold_elapsed, 0.95),
        },
        "warm_latency_ms": {
            "p50": statistics.median(warm_elapsed),
            "p95": _percentile(warm_elapsed, 0.95),
        },
        "warm_latency_p50_lower": statistics.median(warm_elapsed) < statistics.median(cold_elapsed),
        "cold_throughput_commands_per_second": len(cold_elapsed) / (sum(cold_elapsed) / 1000),
        "warm_throughput_commands_per_second": len(warm_elapsed) / (sum(warm_elapsed) / 1000),
        "warm_throughput_speedup": sum(cold_elapsed) / sum(warm_elapsed),
        "structured_argv_cold_latency_ms": {
            "p50": statistics.median(structured_cold_elapsed),
            "p95": _percentile(structured_cold_elapsed, 0.95),
        },
        "structured_argv_warm_latency_ms": {
            "p50": statistics.median(structured_warm_elapsed),
            "p95": _percentile(structured_warm_elapsed, 0.95),
        },
        "structured_argv_warm_latency_p50_lower": statistics.median(structured_warm_elapsed) < statistics.median(structured_cold_elapsed),
        "structured_argv_cold_throughput_commands_per_second": len(structured_cold_elapsed) / (sum(structured_cold_elapsed) / 1000),
        "structured_argv_warm_throughput_commands_per_second": len(structured_warm_elapsed) / (sum(structured_warm_elapsed) / 1000),
        "structured_argv_warm_throughput_speedup": sum(structured_cold_elapsed) / sum(structured_warm_elapsed),
        "expected_failure_latency_ms": {
            "p50": statistics.median(failure_elapsed),
            "p95": _percentile(failure_elapsed, 0.95),
        },
        "expected_failure_throughput_per_second": len(failure_elapsed) / (sum(failure_elapsed) / 1000),
        "expected_failure_observed": len(failure_observations),
        "expected_exit_code": 7,
        "all_failure_outputs_preserved": all(
            item.get("stdout") == f"T15_EXPECTED_FAILURE_{index}\n"
            and item.get("exit_code") == 7
            for index, item in enumerate(failure_observations)
        ),
        "paired_outputs_match": paired_outputs_match,
        "paired_exit_codes_match": paired_exit_codes_match,
        "paired_revisions_match": paired_revisions_match,
        "structured_argv_outputs_match_shell": structured_outputs_match_shell,
        "structured_argv_exit_codes_match_shell": structured_exit_codes_match_shell,
        "structured_argv_revisions_match_shell": structured_revisions_match_shell,
        "cold_phase_percentiles_ms": {
            name: {
                "p50": statistics.median(float(item.get(name, 0.0)) for item in cold_phases),
                "p95": _percentile([float(item.get(name, 0.0)) for item in cold_phases], 0.95),
            }
            for name in (
                "command_classification_ms",
                "tool_identity_ms",
                "repository_fingerprint_ms",
                "shell_startup_ms",
                "stream_capture_ms",
            )
        },
        "warm_phase_percentiles_ms": {
            name: {
                "p50": statistics.median(float(item.get(name, 0.0)) for item in warm_phases),
                "p95": _percentile([float(item.get(name, 0.0)) for item in warm_phases], 0.95),
            }
            for name in (
                "command_classification_ms",
                "tool_identity_ms",
                "repository_fingerprint_ms",
                "shell_startup_ms",
                "stream_capture_ms",
            )
        },
        "structured_argv_phase_percentiles_ms": {
            name: {
                "p50": statistics.median(
                    float(item.get(name, 0.0))
                    for item in structured_cold_phases + structured_warm_phases
                ),
                "p95": _percentile(
                    [
                        float(item.get(name, 0.0))
                        for item in structured_cold_phases + structured_warm_phases
                    ],
                    0.95,
                ),
            }
            for name in (
                "command_classification_ms",
                "tool_identity_ms",
                "repository_fingerprint_ms",
                "shell_startup_ms",
                "stream_capture_ms",
            )
        },
    }
    report_json = json.dumps(report, sort_keys=True, separators=(",", ":"))
    print("T15_COMMAND_PERFORMANCE " + report_json)
    report_path_value = os.environ.get("T15_PERFORMANCE_REPORT_PATH")
    if report_path_value:
        report_path = Path(report_path_value).expanduser().resolve(strict=False)
        report_path.parent.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report_json + "\n", encoding="utf-8")

    assert len(cold_elapsed) == len(warm_elapsed) == 30
    assert len(structured_cold_elapsed) == len(structured_warm_elapsed) == 30
    assert report["shell_string_pairs"] == report["structured_argv_pairs"] == 30
    assert report["all_pairs_same_revision"] is True
    assert paired_outputs_match is True
    assert paired_exit_codes_match is True
    assert paired_revisions_match is True
    assert report["successful_observations"] == 120
    assert report["structured_argv_successful_observations"] == 60
    assert report["warm_latency_p50_lower"] is True
    assert report["structured_argv_warm_latency_p50_lower"] is True
    assert structured_outputs_match_shell is True
    assert structured_exit_codes_match_shell is True
    assert structured_revisions_match_shell is True
    assert report["expected_failure_observed"] == 5
    assert report["all_failure_outputs_preserved"] is True


def test_command_broker_benchmarks_cpu_and_dual_stream_workloads(tmp_path: Path) -> None:
    # Other sessions may modify the development checkout during the benchmark.
    # Measure against a real, isolated Git repository with a stable revision.
    worktree = _benchmark_worktree(tmp_path)
    broker = _command_broker(tmp_path)
    # Keep the API compaction layer from replacing raw tail evidence with a stdout prefix.
    broker.inline_chars = broker.max_output_chars * 2
    cpu_code = (
        "import hashlib\n"
        "value=b'T15_CPU'\n"
        "for _ in range(250000):\n"
        "    value=hashlib.sha256(value).digest()\n"
        "print('CPU_DIGEST:'+value.hex())\n"
    )
    streams_code = (
        "import sys; "
        "[(sys.stdout.buffer.write(b'O'*8192),sys.stderr.buffer.write(b'E'*8192)) for _ in range(256)]; "
        "sys.stdout.buffer.write(b'OUT_TAIL_SENTINEL'); sys.stderr.buffer.write(b'ERR_TAIL_SENTINEL')"
    )
    workloads = {
        "cpu": CommandInvocation(argv=[sys.executable, "-c", cpu_code], cwd=str(worktree), shell=False),
        "dual_stream": CommandInvocation(
            argv=[sys.executable, "-c", streams_code], cwd=str(worktree), shell=False
        ),
    }
    report: dict[str, dict] = {}
    for workload_name, invocation in workloads.items():
        cold_ms: list[float] = []
        repeat_ms: list[float] = []
        cold_cache_hits: list[bool | None] = []
        repeat_cache_hits: list[bool | None] = []
        cold_phases: list[dict[str, float]] = []
        repeat_phases: list[dict[str, float]] = []
        revisions: set[str] = set()
        output_parity = True
        for _ in range(3):
            cold, elapsed = _timed_run(broker, invocation, worktree, force=True)
            cold_ms.append(elapsed)
            warm, elapsed = _timed_run(broker, invocation, worktree, force=False)
            repeat_ms.append(elapsed)
            assert cold["success"] is True
            assert warm["success"] is True
            assert cold["stdout"] == warm["stdout"]
            assert cold["stderr"] == warm["stderr"]
            assert cold["exit_code"] == warm["exit_code"] == 0
            assert cold["repository_revision"] == warm["repository_revision"]
            _assert_git_revision(cold)
            _assert_git_revision(warm)
            capture_discarded = workload_name == "dual_stream"
            assert cold["output_truncated"] is capture_discarded
            assert warm["output_truncated"] is capture_discarded
            assert (cold.get("discarded_output_chars", 0) > 0) is capture_discarded
            assert cold.get("discarded_output_chars", 0) == warm.get("discarded_output_chars", 0)
            if workload_name == "cpu":
                assert cold["stdout"].startswith("CPU_DIGEST:")
            else:
                assert cold["stdout"].endswith("OUT_TAIL_SENTINEL")
                assert cold["stderr"].endswith("ERR_TAIL_SENTINEL")
            revisions.add(str(cold["repository_revision"]))
            output_parity = output_parity and (
                cold["stdout"] == warm["stdout"]
                and cold["stderr"] == warm["stderr"]
                and cold["exit_code"] == warm["exit_code"]
            )
            cold_hit = cold.get("cache_hit")
            repeat_hit = warm.get("cache_hit")
            cold_cache_hits.append(cold_hit if isinstance(cold_hit, bool) else None)
            repeat_cache_hits.append(repeat_hit if isinstance(repeat_hit, bool) else None)
            cold_phases.append(cold.get("phase_timings_ms", {}))
            repeat_phases.append(warm.get("phase_timings_ms", {}))

        report[workload_name] = _workload_metrics(
            cold_ms,
            repeat_ms,
            cold_cache_hits,
            repeat_cache_hits,
            cold_phases,
            repeat_phases,
            output_parity=output_parity,
            same_revision=len(revisions) == 1,
        )

    report["environment"] = {
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "max_output_chars": 4096,
        "cpu_sha256_iterations": 250000,
        "dual_stream_bytes_per_channel": 256 * 8192,
    }
    print("T15_WORKLOAD_PERFORMANCE " + json.dumps(report, sort_keys=True, separators=(",", ":")))
    assert report["cpu"]["cold_requests"] == report["dual_stream"]["cold_requests"] == 3
    assert report["cpu"]["repeat_requests"] == report["dual_stream"]["repeat_requests"] == 3
    assert report["cpu"]["same_revision"] is True
    assert report["dual_stream"]["same_revision"] is True
