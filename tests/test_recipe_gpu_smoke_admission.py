from types import SimpleNamespace

import pytest

from local_ai_hub.managed_stock_smoke import NativeStockPackSmoke
from local_ai_hub.recipe_gpu_smoke_admission import GpuStockSmokeAdmission


class Scheduler:
    def __init__(self, identity="b" * 64):
        self.identity = identity
        self._shared_preprocessing_gpu_lease = None
        self.released = []

    def acquire_preprocessing_gpu_capacity(self, owner, size):
        assert size == 1024
        self._shared_preprocessing_gpu_lease = {
            "state": "admitted", "owner": owner, "capacity_gpu_identity": self.identity, "lease_id": "lease"}
        return self._shared_preprocessing_gpu_lease

    def release_preprocessing_gpu_capacity(self, lease):
        assert lease == self._shared_preprocessing_gpu_lease
        self.released.append(lease)
        self._shared_preprocessing_gpu_lease = None
        return True


class Runner(NativeStockPackSmoke):
    def __init__(self, result=None):
        self.authority_current = None
        self.result = result or {"status": "passed", "process_terminated": True}
        self.calls = 0

    def __call__(self, stage, timeout):
        self.calls += 1
        assert self.authority_current() is True
        return self.result


def admission(scheduler, authority=lambda: True):
    return GpuStockSmokeAdmission(scheduler=scheduler, profile_id="profile", manifest_sha256="a" * 64,
                                  gpu_identity="b" * 64, requested_bytes=1024, authority_current=authority)


STAGE = SimpleNamespace(profile_id="profile", manifest_sha256="a" * 64)


def test_smoke_requires_matching_fresh_lease_and_releases_after_cleanup():
    scheduler, runner = Scheduler(), Runner()
    gate = admission(scheduler)
    assert gate.run(runner, STAGE, 5)["status"] == "passed"
    assert runner.calls == 1 and len(scheduler.released) == 1
    assert gate.unconfirmed_lease is None and runner.authority_current is None


def test_wrong_device_never_launches():
    scheduler, runner = Scheduler("other"), Runner()
    with pytest.raises(ValueError, match="device_unverified"):
        admission(scheduler).run(runner, STAGE, 5)
    assert runner.calls == 0 and len(scheduler.released) == 1


@pytest.mark.parametrize("release_fails", [False, True])
def test_authority_exception_before_start_releases_only_confirmed_lease(release_fails):
    scheduler, runner = Scheduler(), Runner()
    checks = []

    def authority():
        checks.append(True)
        if len(checks) == 1:
            return True
        raise RuntimeError("authority probe failed")

    if release_fails:
        def fail_release(_lease):
            raise OSError("release unconfirmed")
        scheduler.release_preprocessing_gpu_capacity = fail_release
    gate = admission(scheduler, authority)
    with pytest.raises(RuntimeError, match="authority probe failed"):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 0
    assert (gate.unconfirmed_lease is not None) is release_fails
    assert len(scheduler.released) == (0 if release_fails else 1)


def test_foreign_owner_lease_is_never_released():
    class ForeignScheduler(Scheduler):
        def acquire_preprocessing_gpu_capacity(self, owner, size):
            lease = super().acquire_preprocessing_gpu_capacity(owner, size)
            lease["owner"] = "another-owner"
            return lease

    scheduler, runner = ForeignScheduler(), Runner()
    gate = admission(scheduler)
    with pytest.raises(ValueError, match="device_unverified"):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 0 and not scheduler.released
    assert gate.unconfirmed_lease is not None


def test_unconfirmed_cleanup_retains_capacity():
    scheduler, runner = Scheduler(), Runner({"status": "failed", "process_terminated": False})
    gate = admission(scheduler)
    with pytest.raises(ValueError, match="cleanup_unconfirmed"):
        gate.run(runner, STAGE, 5)
    assert gate.unconfirmed_lease is not None and not scheduler.released
    with pytest.raises(ValueError, match="authority_unavailable"):
        gate.run(runner, STAGE, 5)


def test_gpu_install_rejects_missing_admission_before_staging(tmp_path, monkeypatch):
    from local_ai_hub import recipe_stock_installation as install

    monkeypatch.setattr(install, "plan_qualified_stock_installation", lambda *a, **k: {
        "plan_sha256": "p", "profile_id": "gemma-notebook-arc-ov-4096", "manifest_sha256": "a" * 64})
    with pytest.raises(install.PortablePackError, match="gpu_admission_required"):
        install.install_qualified_stock_recipe(tmp_path, "preprocessing", hardware={}, hardware_ceiling={},
            actual_capabilities=[], expected_plan_sha256="p", install_authorized=True,
            activation_authorized=True, artifact_store=None, model_root="unused", runtime_root="unused",
            prior_active_revision=None, owner_idle=lambda: True, register=None, unregister=None,
            activate=None, restore_active=None)


def test_runner_failure_keeps_lease_for_recovery():
    class FailedRunner(Runner):
        def __call__(self, stage, timeout):
            raise RuntimeError("cleanup unknown")

    scheduler = Scheduler()
    gate = admission(scheduler)
    with pytest.raises(RuntimeError, match="cleanup unknown"):
        gate.run(FailedRunner(), STAGE, 5)
    assert gate.unconfirmed_lease is not None and not scheduler.released
