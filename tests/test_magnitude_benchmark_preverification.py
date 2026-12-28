from types import SimpleNamespace

from local_ai_hub.benchmark import HardwareBenchmarkRunner


def test_candidate_failure_precedes_scheduler_admission(tmp_path):
    def failed_verification(**kwargs):
        raise ValueError('invalid candidate')

    magnitude = SimpleNamespace(supports=lambda model: model == 'fixture', verify_candidate=failed_verification)
    runtime = SimpleNamespace(fast=SimpleNamespace(magnitude=magnitude))
    runner = HardwareBenchmarkRunner(tmp_path / 'benchmarks.json', runtime=runtime,
                                     scheduler=SimpleNamespace(submit=lambda *_a, **_k: None),
                                     config={'server': {'request_timeout_seconds': 30}})
    result = runner._run_attempt(model='fixture', prompt='test')
    assert result['operation_not_started'] is True
    assert result['failure_type'] == 'ValueError'
