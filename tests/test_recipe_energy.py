import pytest

from local_ai_hub.recipe_energy import integrate_power_samples


def test_trapezoid_integrates_watts_over_monotonic_seconds():
    assert integrate_power_samples([(0.0, 10.0), (2.0, 20.0)]) == 30.0


@pytest.mark.parametrize("samples,reason", [
    ([(0.0, 1.0)], "samples_invalid"),
    ([(0.0, 1.0), (0.0, 2.0)], "time_invalid"),
    ([(1.0, 1.0), (0.0, 2.0)], "time_invalid"),
    ([(0.0, float("nan")), (1.0, 2.0)], "samples_invalid"),
])
def test_rejects_unusable_power_samples(samples, reason):
    with pytest.raises(ValueError, match=reason):
        integrate_power_samples(samples)
