from __future__ import annotations

from types import SimpleNamespace

import pytest

from local_ai_hub import monotonic_deadline
from local_ai_hub.monotonic_deadline import DeadlineExceededError, MonotonicDeadline, current_deadline, deadline_scope


@pytest.fixture
def clock(monkeypatch):
    clock = SimpleNamespace(now=4096.0)
    monkeypatch.setattr(monotonic_deadline, "time", SimpleNamespace(monotonic=lambda: clock.now))
    return clock


def test_monotonic_deadline_from_timeout(clock):
    dl = MonotonicDeadline.from_timeout(0.1)
    assert not dl.is_expired
    assert dl.remaining_seconds == pytest.approx(0.1, abs=1e-12)
    dl.check("test_op")

    clock.now += 0.11
    assert dl.is_expired
    assert dl.remaining_seconds == 0.0
    with pytest.raises(DeadlineExceededError, match="test_op exceeded monotonic deadline"):
        dl.check("test_op")


def test_monotonic_deadline_from_deadline(clock):
    target = clock.now + 0.05
    dl = MonotonicDeadline.from_deadline(target)
    assert not dl.is_expired
    assert dl.deadline == target

    clock.now = target
    assert dl.is_expired


def test_monotonic_deadline_infinite_timeout():
    dl = MonotonicDeadline.from_timeout(None)
    assert not dl.is_expired
    assert dl.remaining_seconds == float("inf")
    assert dl.remaining_or_default(5.0) == 5.0
    dl.check("infinite_op")


def test_monotonic_deadline_invalid_types():
    with pytest.raises(ValueError, match="timeout_seconds must be a finite float"):
        MonotonicDeadline.from_timeout("10")

    with pytest.raises(ValueError, match="timeout_seconds must be a finite float"):
        MonotonicDeadline.from_timeout(True)

    with pytest.raises(ValueError, match="deadline must be a finite float"):
        MonotonicDeadline.from_deadline("10")


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_explicit_nonfinite_deadlines_are_rejected(value):
    with pytest.raises(ValueError, match="finite"):
        MonotonicDeadline.from_timeout(value)
    with pytest.raises(ValueError, match="finite"):
        MonotonicDeadline.from_deadline(value)


def test_nested_scope_never_extends_parent_and_restores_context(clock):
    parent = MonotonicDeadline.from_timeout(2)
    assert current_deadline() is None
    with deadline_scope(parent):
        with deadline_scope(MonotonicDeadline.from_timeout(30)) as effective:
            assert effective is parent
        child = MonotonicDeadline.from_timeout(1)
        with pytest.raises(RuntimeError), deadline_scope(child):
            assert current_deadline() is child
            raise RuntimeError("stop")
        assert current_deadline() is parent
    assert current_deadline() is None
