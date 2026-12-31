from __future__ import annotations

import hashlib
import json

from local_ai_hub import nomic_managed_owner as managed_owner
from local_ai_hub.nomic_candidate_measurements import nomic_cpu_capability_fingerprint
from local_ai_hub.nomic_retrieval_config import _digest, nomic_cpu_runtime_fingerprint
from local_ai_hub.nomic_managed_preset import NOMIC_Q5_SHA256


def test_cpu_runtime_observation_binds_manifest_to_local_owner(tmp_path, monkeypatch):
    runtime_root = tmp_path / "runtime" / "llama.cpp-nomic-cpu"
    runtime_root.mkdir(parents=True)
    engine_bytes = b"synthetic llama server"
    module_bytes = b"synthetic cpu module"
    engine_sha = hashlib.sha256(engine_bytes).hexdigest()
    module_sha = hashlib.sha256(module_bytes).hexdigest()
    (runtime_root / "llama-server.exe").write_bytes(engine_bytes)
    (runtime_root / "ggml-cpu.dll").write_bytes(module_bytes)

    modules = [
        {"filename": "ggml-cpu.dll", "sha256": module_sha},
        {"filename": "llama-server.exe", "sha256": engine_sha},
    ]
    manifest = {
        "schema": 1,
        "backend": "llama_cpp",
        "device": "cpu",
        "build": "b1384000",
        "engine": "llama-server.exe",
        "engine_sha256": engine_sha,
        "modules": modules,
    }
    manifest_path = runtime_root / "runtime-manifest.json"
    manifest_bytes = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    manifest_path.write_bytes(manifest_bytes)
    manifest_sha = hashlib.sha256(manifest_bytes).hexdigest()
    closure_sha = _digest(modules)
    runtime_fingerprint = nomic_cpu_runtime_fingerprint(
        engine_sha, manifest["build"], closure_sha, manifest_sha
    )

    capabilities = {
        "arch": "amd64",
        "isa_features": ["avx2", "fma"],
        "logical_cores": 16,
        "physical_ram_bytes": 32 * (1024**3),
        "runtime_manifest_sha256": manifest_sha,
        "model_sha256": NOMIC_Q5_SHA256,
    }
    monkeypatch.setattr(
        "local_ai_hub.nomic_candidate_measurements.NOMIC_NTB_CPU_RUNTIME_ROSTER_SHA",
        manifest_sha,
    )
    capabilities_sha = nomic_cpu_capability_fingerprint(capabilities)
    monkeypatch.setattr(
        "local_ai_hub.nomic_candidate_measurements.observe_nomic_cpu_capabilities",
        lambda *, runtime_manifest_sha256: (capabilities, capabilities_sha),
    )
    monkeypatch.setattr(
        "local_ai_hub.model_capability_matrix.host_fingerprint",
        lambda _hardware: "f" * 64,
    )
    config = {
        "server": {"state_dir": str(tmp_path)},
        "_hardware": {"fixture": True},
        "nomic_cpu_retrieval": {
            "runtime_fingerprint": runtime_fingerprint,
            "cpu_capabilities_sha256": capabilities_sha,
            "host_fingerprint": "e" * 64,
        },
    }

    observed = managed_owner.observe_nomic_cpu_runtime(config)
    assert observed is not None
    assert observed["runtime_manifest_sha256"] == manifest_sha
    assert observed["runtime_fingerprint"] == runtime_fingerprint

    # Same manifest fields with different raw bytes are a distinct runtime
    # identity. Owner configuration must reject substitution without a rebind.
    manifest_path.write_bytes(json.dumps(manifest, indent=2).encode())
    assert managed_owner.observe_nomic_cpu_runtime(config) is None

    # Restore original manifest, then prove module drift also invalidates it.
    manifest_path.write_bytes(manifest_bytes)
    (runtime_root / "ggml-cpu.dll").write_bytes(b"substituted cpu module")
    assert managed_owner.observe_nomic_cpu_runtime(config) is None
