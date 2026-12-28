"""Qualification deadlines and candidate provenance, using fake runtimes only."""

from types import SimpleNamespace
import time

from local_ai_hub.benchmark import HardwareBenchmarkRunner
from local_ai_hub import task_qualification


def test_magnitude_qualification_uses_exact_configured_logical_name():
    from tools.qualify_task_model import _evaluation_provider

    alias = "magnitude:nemochonk-nano-95b-a7b-iq2-xxs"
    config = {"magnitude": {"enabled": True, "model": alias,
        "model_path": "C:/AI/models/drd-os-text/NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS.gguf",
        "revision": "b99721efdfe499cb2bd82ef70085ea26277194a2",
        "sha256": "94871ab5ac1f5dee757dd244dbf304eb9788f3568918d660b581b0c8ea8a5988"}}
    args = SimpleNamespace(provider="magnitude", model=alias, ollama_url=None, llama_cpp_url=None)
    assert _evaluation_provider(config, args) == "magnitude"
    args.model = "NemoChonk-Nano-95B-A7B-Preview-IQ2_XXS"
    import pytest
    with pytest.raises(ValueError, match="exact explicitly configured route"):
        _evaluation_provider(config, args)


def test_explicit_case_deadline_obeys_scheduler_cap_without_changing_default(tmp_path, monkeypatch):
    calls = []

    def submit(*args, **kwargs):
        calls.append(kwargs['wait_timeout'])
        return {'success': False, 'error': 'fake scheduler rejection'}

    scheduler = SimpleNamespace(submit=submit, max_caller_wait_timeout=250.0)
    runner = HardwareBenchmarkRunner(tmp_path / 'unused.json', runtime=object(), scheduler=scheduler,
                                     config={'server': {'request_timeout_seconds': 600}})
    monkeypatch.setattr(runner, '_persist_record', lambda _record: None)
    args = dict(task='classify', model='fake', prompt='fake', num_tokens=32,
                expected={}, evidence_paths=[])
    runner.run_t12_case(**args)
    runner.run_t12_case(**args, case_deadline=time.monotonic() + 400)
    expired = runner.run_t12_case(**args, case_deadline=time.monotonic() - 1)
    assert len(calls) == 2
    assert calls[0] == 120.0
    assert 249.0 < calls[1] <= 250.0
    assert expired['operation_not_started'] is True


def test_magnitude_report_keeps_declared_and_observed_candidate_identity(monkeypatch, tmp_path):
    candidate = {
        'schema': 'magnitude-candidate/1', 'model': 'fake.gguf',
        'declared_revision': 'a' * 40, 'model_sha256': 'b' * 64, 'model_bytes': 123,
        'executable': 'fake.exe', 'executable_sha256': 'c' * 64,
        'manifest': 'installation.json', 'manifest_sha256': 'd' * 64, 'native_build': 'fake',
        'runtime_verified': False,
    }
    magnitude = SimpleNamespace(route=SimpleNamespace(model='fake', context=4096),
                                verify_candidate=lambda **_: candidate)
    runtime = SimpleNamespace(magnitude=magnitude)
    runner = SimpleNamespace(runtime=runtime, scheduler=SimpleNamespace(submit=lambda **_: None),
                             config={}, benchmarks_path=tmp_path / 'unused.json')
    monkeypatch.setattr(task_qualification, '_validated_suite',
                        lambda *_: ({'max_output_tokens': 32}, []))
    monkeypatch.setattr(task_qualification, 'current_host_identity', lambda _: 'fake-host')
    monkeypatch.setattr(task_qualification, '_observed_hardware', lambda _: ({}, None))
    report = task_qualification.run_task_cases(runner, {}, model='fake', provider='magnitude',
                                               timeout_seconds=30, max_calls=1)
    provenance = report['candidate_provenance']
    assert provenance['declared_revision'] == candidate['declared_revision']
    assert provenance['model_sha256'] == candidate['model_sha256']
    assert provenance['executable_sha256'] == candidate['executable_sha256']
    assert provenance['manifest_sha256'] == candidate['manifest_sha256']
    assert 'runtime_verified' not in provenance
    assert report['complete'] is False
