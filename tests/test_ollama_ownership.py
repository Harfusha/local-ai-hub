from __future__ import annotations

import os
from pathlib import Path

import pytest


@pytest.mark.parametrize("initial_online", [True, False])
def test_ensure_running_borrows_online_or_starts_owned_ollama(tmp_path: Path, monkeypatch, initial_online: bool):
    import local_ai_hub.ollama as module
    from local_ai_hub.ollama import OllamaRuntime

    runtime = OllamaRuntime({
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "headless": {"autostart_ollama": True, "manage_ollama": True},
        "ollama": {"enabled": True},
    })
    state = {"online": initial_online, "spawns": 0}
    monkeypatch.setattr(runtime, "is_online", lambda: state["online"])
    monkeypatch.setattr(runtime, "_startup_online", lambda **_kwargs: state["online"])
    monkeypatch.setattr(module, "terminate_tree", lambda *_a, **_k: pytest.fail("foreign endpoint cannot authorize takeover"))

    class Proc:
        pid = 9002

        def poll(self):
            return None

    def popen(*_args, **kwargs):
        state["spawns"] += 1
        state["online"] = True
        return Proc()

    owner = {"pid": 9002, "executable": "ollama", "creation_identity": 123,
             "creation_identity_type": "test", "state_dir": str(tmp_path), "role": "ollama"}
    monkeypatch.setattr(module, "popen_managed", popen)
    monkeypatch.setattr(module, "process_owner_record", lambda *_a: dict(owner))
    monkeypatch.setattr(module, "set_process_priority", lambda *_a: True)
    assert runtime.ensure_running() is True
    assert state["spawns"] == (0 if initial_online else 1)
    assert runtime.managed_owner_path.exists() is (not initial_online)
    assert runtime.managed_pid_path.exists() is (not initial_online)


def test_ensure_running_preserves_external_ollama_when_management_disabled(tmp_path: Path, monkeypatch):
    import local_ai_hub.ollama as ollama_module
    from local_ai_hub.ollama import OllamaRuntime

    runtime = OllamaRuntime(
        {
            "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
            "headless": {"autostart_ollama": True, "manage_ollama": False},
            "llama_cpp": {"fallback_to_ollama": True},
            "ollama": {"enabled": True},
        }
    )
    monkeypatch.setattr(runtime, "is_online", lambda: True)
    monkeypatch.setattr(runtime, "_startup_online", lambda **_kwargs: True)
    monkeypatch.setattr(ollama_module, "find_listening_pid", lambda _port: 9001, raising=False)
    monkeypatch.setattr(ollama_module, "process_executable", lambda _pid: r"C:\Ollama\ollama.exe", raising=False)
    monkeypatch.setattr(
        ollama_module,
        "terminate_tree",
        lambda *_args, **_kwargs: pytest.fail("user-managed Ollama must not be terminated"),
    )

    assert runtime.ensure_running() is True


def test_failed_start_cleanup_attempts_owned_tree_without_reaping_exited_posix_leader(tmp_path: Path, monkeypatch):
    import local_ai_hub.ollama as module
    from local_ai_hub.ollama import OllamaRuntime

    runtime = OllamaRuntime({
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "ollama": {"enabled": True},
    })
    owner = {"pid": 9004, "creation_identity": "synthetic", "role": "ollama"}
    runtime._managed_owner = owner
    calls = []

    class Proc:
        pid = 9004
        returncode = None

        def __init__(self):
            self.poll_calls = 0

        def poll(self):
            self.poll_calls += 1
            return 1

        def wait(self, timeout=None):
            calls.append(("wait", timeout))
            return 1

        def kill(self):
            calls.append(("kill",))

    proc = Proc()
    runtime._managed_process = proc
    monkeypatch.setattr(module, "os", type("OS", (), {"name": "posix"})())
    monkeypatch.setattr(
        module, "terminate_tree",
        lambda pid, **kwargs: calls.append(("terminate_tree", pid, kwargs.get("process_handle"))) or True,
    )
    monkeypatch.setattr(runtime, "_remove_managed_markers", lambda _owner: True)

    assert runtime._cleanup_failed_start(proc) is True
    assert calls[0] == ("terminate_tree", 9004, proc)
    assert proc.poll_calls == 0
    assert runtime._managed_process is None
    assert runtime._managed_owner is None


def test_ensure_running_observes_early_exit_without_reaping_before_tree_cleanup(tmp_path: Path, monkeypatch):
    import local_ai_hub.ollama as module
    from local_ai_hub.ollama import OllamaRuntime

    runtime = OllamaRuntime({
        "server": {"state_dir": str(tmp_path), "ollama_url": "http://127.0.0.1:11434"},
        "headless": {"autostart_ollama": True, "manage_ollama": True},
        "ollama": {"enabled": True, "startup_timeout_seconds": 1.0},
    })
    monkeypatch.setattr(runtime.llama_cpp, "is_online", lambda: False)
    monkeypatch.setattr(runtime, "is_online", lambda: False)
    monkeypatch.setattr(runtime, "_startup_online", lambda **_kwargs: False)
    monkeypatch.setattr(module, "find_listening_pid", lambda _port: None, raising=False)
    calls = []

    class Proc:
        pid = 9005
        returncode = None

        def __init__(self):
            self.poll_calls = 0

        def poll(self):
            self.poll_calls += 1
            return None

        def wait(self, timeout=None):
            calls.append(("wait", timeout))
            return 1

        def kill(self):
            calls.append(("kill",))

    proc = Proc()
    owner = {"pid": proc.pid, "executable": "fixture", "creation_identity": "synthetic",
             "creation_identity_type": "fixture", "state_dir": str(tmp_path), "role": "ollama"}
    monkeypatch.setattr(module, "popen_managed", lambda *_args, **_kwargs: proc)
    monkeypatch.setattr(module, "process_owner_record", lambda *_args, **_kwargs: dict(owner))
    monkeypatch.setattr(module, "set_process_priority", lambda *_args: True)
    monkeypatch.setattr(
        module, "process_exited_without_reaping",
        lambda process, **_kwargs: calls.append(("observe", process)) or True,
    )
    monkeypatch.setattr(
        module, "terminate_tree",
        lambda pid, **kwargs: calls.append(("terminate_tree", pid, kwargs.get("process_handle"))) or True,
    )
    monkeypatch.setattr(runtime, "_remove_managed_markers", lambda _owner: True)

    assert runtime.ensure_running() is False
    assert calls[0] == ("observe", proc)
    assert calls[1] == ("terminate_tree", proc.pid, proc)
    assert proc.poll_calls == 0


@pytest.mark.parametrize("short_deadline", [False, True])
def test_ensure_running_cleans_process_when_startup_never_becomes_healthy(tmp_path: Path, monkeypatch, short_deadline):
    import local_ai_hub.ollama as ollama_module
    from local_ai_hub.ollama import OllamaRuntime

    runtime = OllamaRuntime(
        {
            "server": {
                "state_dir": str(tmp_path),
                "ollama_url": "http://127.0.0.1:11434",
                "request_timeout_seconds": 0.01,
            },
            "headless": {"autostart_ollama": True, "manage_ollama": True},
            "llama_cpp": {"fallback_to_ollama": True},
            "ollama": {"enabled": True, "startup_timeout_seconds": 10.0 if short_deadline else 1.0},
        }
    )
    monkeypatch.setattr(runtime.llama_cpp, "is_online", lambda: False)
    monkeypatch.setattr(runtime, "is_online", lambda: False)
    monkeypatch.setattr(runtime, "_startup_online", lambda **_kwargs: False)
    monkeypatch.setattr(ollama_module, "find_listening_pid", lambda _port: None, raising=False)

    terminated: list[int] = []
    monkeypatch.setattr(
        ollama_module,
        "terminate_tree",
        lambda pid, grace_seconds=5.0, process_handle=None: terminated.append(pid) or True,
    )

    class Proc:
        pid = 9003

        def __init__(self) -> None:
            self.waited = False
            self.poll_calls = 0

        def poll(self):
            self.poll_calls += 1
            return None

        def wait(self, timeout=None):
            self.waited = True
            return 1

        def kill(self):
            return None

    proc = Proc()
    monkeypatch.setattr(ollama_module, "popen_managed", lambda *_args, **_kwargs: proc)
    monkeypatch.setattr(ollama_module, "process_owner_record", lambda pid, state, role: {
        "pid": pid, "executable": "test-ollama", "creation_identity": 321,
        "creation_identity_type": "test-spawn", "state_dir": str(state), "role": role,
    })
    monkeypatch.setattr(ollama_module, "set_process_priority", lambda *_args: True)

    import time
    started = time.monotonic()
    deadline = started + 0.25 if short_deadline else None
    assert runtime.ensure_running(deadline=deadline) is False
    if short_deadline:
        assert time.monotonic() - started < 5.0
    assert terminated == [9003]
    assert proc.waited is True
    if os.name == "posix":
        assert proc.poll_calls == 0
    else:
        assert proc.poll_calls > 0
    assert not runtime.managed_pid_path.exists()
    assert not runtime.managed_owner_path.exists()


def test_generated_agent_instructions_define_ollama_ownership():
    from local_ai_hub.generator import generate_skill_markdown

    generated = generate_skill_markdown({"ollama": {"enabled": True}, "headless": {"manage_ollama": True}})

    assert "Never run `ollama serve`" in generated
    assert "headless.manage_ollama = false" in generated
def test_gaming_unload_covers_every_loaded_ollama_model():
    from types import SimpleNamespace

    from local_ai_hub.ollama import OllamaRuntime

    runtime = OllamaRuntime.__new__(OllamaRuntime)
    runtime.config = {"ollama": {"enabled": True}, "models": {"chat": "configured:7b"}}
    runtime.llama_cpp = SimpleNamespace()
    runtime._invalidate_loaded_cache = lambda: None
    unloads = []

    def request(endpoint, payload=None, *, timeout=None, deadline=None, should_stop=None):
        if endpoint == "/api/ps":
            return {"models": [] if unloads else [{"name": "configured:7b"}, {"name": "", "model": "runtime-only:9b"}]}
        unloads.append(payload["model"])
        return {"done_reason": "unload"}

    runtime.request = request

    result = runtime.unload_configured_models()

    assert result["success"] is True
    assert unloads == ["configured:7b", "runtime-only:9b"]


def test_startup_probe_is_fresh_and_carries_deadline(tmp_path):
    import time
    from local_ai_hub.ollama import OllamaRuntime

    runtime = object.__new__(OllamaRuntime)
    runtime._meta_cache = {"online": True}
    runtime._meta_cache_at = {"online": time.monotonic()}
    calls = []

    def request(endpoint, **kwargs):
        calls.append((endpoint, kwargs))
        return {"error": "offline"} if len(calls) == 1 else {"version": "test"}

    runtime.request = request
    deadline = time.monotonic() + 2
    assert not runtime._startup_online(deadline=deadline, should_stop=lambda: False)
    assert runtime._startup_online(deadline=deadline, should_stop=lambda: False)
    assert runtime._startup_online(deadline=deadline, should_stop=lambda: False)
    assert not runtime._startup_online(deadline=time.monotonic() - 1)
    assert not runtime._startup_online(deadline=deadline, should_stop=lambda: True)
    assert len(calls) == 2
    assert all(endpoint == "/api/version" and options["deadline"] == deadline for endpoint, options in calls)
