from local_ai_hub.benchmark_sampling import benchmark_sample_interval
from local_ai_hub.gpu_monitor import GPU_TELEMETRY_CACHE_SECONDS
from local_ai_hub.vram_balancer import VRAMBalancer


def test_real_balancer_uses_gpu_cache_cadence():
    assert benchmark_sample_interval(VRAMBalancer.__new__(VRAMBalancer)) == GPU_TELEMETRY_CACHE_SECONDS


def test_custom_sampler_can_declare_its_own_cadence():
    class Sampler:
        benchmark_sample_interval_seconds = 0.25

    assert benchmark_sample_interval(Sampler()) == 0.25
    assert benchmark_sample_interval(object()) == 0.1

    class InvalidSampler:
        benchmark_sample_interval_seconds = float("nan")

    assert benchmark_sample_interval(InvalidSampler()) == 0.1
