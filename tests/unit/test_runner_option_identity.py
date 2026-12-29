from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub import llama_cpp_runtime as module, model_file_identity


OLD_HELP = "--spec-type none,draft-dspark --moe-cache-fit"
NEW_HELP = "--load-mode"


def _fixture(tmp_path, monkeypatch):
    runtime = module.LlamaCppManagedRuntime({
        "server": {"state_dir": str(tmp_path)}, "ollama": {"enabled": False},
        "llama_cpp": {"mode": "on", "backend": "cuda"},
    })
    binary = tmp_path / "runner.exe"
    binary.write_bytes(b"old")
    calls = []

    def result(stdout, *, code=0, truncated=False):
        return SimpleNamespace(returncode=code, stdout=stdout, stderr="",
                               stdout_truncated=truncated, stderr_truncated=False)

    def fake_run(argv, **kwargs):
        calls.append(argv)
        return result(OLD_HELP if Path(argv[0]).read_bytes() == b"old" else NEW_HELP)

    monkeypatch.setattr(module, "run_hidden", fake_run)
    return runtime, binary, calls, result


def _replace_same_metadata(binary, *, atomic=False):
    old = binary.stat()
    if atomic:
        replacement = binary.with_name("replacement.exe")
        replacement.write_bytes(b"new")
        os.utime(replacement, ns=(old.st_atime_ns, old.st_mtime_ns))
        os.replace(replacement, binary)
    else:
        binary.write_bytes(b"new")
        os.utime(binary, ns=(old.st_atime_ns, old.st_mtime_ns))
    after = binary.stat()
    assert after.st_size == old.st_size and after.st_mtime_ns == old.st_mtime_ns


@pytest.mark.parametrize("atomic", [False, True])
def test_runner_option_probe_rechecks_same_size_restored_mtime_replacement(tmp_path, monkeypatch, atomic):
    runtime, binary, calls, _ = _fixture(tmp_path, monkeypatch)
    first = runtime._runner_options(binary)
    assert "spec-type:draft-dspark" in first
    assert runtime._runner_options(binary) is first and len(calls) == 1
    _replace_same_metadata(binary, atomic=atomic)
    second = runtime._runner_options(binary)
    assert second == frozenset({"--load-mode"}) and len(calls) == 2
    assert runtime._runner_options(binary) is second and len(calls) == 2


def test_runner_change_during_help_never_advertises_old_optional_flags(tmp_path, monkeypatch):
    runtime, binary, calls, result = _fixture(tmp_path, monkeypatch)

    def changed(argv, **kwargs):
        calls.append(argv)
        _replace_same_metadata(binary)
        return result(OLD_HELP)

    monkeypatch.setattr(module, "run_hidden", changed)
    options = runtime._runner_options(binary)
    assert "spec-type:draft-dspark" not in options and "--moe-cache-fit" not in options
    assert "--load-mode" in options and "--moe-cache-mib" in options
    assert not runtime._runner_option_cache
    monkeypatch.setattr(module, "run_hidden", lambda argv, **_: (calls.append(argv), result(NEW_HELP))[1])
    assert runtime._runner_options(binary) == frozenset({"--load-mode"})
    assert len(calls) == 2


def test_unknown_native_change_time_discards_optional_cache_without_running_help(tmp_path, monkeypatch):
    runtime, binary, calls, _ = _fixture(tmp_path, monkeypatch)
    assert "spec-type:draft-dspark" in runtime._runner_options(binary)
    real_observe = model_file_identity.model_file_stat_identity

    def unknown(_path):
        raise model_file_identity.ModelFileChangeTimeUnavailable("synthetic unavailable")

    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", unknown)
    fallback = runtime._runner_options(binary)
    assert "spec-type:draft-dspark" not in fallback and "--moe-cache-fit" not in fallback
    assert "--load-mode" in fallback and "--moe-cache-mib" in fallback
    assert not runtime._runner_option_cache and len(calls) == 1
    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", real_observe)
    assert "spec-type:draft-dspark" in runtime._runner_options(binary)
    assert len(calls) == 2


def test_cached_runner_identity_change_during_lookup_returns_pinned_fallback(tmp_path, monkeypatch):
    runtime, binary, calls, _ = _fixture(tmp_path, monkeypatch)
    assert "spec-type:draft-dspark" in runtime._runner_options(binary)
    real_observe = model_file_identity.model_file_stat_identity
    observations = []

    def observe(path):
        observations.append(path)
        if len(observations) == 2:
            _replace_same_metadata(binary)
        return real_observe(path)

    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", observe)
    fallback = runtime._runner_options(binary)
    assert "spec-type:draft-dspark" not in fallback and "--moe-cache-fit" not in fallback
    assert not runtime._runner_option_cache and len(calls) == 1
    assert runtime._runner_options(binary) == frozenset({"--load-mode"})
    assert len(calls) == 2


@pytest.mark.parametrize("code,truncated", [(1, False), (0, True)])
def test_unchanged_unqualified_help_preserves_pinned_fallback_without_repeat_probe(tmp_path, monkeypatch, code, truncated):
    runtime, binary, calls, result = _fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(module, "run_hidden", lambda argv, **_: (
        calls.append(argv), result(OLD_HELP, code=code, truncated=truncated))[1])
    fallback = runtime._runner_options(binary)
    assert "spec-type:draft-dspark" not in fallback and "--moe-cache-fit" not in fallback
    assert "--load-mode" in fallback and "--moe-cache-mib" in fallback
    assert runtime._runner_options(binary) is fallback and len(calls) == 1


def test_runner_probe_uses_resolved_binary_and_alias_shift_disqualifies(tmp_path, monkeypatch):
    runtime, binary, calls, result = _fixture(tmp_path, monkeypatch)
    other = tmp_path / "new.exe"
    other.write_bytes(b"new")
    alias = tmp_path / "alias.exe"
    try:
        alias.symlink_to(binary)
    except OSError:
        pytest.skip("symlink fixture unavailable")

    def change_alias(argv, **kwargs):
        calls.append(argv)
        alias.unlink()
        alias.symlink_to(other)
        return result(OLD_HELP)

    monkeypatch.setattr(module, "run_hidden", change_alias)
    fallback = runtime._runner_options(alias)
    assert "spec-type:draft-dspark" not in fallback and not runtime._runner_option_cache
    assert calls == [[str(binary), "--help"]]
    monkeypatch.setattr(module, "run_hidden", lambda argv, **_: (calls.append(argv), result(NEW_HELP))[1])
    assert runtime._runner_options(alias) == frozenset({"--load-mode"})
    assert calls[-1] == [str(other), "--help"]


def test_runner_lost_post_help_identity_discards_optional_flags(tmp_path, monkeypatch):
    runtime, binary, calls, result = _fixture(tmp_path, monkeypatch)
    real_observe = model_file_identity.model_file_stat_identity
    lost = False

    def observe(path):
        if lost:
            raise model_file_identity.ModelFileChangeTimeUnavailable("synthetic lost")
        return real_observe(path)

    def probe(argv, **kwargs):
        nonlocal lost
        calls.append(argv)
        lost = True
        return result(OLD_HELP)

    # Keep one callable throughout the probe, as the real native ChangeTime
    # reader can lose access without its Python function identity changing.
    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", observe)
    monkeypatch.setattr(module, "run_hidden", probe)
    fallback = runtime._runner_options(binary)
    assert "spec-type:draft-dspark" not in fallback and "--moe-cache-fit" not in fallback
    assert not runtime._runner_option_cache and len(calls) == 1
    monkeypatch.setattr(model_file_identity, "model_file_stat_identity", real_observe)
    monkeypatch.setattr(module, "run_hidden", lambda argv, **_: (calls.append(argv), result(NEW_HELP))[1])
    assert runtime._runner_options(binary) == frozenset({"--load-mode"})
    assert len(calls) == 2
