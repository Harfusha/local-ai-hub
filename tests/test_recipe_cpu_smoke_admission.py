from types import SimpleNamespace

import pytest

from local_ai_hub.managed_stock_smoke import NativeStockPackSmoke
from local_ai_hub.recipe_cpu_smoke_admission import CpuStockSmokeAdmission


class Scheduler:
    def __init__(self):
        self.active = None
        self.releases = 0

    def acquire_background_cpu(self, owner, size, *, cpu_threads, allow_during_foreground):
        assert size == 1024 and cpu_threads == 2 and allow_during_foreground is False
        self.active = ("a" * 32, owner, size, cpu_threads)
        return {"state": "accepted", "lease_id": self.active[0]}

    def background_cpu_lease_current(self, *args):
        return self.active == args

    def release_background_cpu(self, lease_id, owner):
        if self.active is None or self.active[:2] != (lease_id, owner):
            return False
        self.active = None
        self.releases += 1
        return True


class Runner(NativeStockPackSmoke):
    def __init__(self, terminated=True):
        self.authority_current = None
        self.terminated = terminated
        self.calls = 0

    def __call__(self, stage, timeout):
        self.calls += 1
        assert self.authority_current() is True
        return {"status": "passed", "process_terminated": self.terminated}


def admission(scheduler, authority=lambda: True):
    return CpuStockSmokeAdmission(scheduler=scheduler, profile_id="profile", manifest_sha256="b" * 64,
                                  required_memory_bytes=1024, cpu_threads=2, authority_current=authority)


STAGE = SimpleNamespace(profile_id="profile", manifest_sha256="b" * 64)


def test_cpu_smoke_releases_only_after_cleanup():
    scheduler, runner = Scheduler(), Runner()
    gate = admission(scheduler)
    assert gate.run(runner, STAGE, 5)["status"] == "passed"
    assert scheduler.releases == 1 and gate.unconfirmed_lease is None
    assert runner.authority_current is None


def test_unconfirmed_cleanup_retains_capacity():
    scheduler, runner = Scheduler(), Runner(False)
    gate = admission(scheduler)
    with pytest.raises(ValueError, match="cleanup_unconfirmed"):
        gate.run(runner, STAGE, 5)
    assert scheduler.active and scheduler.releases == 0 and gate.unconfirmed_lease
    with pytest.raises(ValueError, match="authority_unavailable"):
        gate.run(runner, STAGE, 5)


def test_stage_and_authority_checked_before_acquisition():
    scheduler, runner = Scheduler(), Runner()
    with pytest.raises(ValueError, match="stage_mismatch"):
        admission(scheduler).run(runner, SimpleNamespace(profile_id="other"), 5)
    with pytest.raises(ValueError, match="authority_unavailable"):
        admission(scheduler, lambda: False).run(runner, STAGE, 5)
    assert scheduler.active is None and runner.calls == 0


@pytest.mark.parametrize("release_mode", ["confirmed", "malformed", "exception"])
def test_authority_lost_after_acquisition_never_invokes_runner(release_mode):
    authority = [True]

    class LosingAuthority(Scheduler):
        def acquire_background_cpu(self, *args, **kwargs):
            accepted = super().acquire_background_cpu(*args, **kwargs)
            authority[0] = False
            return accepted

        def release_background_cpu(self, lease_id, owner):
            assert self.active is not None and self.active[:2] == (lease_id, owner)
            if release_mode == "malformed":
                return {"released": True}
            if release_mode == "exception":
                raise RuntimeError("fixture release unavailable")
            return super().release_background_cpu(lease_id, owner)

    scheduler, runner = LosingAuthority(), Runner()
    gate = admission(scheduler, lambda: authority[0])
    with pytest.raises(ValueError, match="authority_unavailable"):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 0 and runner.authority_current is None
    if release_mode == "confirmed":
        assert scheduler.active is None and scheduler.releases == 1 and gate.unconfirmed_lease is None
    else:
        assert scheduler.active and scheduler.releases == 0 and gate.unconfirmed_lease is not None


def test_stale_capacity_identity_before_runner_is_not_released():
    class LosingCapacity(Scheduler):
        checks = 0

        def background_cpu_lease_current(self, *args):
            self.checks += 1
            return self.checks == 1 and super().background_cpu_lease_current(*args)

    scheduler, runner = LosingCapacity(), Runner()
    gate = admission(scheduler)
    with pytest.raises(ValueError, match="authority_unavailable"):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 0 and runner.authority_current is None
    assert scheduler.active and scheduler.releases == 0 and gate.unconfirmed_lease is not None


def test_authority_exception_before_runner_releases_exact_unused_lease():
    checks = 0

    def authority():
        nonlocal checks
        checks += 1
        if checks > 1:
            raise RuntimeError("fixture authority unavailable")
        return True

    scheduler, runner = Scheduler(), Runner()
    gate = admission(scheduler, authority)
    with pytest.raises(RuntimeError, match="fixture authority unavailable"):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 0 and runner.authority_current is None
    assert scheduler.active is None and scheduler.releases == 1 and gate.unconfirmed_lease is None


def test_runner_exception_preserves_unconfirmed_capacity():
    class FailingRunner(Runner):
        def __call__(self, stage, timeout):
            self.calls += 1
            assert self.authority_current() is True
            raise RuntimeError("fixture runner outcome unknown")

    scheduler, runner = Scheduler(), FailingRunner()
    gate = admission(scheduler)
    with pytest.raises(RuntimeError, match="fixture runner outcome unknown"):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 1 and runner.authority_current is None
    assert scheduler.active and scheduler.releases == 0 and gate.unconfirmed_lease is not None
    with pytest.raises(ValueError, match="authority_unavailable"):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 1


@pytest.mark.parametrize("terminated", [True, False])
def test_authority_loss_during_runner_requires_cleanup_before_release(terminated):
    authority = [True]

    class LosingRunner(Runner):
        def __call__(self, stage, timeout):
            self.calls += 1
            assert self.authority_current() is True
            authority[0] = False
            return {"status": "passed", "process_terminated": terminated}

    scheduler, runner = Scheduler(), LosingRunner()
    gate = admission(scheduler, lambda: authority[0])
    reason = "authority_unavailable" if terminated else "cleanup_unconfirmed"
    with pytest.raises(ValueError, match=reason):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 1 and runner.authority_current is None
    if terminated:
        assert scheduler.active is None and scheduler.releases == 1 and gate.unconfirmed_lease is None
    else:
        assert scheduler.active and scheduler.releases == 0 and gate.unconfirmed_lease is not None


def test_missing_scheduler_never_invokes_runner():
    runner = Runner()
    gate = admission(None)
    with pytest.raises(ValueError, match="capacity_unavailable"):
        gate.run(runner, STAGE, 5)
    assert runner.calls == 0 and runner.authority_current is None and gate.unconfirmed_lease is None
