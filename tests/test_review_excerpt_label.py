"""The prompt and evidence checker must agree about unnamed source excerpts."""
from types import SimpleNamespace

import pytest

from local_ai_hub.service_delegation import ServiceDelegationMixin


@pytest.mark.parametrize("paths", [[], ["parser.py"]])
def test_review_declares_input_label_only_for_unnamed_excerpts(paths):
    captured = {}

    def delegate(payload):
        captured.update(payload)
        return {"success": False}

    service = SimpleNamespace(delegate=delegate)
    ServiceDelegationMixin.review(service, {"code": "def head(items):\n    return items[0]", "changed_paths": paths})
    assert ('Set citation.path to "input"' in captured["task"]) == (not paths)
