import time
from types import SimpleNamespace

import pytest

from local_ai_hub.magnitude_provider import MagnitudeProvider


def test_prepare_never_closes_another_jobs_service(monkeypatch):
    route = SimpleNamespace(model="nemo95", context=4096, kv="native",
                            vram_cap_bytes=1024, vram_reserve_mib=1)
    grant = SimpleNamespace(context_tokens=4096, kv="native", model_budget_bytes=512,
                            reserve_bytes=1024**2, valid=lambda: True)
    monkeypatch.setattr("local_ai_hub.magnitude_provider.current_native_capacity_grant",
                        lambda model: grant)
    provider = MagnitudeProvider(route)
    existing_service = object()
    provider.service = existing_service
    with pytest.raises(PermissionError, match="already owned"):
        provider.prepare("nemo95", deadline=time.monotonic() + 10, should_stop=None,
                         post_unload_admission=lambda: {"state": "admitted"})
    assert provider.service is existing_service
