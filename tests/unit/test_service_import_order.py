import subprocess
import sys

import pytest


@pytest.mark.parametrize("first", [
    "services", "service_bounded_assist", "service_commands", "service_context",
    "service_coordination", "service_delegation", "service_generation",
    "service_repository", "service_review",
])
def test_service_mixins_import_before_services(first):
    script = (
        "import importlib; "
        f"importlib.import_module('local_ai_hub.{first}'); "
        "from local_ai_hub.service_delegation import ServiceDelegationMixin; "
        "from local_ai_hub.services import LocalAIServices; "
        "assert issubclass(LocalAIServices, ServiceDelegationMixin)"
    )
    subprocess.run([sys.executable, "-c", script], check=True, timeout=30)
