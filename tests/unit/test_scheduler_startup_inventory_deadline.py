from __future__ import annotations

import time

from local_ai_hub.scheduler import _STARTUP_INVENTORY_TIMEOUT_SECONDS, _startup_loaded_model_details


def test_startup_inventory_uses_one_bounded_forced_refresh_deadline() -> None:
    calls: list[tuple[float | None, bool | None]] = []

    class Runtime:
        def loaded_model_inventory(self, *, deadline: float, force_refresh: bool) -> dict[str, object]:
            calls.append((deadline, force_refresh))
            return {
                "complete": True,
                "models": [
                    {"name": "resident", "context_length": 8192},
                    "invalid-row",
                ],
            }

    started = time.monotonic()
    rows = _startup_loaded_model_details(Runtime())
    elapsed = time.monotonic() - started

    assert len(calls) == 1
    deadline, force_refresh = calls[0]
    assert deadline is not None
    assert started < deadline <= started + _STARTUP_INVENTORY_TIMEOUT_SECONDS + 0.1
    assert force_refresh is True
    assert rows == [{"name": "resident", "context_length": 8192}]
    assert elapsed < 0.1


def test_incomplete_startup_inventory_is_not_adopted() -> None:
    class Runtime:
        def loaded_model_inventory(self, *, deadline: float, force_refresh: bool) -> dict[str, object]:
            return {
                "complete": False,
                "models": [{"name": "possibly-resident", "context_length": 8192}],
            }

    assert _startup_loaded_model_details(Runtime()) == []


def test_startup_details_fallback_receives_the_same_finite_deadline() -> None:
    deadlines: list[float | None] = []

    class Runtime:
        def loaded_model_details(self, *, deadline: float) -> list[dict[str, object]]:
            deadlines.append(deadline)
            return [{"name": "resident", "context_length": 8192}]

    started = time.monotonic()
    rows = _startup_loaded_model_details(Runtime())

    assert len(deadlines) == 1
    assert started < deadlines[0] <= started + _STARTUP_INVENTORY_TIMEOUT_SECONDS + 0.1
    assert rows == [{"name": "resident", "context_length": 8192}]
