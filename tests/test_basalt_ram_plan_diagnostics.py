from dataclasses import replace

import pytest

from local_ai_hub.basalt_runtime import GIB, _safe_preparation_error, validate_plan
from tests.test_basalt_runtime import config, plan


@pytest.mark.parametrize(("cap", "available", "reason"), [
    (GIB, 20 * GIB, "native_plan_ram_cap_exceeded"),
    (10 * GIB, 8 * GIB, "native_plan_ram_reserve_low"),
])
def test_native_plan_reports_distinct_ram_rejection(cap, available, reason):
    with pytest.raises(RuntimeError) as failure:
        validate_plan(plan(), replace(config(), ram_cap_bytes=cap), available)
    safe = _safe_preparation_error("native_plan", failure.value)
    assert safe.preparation_stage == "native_plan"
    assert safe.preparation_reason == reason
    assert str(safe) == f"Basalt preparation stage=native_plan reason={reason}"
