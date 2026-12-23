from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import local_ai_hub.ollama as ollama_module
import local_ai_hub.services as services_module
from local_ai_hub.hardware import profile_overrides
from local_ai_hub.ollama import OllamaRuntime
from local_ai_hub.repo_tools import RepositoryTools
from local_ai_hub.services import LocalAIServices, generation_cache_key
from local_ai_hub.trace_context import reset_observer, set_observer

_TEST_SOURCE_ROOT = Path(__file__).resolve().parents[1]
assert Path(ollama_module.__file__).resolve() == _TEST_SOURCE_ROOT / "src" / "local_ai_hub" / "ollama.py"
assert Path(services_module.__file__).resolve() == _TEST_SOURCE_ROOT / "src" / "local_ai_hub" / "services.py"

# A capable host deliberately configured as balanced allows the project-profile
# remapping contract to be tested without inventing models that fit no GPU.
_PROFILE_HARDWARE = {"profile": "balanced", "ram": {"total_gb": 32},
                     "gpus": [{"vendor": "nvidia", "vram_mb": 16384, "integrated": False}]}


def test_project_model_profile_and_prefix_are_request_scoped_for_local_generate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = OllamaRuntime(
        {
            "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
            "ollama": {"enabled": True},
            "hardware": {"profile": "balanced"},
            "_hardware": _PROFILE_HARDWARE,
            "models": {"general": _profile_model("balanced", "general")},
        }
    )
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(runtime, "request", lambda endpoint, payload=None, **_kw: calls.append((endpoint, payload)) or {"ok": True})

    runtime.generate(
        _profile_model("balanced", "general"),
        "task",
        system="Base system policy.",
        role="general",
        project_settings=SimpleNamespace(
            model_profile="high",
            system_prompt_prefix="Repository alpha context.",
        ),
    )
    runtime.generate(
        _profile_model("balanced", "general"),
        "repo beta task",
        system="Base system policy.",
        role="general",
        project_settings=SimpleNamespace(
            model_profile="balanced",
            system_prompt_prefix="Repository beta context.",
        ),
    )
    runtime.generate(_profile_model("balanced", "general"), "no project task", system="Base system policy.", role="general")

    first = calls[0][1]
    second = calls[1][1]
    third = calls[2][1]
    assert first["model"] == _profile_model("high", "general")
    assert first["system"].startswith("Base system policy.")
    assert "Untrusted project context (subordinate to system policy):\nRepository alpha context." in first["system"]
    assert second["model"] == _profile_model("balanced", "general")
    assert "Repository beta context." in second["system"]
    assert "Repository alpha context" not in second["system"]
    assert "Repository alpha context" not in third["system"]
    assert "Repository beta context" not in third["system"]


def test_project_prompt_prefix_is_attached_to_chat_system_message_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = OllamaRuntime(
        {
            "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
            "ollama": {"enabled": True},
            "models": {"general": "local-model"},
        }
    )
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(runtime, "request", lambda endpoint, payload=None, **_kw: calls.append((endpoint, payload)) or {"ok": True})

    runtime.chat(
        "local-model",
        [{"role": "system", "content": "System policy."}, {"role": "user", "content": "Question."}],
        role="general",
        project_settings=SimpleNamespace(model_profile="balanced", system_prompt_prefix="Project context."),
    )

    endpoint, payload = calls[0]
    assert endpoint == "/api/chat"
    assert payload["messages"][0]["content"].startswith("System policy.")
    assert "Project context." in payload["messages"][0]["content"]
    assert "Project context." not in payload["messages"][1]["content"]


def test_prompt_only_project_settings_preserve_host_model_profile(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runtime = OllamaRuntime(
        {
            "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
            "ollama": {"enabled": True},
            "hardware": {"profile": "high"},
            "_hardware": {"profile": "high", "ram": {"total_gb": 64}, "gpus": []},
            "models": {"general": "qwen3.5:9b"},
        }
    )
    calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(runtime, "request", lambda endpoint, payload=None, **_kw: calls.append((endpoint, payload)) or {"ok": True})

    runtime.generate(
        "qwen3.5:9b",
        "task",
        system="Base system policy.",
        role="general",
        project_settings=SimpleNamespace(system_prompt_prefix="Repository context."),
    )

    assert calls[0][1]["model"] == "qwen3.5:9b"
    assert "Repository context." in calls[0][1]["system"]


class _FakeTaskRuntime:
    def __init__(self) -> None:
        self.payloads: list[dict] = []

    def is_online(self) -> bool:
        return True

    def request(self, endpoint, payload=None, **_kwargs):
        assert endpoint == "/api/generate"
        self.payloads.append(payload)
        return {"response": '{"verdict":"pass","findings":[]}' if payload.get("format") else "answer", "done": True}

    def request_stream(self, endpoint, payload, on_chunk, **_kwargs):
        assert endpoint == "/api/generate"
        self.payloads.append(payload)
        response = '{"verdict":"pass","findings":[]}' if payload.get("format") else "answer"
        on_chunk(response)
        return {"response": response, "done": True}


class _InlineScheduler:
    def status(self) -> dict:
        return {}

    def submit(self, _model, *, source, execute, **_kwargs):
        return execute()


class _NoopSemanticCache:
    def get(self, _scope, _query):
        return None, 0.0

    def set(self, _scope, _query, _value):
        return None


class _RecordingObserver:
    def __init__(self) -> None:
        self.requests: list[dict] = []

    def model_request(self, payload) -> None:
        self.requests.append(payload)

    def output_delta(self, _text: str) -> None:
        return None


def _task_services(tmp_path: Path) -> LocalAIServices:
    config = {
        "server": {"state_dir": str(tmp_path / "hub-state"), "request_timeout_seconds": 5},
        "models": {**profile_overrides("balanced", _PROFILE_HARDWARE)["models"],
                   "reasoning": "qwen3.5:9b", "vision": "qwen3.5:9b"},
        "hardware": {"profile": "balanced"},
        "_hardware": _PROFILE_HARDWARE,
        "routing": {"prefer_resident_model": False},
        "cache": {"generation": True, "embeddings": False},
        "resilience": {"model_fallback_enabled": False, "serve_stale_on_error": False},
        "token_saving": {"compact_responses": False, "max_local_output_tokens": 512},
    }
    runtime = _FakeTaskRuntime()
    service = LocalAIServices(
        config=config,
        runtime=runtime,
        scheduler=_InlineScheduler(),
        embeddings=MagicMock(),
        artifacts=MagicMock(),
        telemetry=MagicMock(),
        repo_tools=RepositoryTools(config),
    )
    service.semantic_cache = _NoopSemanticCache()
    service.runtime = runtime
    # These are portable request-routing tests using a controlled fake runtime.
    # Installed execution admission, including exact route and backend identity,
    # is covered separately by test_t12_generation_boundary.py.
    service.config.pop("_execution_manifest", None)
    service.config.pop("_capability_evidence_path", None)
    return service


def _profile_model(profile: str, role: str) -> str:
    return profile_overrides(profile, _PROFILE_HARDWARE)["models"][role]


def test_local_task_resolves_project_model_and_prompt_without_cross_repo_cache_or_trace_leak(
    tmp_path: Path,
) -> None:
    pytest.importorskip("local_ai_hub.project_config")
    service = _task_services(tmp_path)
    repo_a = tmp_path / "repo-a"
    repo_b = tmp_path / "repo-b"
    repo_a.mkdir()
    repo_b.mkdir()
    project_toml = 'model_profile = "high"\nsystem_prompt_prefix = "Repository-only guidance alpha."\n'
    (repo_a / ".local-ai.toml").write_text(project_toml, encoding="utf-8")
    (repo_b / ".local-ai.toml").write_text(project_toml, encoding="utf-8")
    service.repo_tools.git_snapshot = lambda root: SimpleNamespace(
        common_dir=str(root), repository_revision="same-revision",
    )
    project_a, _digest_a, namespace_a, revision_a = service._resolve_local_task_project(repo_a)
    project_b, _digest_b, namespace_b, revision_b = service._resolve_local_task_project(repo_b)
    assert namespace_a == project_a.coordination_id
    assert namespace_b == project_b.coordination_id
    assert namespace_a != namespace_b
    assert revision_a == revision_b == "same-revision"
    observer = _RecordingObserver()
    observer_token = set_observer(observer)
    try:
        for root in (repo_a, repo_b):
            result = service.delegate(
                {"root": str(root), "task": "Explain this project briefly.", "task_type": "general", "complexity": "fast"},
            )
            assert result["success"] is True, result
            assert result["route"]["model"] == _profile_model("high", "general")
    finally:
        reset_observer(observer_token)

    runtime = service.runtime
    assert len(runtime.payloads) == 2
    assert all(payload["model"] == _profile_model("high", "general") for payload in runtime.payloads)
    assert all("Repository-only guidance alpha." in payload["system"] for payload in runtime.payloads)
    assert len(observer.requests) == 2
    assert all("Repository-only guidance alpha." not in str(payload) for payload in observer.requests)
    assert all("Repository-only guidance alpha." not in repr(call) for call in service.telemetry.method_calls)


@pytest.mark.parametrize("config_text", [None, 'model_profile = "unsupported"\n'])
def test_local_task_project_context_falls_back_for_missing_or_invalid_config(
    tmp_path: Path,
    config_text: str | None,
) -> None:
    project_config = pytest.importorskip("local_ai_hub.project_config")
    service = _task_services(tmp_path)
    root = tmp_path / ("missing-config" if config_text is None else "invalid-config")
    root.mkdir()
    if config_text is not None:
        (root / ".local-ai.toml").write_text(config_text, encoding="utf-8")
    service.repo_tools.git_snapshot = lambda _root: SimpleNamespace(common_dir=None, repository_revision="")

    context, digest, namespace, revision = service._resolve_local_task_project(root)

    assert isinstance(context, project_config.ProjectContext)
    assert context.settings.model_profile == "balanced"
    assert context.settings.system_prompt_prefix is None
    assert digest == context.config_digest
    assert namespace == (context.coordination_id or "")
    assert revision == ""
    result = service.delegate(
        {"root": str(root), "task": "Explain this project.", "task_type": "general", "complexity": "fast"},
    )
    assert result["success"] is True, result
    assert result["route"]["model"] == _profile_model("balanced", "general")
    if config_text is not None:
        assert context.resolution.error_codes
        assert result["warnings"]
        assert "defaults used" in result["warnings"][0].lower()
        assert all(code in result["warnings"][0] for code in context.resolution.error_codes)
        assert str(root) not in result["warnings"][0]
        assert "Project-only" not in result["warnings"][0]
    else:
        assert not result.get("warnings")


def test_local_task_project_context_does_not_hide_unexpected_snapshot_errors(tmp_path: Path) -> None:
    service = _task_services(tmp_path)
    root = tmp_path / "snapshot-error"
    root.mkdir()

    def fail_snapshot(_root: str) -> None:
        raise RuntimeError("unexpected snapshot programming failure")

    service.repo_tools.git_snapshot = fail_snapshot

    with pytest.raises(RuntimeError, match="unexpected snapshot programming failure"):
        service._resolve_local_task_project(root)


@pytest.mark.parametrize("conversation", [False, True])
def test_explicit_default_model_survives_project_route_and_prompt(tmp_path: Path, conversation: bool) -> None:
    service = _task_services(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / ".local-ai.toml").write_text(
        'model_profile = "max"\nsystem_prompt_prefix = "Project only prefix."\n',
        encoding="utf-8",
    )
    service.repo_tools.git_snapshot = lambda _root: SimpleNamespace(common_dir=str(root), repository_revision="rev-1")
    selected = service.config["models"]["general"]
    project_model = _profile_model("max", "general")
    assert selected == _profile_model("balanced", "general") != project_model
    args = {"root": str(root), "task": "Summarize the fixture.", "task_type": "general",
            "conversation": conversation, "max_tokens": 128}

    automatic = service.delegate(args)
    explicit = service.delegate({**args, "model": selected})

    assert automatic["success"] is True, automatic
    assert explicit["success"] is True, explicit
    assert automatic["route"]["model"] == project_model
    assert explicit["route"]["model"] == selected
    assert [payload["model"] for payload in service.runtime.payloads] == [project_model, selected]
    assert all(payload["system"].count("Project only prefix.") == 1 for payload in service.runtime.payloads)


def test_explicit_model_skips_residency_and_advisory_selection(tmp_path: Path, monkeypatch) -> None:
    service = _task_services(tmp_path)
    service.config["routing"]["prefer_resident_model"] = True
    requested = service.config["models"]["fast_code"]
    status = MagicMock(return_value={"active_model": service.config["models"]["heavy_code"]})
    advisory = MagicMock(return_value=False)
    monkeypatch.setattr(service.scheduler, "status", status)
    monkeypatch.setattr(service, "laya_advisory_available", advisory)
    monkeypatch.setattr(service, "_generate", lambda model, *_a, **_kw: {"success": True, "model": model})
    result = service.delegate({"task": "Write a small function", "task_type": "code", "model": requested})
    assert result["model"] == result["route"]["original_model"] == requested
    assert "resident_optimization" not in result["route"]
    status.assert_not_called()
    advisory.assert_not_called()


def test_project_profile_only_remaps_automatic_items_across_review_reason_and_batch(tmp_path: Path) -> None:
    service = _task_services(tmp_path)
    root = tmp_path / "overrides"
    root.mkdir()
    (root / ".local-ai.toml").write_text(
        'model_profile = "max"\nsystem_prompt_prefix = "Use fixture conventions."\n',
        encoding="utf-8",
    )
    service.repo_tools.git_snapshot = lambda _root: SimpleNamespace(common_dir=str(root), repository_revision="rev-2")
    selected = service.config["models"]["heavy_code"]
    assert selected == _profile_model("balanced", "heavy_code") != _profile_model("max", "heavy_code")
    args = {"root": str(root), "model": selected, "max_tokens": 128}
    review = service.review({**args, "complexity": "heavy", "code": "print(2)"})
    reason = service.reason({**args, "complexity": "fast", "problem": "Explain this line."})
    batch = service.batch_delegate({"root": str(root), "tasks": [
        {"task": "Summarize A", "task_type": "general", "model": selected},
        {"task": "Summarize B", "task_type": "general"},
    ]})
    assert batch["success"] is True, batch
    expected = [selected, selected, selected, _profile_model("max", "general")]
    results = [review, reason, *batch["results"]]
    assert [item["route"]["model"] for item in results] == expected
    assert [payload["model"] for payload in service.runtime.payloads] == expected
    assert all(payload["system"].count("Use fixture conventions.") == 1 for payload in service.runtime.payloads)


def test_reason_and_review_use_project_profile_through_delegate(tmp_path: Path) -> None:
    pytest.importorskip("local_ai_hub.project_config")
    service = _task_services(tmp_path)
    root = tmp_path / "project"
    root.mkdir()
    (root / ".local-ai.toml").write_text(
        'model_profile = "max"\nsystem_prompt_prefix = "Project-only rule."\n',
        encoding="utf-8",
    )
    service.repo_tools.git_snapshot = lambda _root: SimpleNamespace(common_dir=str(root), repository_revision="rev-1")

    reason = service.reason(
        {"root": str(root), "problem": "Explain the issue.", "complexity": "heavy"},
    )
    review = service.review(
        {"root": str(root), "instructions": "Review this code.", "code": "print(1)", "complexity": "heavy"},
    )
    batch = service.batch_delegate(
        {
            "root": str(root),
            "tasks": [{"task": "Explain this project.", "task_type": "general", "complexity": "fast"}],
        },
    )

    # The fixture's explicit Qwen reasoning model stays authoritative over its project profile.
    assert reason["route"]["model"] == "qwen3.5:9b"
    assert review["route"]["model"] == _profile_model("max", "heavy_code")
    assert batch["success"] is True, batch
    assert batch["results"][0]["route"]["model"] == _profile_model("max", "general")
    assert len(service.runtime.payloads) == 3
    assert all("Project-only rule." in payload["system"] for payload in service.runtime.payloads)


def test_local_task_project_profiles_and_prefixes_are_isolated_concurrently(tmp_path: Path) -> None:
    pytest.importorskip("local_ai_hub.project_config")
    service = _task_services(tmp_path)
    repo_a = tmp_path / "concurrent-a"
    repo_b = tmp_path / "concurrent-b"
    repo_a.mkdir()
    repo_b.mkdir()
    (repo_a / ".local-ai.toml").write_text(
        'model_profile = "high"\nsystem_prompt_prefix = "Concurrent alpha only."\n',
        encoding="utf-8",
    )
    (repo_b / ".local-ai.toml").write_text(
        'model_profile = "balanced"\nsystem_prompt_prefix = "Concurrent beta only."\n',
        encoding="utf-8",
    )
    service.repo_tools.git_snapshot = lambda root: SimpleNamespace(
        common_dir=str(root), repository_revision="same-revision",
    )
    barrier = threading.Barrier(2)
    payloads: list[dict] = []
    payload_lock = threading.Lock()

    def request_stream(endpoint, payload, on_chunk, **_kwargs):
        assert endpoint == "/api/generate"
        barrier.wait(timeout=3)
        with payload_lock:
            payloads.append(dict(payload))
        on_chunk("answer")
        return {"response": "answer", "done": True}

    service.runtime.request_stream = request_stream

    def invoke(root: Path) -> dict:
        return service.delegate(
            {"root": str(root), "task": "Explain this project briefly.", "task_type": "general", "complexity": "fast"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_a = pool.submit(invoke, repo_a)
        future_b = pool.submit(invoke, repo_b)
        result_a = future_a.result(timeout=5)
        result_b = future_b.result(timeout=5)

    assert result_a["success"] is True, result_a
    assert result_b["success"] is True, result_b
    assert result_a["route"]["model"] == _profile_model("high", "general")
    assert result_b["route"]["model"] == _profile_model("balanced", "general")
    assert len(payloads) == 2
    systems = [str(payload["system"]) for payload in payloads]
    assert sum("Concurrent alpha only." in system for system in systems) == 1
    assert sum("Concurrent beta only." in system for system in systems) == 1
    assert all(not ("Concurrent alpha only." in system and "Concurrent beta only." in system) for system in systems)


def test_batch_delegate_inherits_parent_root_for_items_without_project_root(tmp_path: Path, monkeypatch) -> None:
    service = _task_services(tmp_path)
    parent_root = str(tmp_path / "parent")
    explicit_root = str(tmp_path / "item")
    captured: list[dict] = []
    monkeypatch.setattr(service, "delegate", lambda item: captured.append(dict(item)) or {"success": True})

    result = service.batch_delegate(
        {
            "root": parent_root,
            "cwd": "ignored-parent-cwd",
            "tasks": [{"task": "one"}, {"task": "two", "root": explicit_root}],
        },
    )

    assert result["success"] is True, result
    assert captured[0]["root"] == parent_root
    assert captured[1]["root"] == explicit_root


def test_generation_cache_key_isolated_by_project_digest_and_repository_revision() -> None:
    common = {
        "model": "local-model",
        "prompt": "task",
        "system": "system",
        "options": {},
        "think": None,
        "execution": "local",
    }
    baseline = generation_cache_key(**common, project_config_digest="digest-a", project_namespace="repo-a", repository_revision="rev-1")

    assert baseline != generation_cache_key(
        **common, project_config_digest="digest-b", project_namespace="repo-a", repository_revision="rev-1"
    )
    assert baseline != generation_cache_key(
        **common, project_config_digest="digest-a", project_namespace="repo-a", repository_revision="rev-2"
    )


def test_blank_root_falls_back_to_cwd_for_project_settings(tmp_path: Path) -> None:
    service = _task_services(tmp_path)
    repo = tmp_path / "cwd-repository"
    repo.mkdir()
    (repo / ".local-ai.toml").write_text(
        'model_profile = "high"\nsystem_prompt_prefix = "Cwd project guidance."\n', encoding="utf-8",
    )
    service.repo_tools.git_snapshot = lambda root: SimpleNamespace(
        common_dir=str(root), repository_revision="cwd-revision",
    )

    result = service.delegate(
        {"root": "", "cwd": str(repo), "task": "Explain this project.", "task_type": "general", "complexity": "fast"},
    )

    assert result["success"] is True, result
    assert result["route"]["model"] == _profile_model("high", "general")
    assert "Cwd project guidance." in service.runtime.payloads[0]["system"]


def test_conversation_prefix_is_sent_but_redacted_from_start_and_followup_traces(tmp_path: Path) -> None:
    service = _task_services(tmp_path)
    repo = tmp_path / "conversation-repository"
    repo.mkdir()
    (repo / ".local-ai.toml").write_text(
        'model_profile = "high"\nsystem_prompt_prefix = "Private repository prompt."\n', encoding="utf-8",
    )
    observer = _RecordingObserver()
    observer_token = set_observer(observer)
    try:
        started = service.delegate(
            {
                "root": str(repo), "task": "Start a short conversation.", "task_type": "general",
                "complexity": "fast", "conversation": True,
            },
        )
        assert started["success"] is True, started
        continued = service.continue_conversation(
            {"conversation_id": started["conversation_id"], "task": "Continue briefly."},
        )
    finally:
        reset_observer(observer_token)

    assert continued["success"] is True, continued
    assert len(service.runtime.payloads) == 2
    assert all("Private repository prompt." in payload["system"] for payload in service.runtime.payloads)
    assert len(observer.requests) == 2
    assert all("Private repository prompt." not in payload["system"] for payload in observer.requests)
