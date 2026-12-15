"""Opt-in synthetic diagnostics for the isolated native desktop smoke Hub.

Import has no side effects. Opt into the complete setup with
isolated_hub(temp, health=True, requests=True, projects=True, evidence=evidence).
The context manager configures and seeds only the isolated temporary Hub.

All records and readable log sources belong to that temporary Hub state.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import re
import stat
from typing import Any
import uuid


_OBSERVABILITY_DISABLED = re.compile(
    r"(?m)^\[observability\]\r?\nenabled\s*=\s*false\s*$"
)
_PREPROCESSING_DISABLED = re.compile(
    r"(?m)^\[preprocessing\]\r?\nenabled\s*=\s*false\s*$"
)
_MODELS_HF_DOWNLOADS = re.compile(
    r"(?m)^\[models\]\r?\nallow_hf_downloads\s*=\s*false\s*$"
)
_SMOKE_MARKER = "DESKTOP-SMOKE-HEALTH-7F3A"


def enable_detailed_telemetry(config_text: str) -> str:
    """Enable full observability in the known isolated smoke config only."""
    if not isinstance(config_text, str):
        raise TypeError("config_text must be a string")
    updated, count = _OBSERVABILITY_DISABLED.subn(
        '[observability]\nenabled = true', config_text, count=1
    )
    if count != 1:
        raise ValueError("expected one disabled [observability] table")
    if re.search(r"(?m)^\[telemetry\]\s*$", updated):
        raise ValueError("isolated smoke config already has a [telemetry] table")
    return updated.rstrip() + '\n\n[telemetry]\nmode = "full"\n'


def enable_isolated_project_registration(config_text: str) -> str:
    """Allow explicit project registration under temp, with preprocessing paused."""
    if not isinstance(config_text, str):
        raise TypeError("config_text must be a string")
    updated, count = _PREPROCESSING_DISABLED.subn(
        '[preprocessing]\nenabled = true\n'
        'reject_temp_projects = false\nrequire_project_markers = false\n'
        'model = ""\ndraft_model = ""\nrefiner_model = ""\n'
        'cascade_enabled = false\ntask_context_warmup = false\n'
        'disable_llm_card_synthesis = true\n',
        config_text, count=1,
    )
    if count != 1:
        raise ValueError("expected one disabled [preprocessing] table")
    updated, model_count = _MODELS_HF_DOWNLOADS.subn(
        '[models]\nallow_hf_downloads = false\nbackground_code = ""',
        updated, count=1,
    )
    if model_count != 1:
        raise ValueError("expected one cache-only [models] table")
    return updated


def seed_health_diagnostics(app: Any, temporary_root: Path) -> dict[str, Any]:
    """Seed one temporary Hub state with readable logs and real telemetry errors.

    ``state_dir`` must be the ``state`` child of the isolated smoke temporary
    directory. Existing Hub output is preserved and appended only when it is a
    regular file; a new source is created exclusively.
    """
    telemetry = getattr(app, "telemetry", None)
    if telemetry is None or getattr(telemetry, "enabled", False) is not True:
        raise RuntimeError("isolated Hub telemetry must be enabled")
    if getattr(telemetry, "mode", "") != "full":
        raise RuntimeError("isolated Hub telemetry must use full mode")

    state = _require_isolated_state(app, temporary_root)
    logs = state / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    if logs.is_symlink() or not logs.is_dir():
        raise OSError("isolated smoke logs directory must be a regular directory")
    hub_log = logs / "hub.log"
    stderr_log = logs / "hub_stderr.log"
    timestamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]
    hub_record = (
        f"{timestamp} INFO local_ai_hub.desktop_smoke Health smoke source ready\n"
        f"{timestamp} INFO local_ai_hub.desktop_smoke Synthetic diagnostics are isolated\n"
    )
    stderr_record = (
        f"{timestamp} ERROR local_ai_hub.desktop_smoke {_SMOKE_MARKER} synthetic failure\n"
        "Traceback (most recent call last):\n"
        '  File "desktop_smoke_health.py", line 1, in synthetic_probe\n'
        "    raise ValueError('synthetic multiline diagnostic')\n"
        "ValueError: synthetic multiline diagnostic\n"
    )
    _append_temporary_log(hub_log, hub_record)
    _append_temporary_log(stderr_log, stderr_record)

    repeated = RuntimeError("synthetic repeated smoke diagnostic")
    repeated_fingerprints = [
        telemetry.record_error(
            "desktop_smoke", "health_probe", repeated,
            error_type_override="SmokeHealthError",
        )
        for _ in range(2)
    ]
    distinct_fingerprint = telemetry.record_error(
        "desktop_smoke_logs", "source_probe",
        ValueError("synthetic distinct smoke diagnostic"),
        error_type_override="SmokeLogError",
    )
    flush = getattr(telemetry, "flush", None)
    if callable(flush) and flush() is False:
        raise RuntimeError("isolated telemetry did not flush smoke diagnostics")
    if (not all(repeated_fingerprints) or not distinct_fingerprint
            or repeated_fingerprints[0] != repeated_fingerprints[1]
            or repeated_fingerprints[0] == distinct_fingerprint):
        raise RuntimeError("isolated telemetry rejected smoke diagnostics")

    return {
        "error_fingerprints": [*repeated_fingerprints, distinct_fingerprint],
        "log_sources": ["hub", "hub_stderr"],
        "marker": _SMOKE_MARKER,
        "state_dir": str(state),
    }


def seed_request_journey(app: Any, temporary_root: Path) -> dict[str, Any]:
    """Seed isolated telemetry, one failed request trace, and endpoint analytics.

    Writes directly to the real stores owned by the isolated app. No HTTP
    handler, inference provider, command, or other target operation is called.
    """
    state = _require_isolated_state(app, temporary_root)
    telemetry = getattr(app, "telemetry", None)
    endpoints = getattr(app, "endpoint_stats", None)
    traces = getattr(app, "debug_traces", None)
    if (getattr(telemetry, "enabled", False) is not True
            or getattr(telemetry, "mode", "") != "full"):
        raise RuntimeError("isolated Hub telemetry must use full mode")
    if getattr(endpoints, "enabled", False) is not True:
        raise RuntimeError("isolated endpoint analytics must be enabled")
    if getattr(traces, "enabled", False) is not True:
        raise RuntimeError("isolated request traces must be enabled")

    route = "/api/command"
    successful_id, failed_id, slow_id, control_id = (str(uuid.uuid4()) for _ in range(4))
    fast_ms, failed_ms, slow_ms, control_ms = 24.0, 318.0, 2400.0, 8.0
    trace_id = traces.start(
        kind="request", agent="desktop-smoke", action=route,
        source="desktop_smoke", request_id=failed_id,
        initial_event=("request_received", {"route": route, "request_id": failed_id}),
    )
    if not trace_id:
        raise RuntimeError("isolated Hub did not retain the synthetic request trace")
    if not traces.update(trace_id, request={"route": route, "input": "synthetic validation case"}):
        raise RuntimeError("isolated Hub did not retain the synthetic trace request")
    if not traces.event(trace_id, "response_rejected", {
        "status_code": 422,
        "error_code": "application_error",
        "message": "Synthetic request validation failed.",
    }):
        raise RuntimeError("isolated Hub did not retain the synthetic trace event")
    if not traces.finish(
        trace_id, state="failed",
        response={"status_code": 422, "error": "Synthetic request validation failed."},
        error="Synthetic request validation failed.",
    ):
        raise RuntimeError("isolated Hub did not finish the synthetic failed trace")

    entries = (
        (successful_id, route, True, 200, fast_ms, ""),
        (failed_id, route, False, 422, failed_ms, "RequestValidationError"),
        (slow_id, route, True, 200, slow_ms, ""),
        (control_id, "/api/status", True, 200, control_ms, ""),
    )
    for request_id, action, success, status_code, duration_ms, error_type in entries:
        telemetry.record_http(
            request_id=request_id, trace_id=trace_id if request_id == failed_id else "",
            agent="desktop-smoke", action=action, success=success,
            status_code=status_code, duration_ms=duration_ms,
            error_type=error_type, terminal=True, retryable=False,
        )
        endpoints.record_call(
            item_type="endpoint", item_name=action, duration_ms=duration_ms,
            success=success, event_id=request_id,
        )
    failure_fingerprint = telemetry.record_error(
        "http", route, ValueError("Synthetic request validation failed."),
        request_id=failed_id, agent="desktop-smoke",
        error_type_override="RequestValidationError",
        error_code_override="application_error", retryable=False,
    )
    if not failure_fingerprint:
        raise RuntimeError("isolated Hub did not retain the synthetic request failure")
    flush = getattr(telemetry, "flush", None)
    if callable(flush) and flush() is False:
        raise RuntimeError("isolated request telemetry did not flush")
    return {
        "request_ids": [successful_id, failed_id, slow_id, control_id],
        "route": route,
        "failed_request_id": failed_id,
        "failure_fingerprint": failure_fingerprint,
        "trace_id": trace_id,
        "expected": {
            "requests": [
                {"request_id": successful_id, "route": route, "status_code": 200, "success": True},
                {"request_id": failed_id, "route": route, "status_code": 422, "success": False, "trace_id": trace_id},
            ],
            "endpoint_analytics": {
                "slow_and_failing": {
                    "type": "endpoint", "name": route, "calls": 3,
                    "success_calls": 2, "fail_calls": 1,
                    "issues": ["failing", "slow"],
                },
                "fast_control": {
                    "type": "endpoint", "name": "/api/status", "calls": 1,
                    "success_calls": 1, "fail_calls": 0, "issues": [],
                },
            },
            "trace": {"trace_id": trace_id, "request_id": failed_id, "state": "failed"},
        },
        "state_dir": str(state),
    }


def _append_temporary_log(path: Path, content: str) -> None:
    """Append to an existing regular smoke log or create it exclusively."""
    flags = "a" if path.exists() else "x"
    if flags == "a":
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or path.is_symlink():
            raise OSError("isolated smoke log must be a regular file")
    with path.open(flags, encoding="utf-8", newline="") as stream:
        stream.write(content)


def seed_projects(app: Any, temporary_root: Path) -> dict[str, Any]:
    """Create and register ten tiny project roots under isolated temp state.

    Pause the real registry before registration. Roots, registry state and any
    queued metadata stay under the caller's isolated temporary directory.
    """
    state = _require_isolated_state(app, temporary_root)
    preprocessor = getattr(app, "preprocessor", None)
    if getattr(preprocessor, "enabled", False) is not True:
        raise RuntimeError("isolated project registry is disabled")
    projects_root = Path(temporary_root).resolve() / "projects"
    if projects_root.exists() or projects_root.is_symlink():
        raise FileExistsError("refusing to reuse a project smoke directory")
    projects_root.mkdir()
    specs = [
        ("alpha", "Shared"), ("beta", "Shared"),
        ("gamma", "Project 03"), ("delta", "Project 04"),
        ("epsilon", "Project 05"), ("zeta", "Project 06"),
        ("eta", "Project 07"), ("theta", "Project 08"),
        ("iota", "Project 09"), ("kappa", "Project 10"),
    ]
    projects: list[dict[str, Any]] = []
    for group, name in specs:
        project = projects_root / group / name
        project.mkdir(parents=True)
        with (project / "README.md").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(f"# {name}\n\nSynthetic smoke project {group}.\n")
        with (project / "notes.txt").open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(f"Group: {group}\nPurpose: isolated desktop smoke fixture\n")
        resolved = project.resolve(strict=True)
        if not resolved.is_relative_to(projects_root.resolve(strict=True)):
            raise ValueError("synthetic project escaped the isolated temp root")
        projects.append({"group": group, "name": name, "root": str(resolved)})

    pause = preprocessor.pause(source="manual")
    if isinstance(pause, dict) and pause.get("success") is False:
        raise RuntimeError("could not pause isolated project preprocessing")
    registrations = []
    for project in projects:
        result = preprocessor.register(project["root"], source="desktop-smoke")
        if not isinstance(result, dict) or result.get("success") is False:
            raise RuntimeError(f"isolated project registration failed: {project['name']}")
        registrations.append(result)

    return {
        "projects": projects,
        "registrations": registrations,
        "count": len(projects),
        "expected": {
            "count": 10,
            "same_name": "Shared",
            "same_name_roots": [projects[0]["root"], projects[1]["root"]],
            "same_name_groups": ["alpha", "beta"],
            "registered": True,
            "preprocessing_paused": True,
            "model_loading": False,
        },
        "state_dir": str(state),
    }


def activity_fixture_events() -> list[dict[str, Any]]:
    """Return 110 explicitly numbered in-memory live events; no Hub calls."""
    events: list[dict[str, Any]] = []
    for number in range(1, 109):
        events.append({
            "event_type": "system",
            "action": f"desktop-smoke-activity-{number:03d}",
            "agent": "desktop-smoke",
            "success": True,
            "duration_ms": float(number),
        })
    events.extend((
        {
            "event_type": "http", "action": "/api/reason",
            "agent": "desktop-smoke", "request_id": "10000000-0000-4000-8000-000000000109",
            "success": True, "status_code": 200, "duration_ms": 109.0,
        },
        {
            "event_type": "http", "action": "/api/reason",
            "agent": "desktop-smoke", "request_id": "10000000-0000-4000-8000-000000000110",
            "success": False, "status_code": 422, "error_type": "SyntheticValidationError",
            "duration_ms": 110.0,
        },
    ))
    return events


def seed_activity_fixture(app: Any, temporary_root: Path) -> dict[str, Any]:
    """Emit numbered activity only through the isolated telemetry live buffer."""
    state = _require_isolated_state(app, temporary_root)
    telemetry = getattr(app, "telemetry", None)
    record_live = getattr(telemetry, "record_live", None)
    live = getattr(telemetry, "live", None)
    if (getattr(telemetry, "enabled", False) is not True
            or getattr(telemetry, "mode", "") != "full"
            or not callable(record_live) or not callable(live)):
        raise RuntimeError("isolated Hub must expose full telemetry live recording")

    before = live(after=0, limit=1, compact=False)
    start_cursor = int(before.get("cursor", 0))
    expected_events = activity_fixture_events()
    for event in expected_events:
        record_live(kind="desktop_smoke_activity_fixture", **event)
    page = live(after=start_cursor, limit=200, compact=False)
    generated_actions = {
        event["action"] for event in expected_events
        if event["action"].startswith("desktop-smoke-activity-")
    }
    generated_ids = {
        "10000000-0000-4000-8000-000000000109",
        "10000000-0000-4000-8000-000000000110",
    }
    retained = [
        event for event in page.get("events", [])
        if event.get("action") in generated_actions or event.get("request_id") in generated_ids
    ]
    if len(retained) != len(expected_events):
        raise RuntimeError("isolated live buffer did not retain all synthetic activity events")
    pairs = [event for event in retained if event.get("request_id") in generated_ids]
    if len(pairs) != 2 or pairs[0].get("action") != pairs[1].get("action"):
        raise RuntimeError("isolated live buffer did not retain the similar request pair")
    return {
        "synthetic": True,
        "provenance": "synthetic in-memory telemetry events; no request or inference executed",
        "state_dir": str(state),
        "count": len(retained),
        "start_cursor": start_cursor,
        "first_seq": min(int(event["seq"]) for event in retained),
        "last_seq": max(int(event["seq"]) for event in retained),
        "numbered_actions": sorted(generated_actions),
        "similar_requests": [
            {key: event.get(key) for key in ("seq", "request_id", "action", "status_code", "success")}
            for event in pairs
        ],
        "page_requests": [],
    }


def _require_isolated_state(app: Any, temporary_root: Path) -> Path:
    root = Path(temporary_root).resolve()
    state = root / "state"
    if not state.is_dir() or state.is_symlink():
        raise ValueError("smoke data requires the isolated temporary state directory")
    config = getattr(app, "config", {})
    configured_state = (config.get("server", {}) if isinstance(config, dict) else {}).get("state_dir")
    if not configured_state or Path(configured_state).resolve() != state:
        raise ValueError("Hub state directory does not match the isolated temporary root")
    return state
