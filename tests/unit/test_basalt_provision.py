from __future__ import annotations

import hashlib
import json
from pathlib import Path
import struct
import subprocess
import zipfile

import pytest
from local_ai_hub import basalt_provision as provision
from local_ai_hub.basalt_identity import _QWEN4_ENCODER_FILES, valid_basalt_file_receipt


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_provision_process_output_capture_is_bounded(tmp_path, monkeypatch):
    calls = []

    def run_hidden(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(provision, "run_hidden", run_hidden)
    command = [str(tmp_path / "python.exe"), "-I", "-c", "print('ok')"]
    result = provision._run(command, cwd=tmp_path, env={}, timeout=10)

    assert result.stdout == "ok\n"
    assert calls[0][1]["max_output_bytes"] == provision._PROCESS_OUTPUT_BYTES
    assert calls[0][1]["timeout"] == 10


@pytest.fixture
def artifacts(tmp_path, monkeypatch):
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    prefix = "basalt-v0.11.0-windows-x64"
    archive = upstream / (prefix + ".zip")
    engine = b"synthetic-engine-not-executed"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(prefix + "/bin/basalt.exe", engine)
        z.writestr(prefix + "/pyproject.toml", "[project]\nname='fixture'\n")
        z.writestr(prefix + "/uv.lock", "version=1")
        for name in _QWEN4_ENCODER_FILES:
            z.writestr(prefix + "/" + name, name)
    model = upstream / "reference.basalt"
    header = struct.Struct("<8sIIQBB6s32s")
    entry = struct.Struct("<64sQQ32sB15s")
    rows = {"meta": json.dumps({"gguf_kv": {"general.architecture": "qwen4exp", "tokenizer.chat_protocol": "qwen4"}, "stq": {"format": "fixture", "avg_bpw": 3.0}}).encode(),
            "tokenizer/vocab.json": b'{"a":1}'}
    table = []
    with model.open("wb") as handle:
        for idx, (name, raw) in enumerate(rows.items()):
            start = (idx + 1) * (2 << 20)
            handle.seek(start)
            handle.write(raw)
            table.append(entry.pack(name.encode(), start, len(raw), hashlib.sha256(raw).digest(), 0, b"\0" * 15))
        end = handle.tell()
        handle.seek(0)
        handle.write(header.pack(b"BASALTMF", 2, len(table), end, 0, 0, b"\0" * 6, b"\0" * 32) + b"".join(table))
    candidate = {"runtime": {"archive": archive.name, "url": "https://example.invalid/runtime", "sha256": _sha(archive),
                            "size_bytes": archive.stat().st_size, "version": "0.11.0", "engine_filename": "bin/basalt.exe", "engine_sha256": hashlib.sha256(engine).hexdigest()},
                 "pack": {"filename": model.name, "logical_model": "basalt:fixture", "url": "https://example.invalid/pack", "sha256": _sha(model), "size_bytes": model.stat().st_size},
                 "reference_settings": {"context_tokens": 32768, "resident_budget_gib": 4}}
    monkeypatch.setattr(provision, "registered_basalt_install_candidate", lambda *a, **k: candidate)
    uv = tmp_path / "uv.exe"; uv.write_bytes(b"not executed")
    py = tmp_path / "python.exe"; py.write_bytes(b"not executed")
    cuda = tmp_path / "cuda"; cuda.mkdir()
    for name in ("cublas64_13.dll", "cublasLt64_13.dll"):
        (cuda / name).write_bytes(b"not loaded")
    calls = []
    def download(url, destination, sha, max_bytes, timeout):
        calls.append("archive" if url.endswith("runtime") else "pack")
        source = archive if url.endswith("runtime") else model
        assert _sha(source) == sha and source.stat().st_size == max_bytes
        destination.write_bytes(source.read_bytes())
    def run(command, *, cwd, env, timeout):
        assert "CUDA_VISIBLE_DEVICES" in env and "HF_HUB_OFFLINE" in env
        assert "serve" not in command and "--mock-engine" not in command
        if command[0] == str(py):
            calls.append("python")
            return subprocess.CompletedProcess(command, 0, "3.12\n", "")
        if command[0] == str(uv):
            calls.append("uv_offline" if "--offline" in command else "uv")
            assert command[1:4] == ["sync", "--frozen", "--no-python-downloads"]
            assert env["UV_PROJECT_ENVIRONMENT"] == str(cwd / ".venv")
            private = cwd / ".venv" / "Scripts" / "python.exe"
            private.parent.mkdir(parents=True, exist_ok=True)
            private.write_bytes(b"mock private python")
            return subprocess.CompletedProcess(command, 0, "", "")
        calls.append("doctor")
        assert command[1:3] == ["doctor", "--json"]
        doctor = {"schema": 1, "ok": True, "python": {"executable": command[-1]},
                  "gpus": [{"arch": "12.0"}], "checks": [{"id": k, "status": "ok"} for k in ("driver", "gpu", "cublas", "python")]}
        return subprocess.CompletedProcess(command, 0, json.dumps(doctor), "")
    monkeypatch.setattr(provision.LlamaCppManagedRuntime, "_download", download)
    monkeypatch.setattr(provision, "_run", run)
    options = dict(hardware={}, requested=True, allow_download=True, requested_profile="high", models_root=tmp_path/"models",
                   runtime_root=tmp_path/"runtimes", uv_executable=uv, python_executable=py, cuda_dll_dir=cuda, disk_reserve_bytes=0)
    return options, candidate, calls, archive, model


def test_provision_exact_reference_no_model_load_or_role_activation(artifacts):
    opt, candidate, calls, _, _ = artifacts
    report = provision.provision_basalt_reference(**opt)
    assert calls == ["archive", "python", "uv", "doctor", "pack"]
    assert report["status"] == "provisioned_not_qualified" and report["physically_qualified"] is False and report["auto_activate"] is False
    assert report["logical_model"] == candidate["pack"]["logical_model"]
    model = Path(report["pack"])
    assert model == opt["models_root"] / "basalt" / candidate["pack"]["filename"]
    proof = json.loads(Path(report["identity_proof"]).read_text())
    assert valid_basalt_file_receipt(model, proof["pack"]) and proof["pack"]["sha256"] == candidate["pack"]["sha256"]
    assert proof["engine"]["sha256"] == candidate["runtime"]["engine_sha256"]
    assert not (opt["runtime_root"] / "config.toml").exists()
    calls.clear()
    second = provision.provision_basalt_reference(**{**opt, "allow_download": False})
    assert calls == ["python", "uv_offline", "doctor"] and second["pack"] == report["pack"]


def test_existing_exact_pack_reused_in_place(artifacts):
    opt, _, calls, _, model = artifacts
    result = provision.provision_basalt_reference(**opt, existing_pack=model)
    assert Path(result["pack"]) == model and "pack" not in calls
    assert not (opt["models_root"] / "basalt" / model.name).exists()


def test_no_optin_or_incompatible_or_offline_missing_does_not_create_target(artifacts, monkeypatch):
    opt, _, calls, _, _ = artifacts
    with pytest.raises(ValueError, match="opt-in"):
        provision.provision_basalt_reference(**{**opt, "requested": False})
    with pytest.raises(FileNotFoundError, match="downloads are disabled"):
        provision.provision_basalt_reference(**{**opt, "allow_download": False})
    monkeypatch.setattr(provision, "registered_basalt_install_candidate", lambda *a, **k: {})
    with pytest.raises(ValueError, match="No exact compatible"):
        provision.provision_basalt_reference(**opt)
    assert calls == [] and not opt["runtime_root"].exists() and not opt["models_root"].exists()


def test_missing_cuda_prerequisite_before_download(artifacts):
    opt, _, calls, _, _ = artifacts
    (opt["cuda_dll_dir"] / "cublasLt64_13.dll").unlink()
    with pytest.raises(ValueError, match="prerequisite is missing"):
        provision.provision_basalt_reference(**opt)
    assert calls == [] and not opt["runtime_root"].exists()


def test_doctor_failure_prevents_weight_download_and_final_receipt(artifacts, monkeypatch):
    opt, _, calls, _, _ = artifacts
    original = provision._run
    def doctor_fails(command, **kw):
        if command[1] == "doctor":
            return subprocess.CompletedProcess(command, 1, '{"schema":1,"ok":false}', "private diagnostic")
        return original(command, **kw)
    monkeypatch.setattr(provision, "_run", doctor_fails)
    with pytest.raises(RuntimeError, match="doctor did not confirm"):
        provision.provision_basalt_reference(**opt)
    assert "pack" not in calls
    assert not (opt["runtime_root"] / "basalt-stq3-provision.json").exists()


def test_changed_owned_release_refused_before_environment_or_download(artifacts):
    opt, _, calls, _, _ = artifacts
    result = provision.provision_basalt_reference(**opt)
    root = Path(result["executable"]).parent.parent
    (root / "uv.lock").write_text("altered lock")
    calls.clear()
    with pytest.raises(ValueError, match="differs from archive"):
        provision.provision_basalt_reference(**opt)
    assert calls == []


@pytest.mark.parametrize("member", ["../escape", "a/AUX.txt", "a/../outside", "a/bad.", "a/file:stream", "a//file"])
def test_archive_rejects_unsafe_windows_paths(tmp_path, member):
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr(member, "x")
    with pytest.raises(ValueError, match="Unsafe"):
        provision._archive_members(archive, "a")


def test_archive_rejects_case_alias(tmp_path):
    archive = tmp_path / "a.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("a/readme", "x")
        z.writestr("a/README", "y")
    with pytest.raises(ValueError, match="Duplicate"):
        provision._archive_members(archive, "a")


def test_explicit_archive_and_pack_reused_offline(artifacts):
    opt, _, calls, archive, model = artifacts
    result = provision.provision_basalt_reference(**{**opt, "allow_download": False}, existing_archive=archive, existing_pack=model)
    assert calls == ["python", "uv_offline", "doctor"] and Path(result["pack"]) == model
    assert not (opt["runtime_root"] / archive.name).exists()


def test_unknown_runtime_or_receipt_not_replaced(artifacts):
    opt, _, calls, _, _ = artifacts
    runtime = opt["runtime_root"] / "basalt-v0.11.0-windows-x64"
    runtime.mkdir(parents=True)
    sentinel = runtime / "user-file.txt"; sentinel.write_text("unrelated")
    with pytest.raises(ValueError, match="no exact owned release marker"):
        provision.provision_basalt_reference(**opt)
    assert sentinel.read_text() == "unrelated" and "uv" not in calls
    receipt = opt["runtime_root"] / "basalt-stq3-provision.json"; receipt.write_text("unrelated")
    calls.clear()
    with pytest.raises(ValueError, match="not owned"):
        provision.provision_basalt_reference(**opt)
    assert receipt.read_text() == "unrelated" and calls == []


def test_owned_release_repair_rejects_unexpected_dll(artifacts):
    opt, _, calls, _, _ = artifacts
    result = provision.provision_basalt_reference(**opt)
    extra = Path(result["executable"]).parent / "unexpected.dll"
    extra.write_bytes(b"not loaded")
    calls.clear()
    with pytest.raises(ValueError, match="unexpected files"):
        provision.provision_basalt_reference(**opt)
    assert extra.is_file() and calls == []
