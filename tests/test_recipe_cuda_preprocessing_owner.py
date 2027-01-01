from types import SimpleNamespace

import pytest

from local_ai_hub import recipe_cuda_preprocessing_owner as cuda


def owner(**kwargs):
    return cuda.CudaPreprocessingOwner(
        scheduler=kwargs.pop("scheduler", object()), stages={}, authorized_ids=frozenset(),
        hardware_sha256="a" * 64, memory_limit_mib=8192, authority_current=lambda: True,
        gpu_identity="b" * 64, gpu_limit_bytes=1024**3, **kwargs,
    )


def test_cuda_profile_and_device_fence():
    instance = owner()
    assert instance._profile_allowed({"source_profile_id": "qwen-cuda-short-q4-dflash2-n7"},
                                     {"role": "preprocessing"})
    assert not instance._profile_allowed({"source_profile_id": "gemma-cpu-short-4k"},
                                         {"role": "preprocessing"})
    assert not instance._stage_allowed({"runtime": {"accelerator": "openvino"},
                                        "route_settings": {"gpu_layers": 99}})
    assert not instance._stage_allowed({"runtime": {"accelerator": "cuda"},
                                        "route_settings": {"gpu_layers": 0}})


def test_cuda_lease_never_releases_foreign_or_unconfirmed_capacity():
    lease = {"state": "admitted", "owner": "mine", "capacity_gpu_identity": "b" * 64}
    released = []
    scheduler = SimpleNamespace(_shared_preprocessing_gpu_lease=lease,
                                release_preprocessing_gpu_capacity=lambda row: released.append(row) or True)
    held = cuda._CudaLease(scheduler, lease, "mine", "b" * 64, lambda: True)
    assert held.current()
    scheduler._shared_preprocessing_yield_requested = True
    assert not held.current()
    assert not held.release(cleanup_confirmed=False)
    scheduler._shared_preprocessing_gpu_lease = {**lease, "owner": "other"}
    assert not held.release(cleanup_confirmed=True) and not released
    scheduler._shared_preprocessing_gpu_lease = lease
    assert held.release(cleanup_confirmed=True) and released == [lease]


def test_cuda_telemetry_rejects_unknown_or_other_device(monkeypatch):
    uuid = "GPU-12345678"
    identity = cuda.gpu_capacity_identity(uuid)
    output = [f"123, {uuid}, 512"]
    monkeypatch.setattr(cuda, "os", SimpleNamespace(name="nt"))
    monkeypatch.setattr(cuda, "shutil", SimpleNamespace(which=lambda _: "nvidia-smi"))
    monkeypatch.setattr(cuda, "subprocess", SimpleNamespace(
        CREATE_NO_WINDOW=0, SubprocessError=RuntimeError,
        run=lambda *a, **k: SimpleNamespace(stdout=output[0]),
    ))
    assert cuda._process_cuda_bytes(123, identity) == 512 * 1024**2
    output[0] = f"123, {uuid}, N/A"
    monkeypatch.setattr(cuda, "_windows_dedicated_bytes", lambda pid: 12345 if pid == 123 else 0)
    assert cuda._process_cuda_bytes(123, identity) == 12345
    for bad in (f"123, {uuid}, invalid", f"124, {uuid}, 512",
                f"123, {uuid}, 512\n123, {uuid}, 512", f"123, {uuid}, 512"):
        output[0] = bad
        with pytest.raises(RuntimeError, match="telemetry_unavailable"):
            cuda._process_cuda_bytes(123, "c" * 64 if bad.endswith("512") and "\n" not in bad else identity)


def test_windows_counter_requires_unique_pid_and_positive_usage(monkeypatch):
    rows = [{"Name": "pid_123_luid_abc_phys_0", "DedicatedUsage": "4096"}]
    monkeypatch.setattr(cuda, "subprocess", SimpleNamespace(
        CREATE_NO_WINDOW=0, run=lambda *a, **k: SimpleNamespace(stdout=cuda.json.dumps(rows)),
    ))
    assert cuda._windows_dedicated_bytes(123) == 4096
    rows.append({"Name": "pid_123_luid_def_phys_1", "DedicatedUsage": 8192})
    with pytest.raises(ValueError, match="ambiguous"):
        cuda._windows_dedicated_bytes(123)


def test_cuda_admission_releases_after_unverifiable_placement(monkeypatch):
    instance = owner()
    closed = []
    monkeypatch.setattr(cuda.CpuPreprocessingOwner, "admit", lambda *a: True)
    monkeypatch.setattr(instance, "_sample", lambda: (_ for _ in ()).throw(RuntimeError("unknown")))
    monkeypatch.setattr(instance, "close", lambda: closed.append(True) or True)
    with pytest.raises(RuntimeError, match="unknown"):
        instance.admit({}, {}, "experiment")
    assert closed == [True]
