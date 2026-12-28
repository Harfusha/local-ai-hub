import hashlib
from types import SimpleNamespace

from test_task_qualification import runner, suite

from local_ai_hub import magnitude_candidate
from local_ai_hub.task_qualification import run_task_cases


def test_recheck_binds_initial_provenance_when_cached_proof_changes(tmp_path, monkeypatch):
    engine = runner(tmp_path)
    runtime = engine.runtime
    model, executable, manifest = (tmp_path / name for name in ("model.gguf", "runtime.exe", "installation.json"))
    for path in (model, executable, manifest):
        path.write_bytes(b"original")
    digest = hashlib.sha256(b"original").hexdigest()
    runtime.digest = digest
    candidate = {
        "schema": "magnitude-candidate/1", "model": str(model), "declared_revision": "a" * 40,
        "model_sha256": digest, "model_bytes": 8, "executable": str(executable),
        "executable_sha256": digest, "manifest": str(manifest), "manifest_sha256": digest,
        "native_build": "fixture",
    }
    owner = SimpleNamespace(
        route=SimpleNamespace(model=runtime.model_name, model_path=model, executable=executable,
                              installation=manifest, context=4096),
        _candidate=dict(candidate), _check_model_unchanged=lambda: None,
        verify_candidate=lambda **_: dict(candidate), owned_process_identity=lambda: None,
        inventory=lambda: {"complete": True, "models": []},
    )
    runtime.magnitude = owner
    proof = {"model_digest": digest, "provider": "magnitude", "quantization": "GGUF:1",
             "tokenizer_digest": "b" * 64, "template_digest": "c" * 64,
             "runtime_version": "fixture", "device": "cuda:fixture"}
    runtime.execution_identity = lambda *_args, **_kwargs: proof
    digest_file = magnitude_candidate._digest

    def refresh_cached_proof(path, **kwargs):
        if path == executable:
            executable.write_bytes(b"replacement")
            owner._candidate["executable_sha256"] = hashlib.sha256(b"replacement").hexdigest()
        return digest_file(path, **kwargs)

    monkeypatch.setattr(magnitude_candidate, "_digest", refresh_cached_proof)
    report = run_task_cases(engine, suite(1), model=runtime.model_name, timeout_seconds=30,
                            max_calls=1, provider="magnitude")
    assert owner._candidate["executable_sha256"] != digest
    assert report["candidate_provenance"]["executable_sha256"] == digest
    assert report["identity_recheck"] != "matched"
    assert not report["complete"]
