from types import SimpleNamespace

from local_ai_hub.task_qualification import BackendMemorySampler


def test_owned_sampler_never_adopts_listener_or_reused_pid():
    identity = [(42, 10.0)]
    process = SimpleNamespace(
        create_time=lambda: 10.0,
        is_running=lambda: True,
        children=lambda **_: [],
        memory_info=lambda: SimpleNamespace(rss=1024),
    )

    def forbidden_listener_lookup(**_):
        raise AssertionError("owned sampling must not discover a listener")

    api = SimpleNamespace(
        Process=lambda pid: process if pid == 42 else None,
        net_connections=forbidden_listener_lookup,
        virtual_memory=lambda: SimpleNamespace(available=4096),
    )
    sampler = BackendMemorySampler("http://127.0.0.1:1234", psutil_module=api,
                                   owned_process=lambda: identity[0])
    sampler.sample_vram()
    assert sampler.measured_ram()["peak_ram_bytes"] == 1024
    identity[0] = (42, 11.0)
    sampler.sample_vram()
    identity[0] = None
    sampler.sample_vram()
    assert sampler.measured_ram()["ram_sample_count"] == 1
