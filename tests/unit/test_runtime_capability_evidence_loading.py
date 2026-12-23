from unittest.mock import patch

import pytest

from local_ai_hub.app_runtime import AppRuntimeMixin
from local_ai_hub.inprocess_transport import InProcessTransport


@pytest.mark.parametrize(
    ("module", "constructor"),
    [
        ("local_ai_hub.app_runtime", AppRuntimeMixin),
        ("local_ai_hub.inprocess_transport", InProcessTransport),
    ],
)
def test_runtime_startup_defers_historical_capability_evidence(module, constructor):
    # Stop before startup can initialize state or probe a provider.
    with patch(module + ".load_config", side_effect=RuntimeError("stop")) as load:
        with pytest.raises(RuntimeError, match="stop"):
            constructor("synthetic.toml")
    load.assert_called_once_with("synthetic.toml", include_capability_evidence=False)
