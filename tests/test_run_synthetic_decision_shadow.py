import pytest

from tools.model_training import run_synthetic_decision_shadow as runner


@pytest.mark.parametrize("roles,seed", [([], 17), (["unknown"], 17),
                                         (["context_budget", "context_budget"], 17),
                                         (["context_budget"], -1), (["context_budget"], True)])
def test_invalid_requests_do_not_create_outputs(tmp_path, monkeypatch, roles, seed):
    evidence, models = tmp_path / "benchmarks", tmp_path / "models"
    monkeypatch.setattr(runner, "BENCHMARK_ROOT", evidence)
    monkeypatch.setattr(runner, "MODEL_ROOT", models)
    with pytest.raises(ValueError):
        runner.run(roles, seed)
    assert not evidence.exists() and not models.exists()
