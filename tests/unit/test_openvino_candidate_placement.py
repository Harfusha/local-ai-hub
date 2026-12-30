from __future__ import annotations

from typing import Any

import pytest

from local_ai_hub.laya_candidates import _dispatch_hash, _valid_execution_receipt
from local_ai_hub.openvino_npu_placement import observe_openvino51_npu


EXACT_VERSION = "2026.5.1-23908-ab249a03430-releases/2026/5.1"
INPUT_DIGEST = "a" * 64


class FakeCore:
    available_devices = ("CPU", "NPU.0")

    def get_property(self, device: str, name: str) -> Any:
        return {
            ("NPU", "AVAILABLE_DEVICES"): ["3720"],
            ("NPU", "DEVICE_ARCHITECTURE"): "3720",
            ("NPU.0", "DEVICE_ARCHITECTURE"): "3720",
            ("NPU", "FULL_DEVICE_NAME"): "Intel(R) AI Boost",
            ("NPU.0", "FULL_DEVICE_NAME"): "Intel(R) AI Boost",
        }[(device, name)]


def _runtime(placement: dict[str, Any]) -> dict[str, Any]:
    category = "repo_context"
    suggestion = {"source": "indexed"}
    runtime = {
        "provider": "openvino",
        "device": "NPU",
        "device_class": "npu",
        "parameter_device": "NPU",
        "runtime_version": EXACT_VERSION,
        "device_name": placement["device_name"],
        "model_id": "qualified-model",
        "revision": "revision-1",
        "model_digest": "b" * 64,
        "tokenizer_digest": "c" * 64,
    }
    runtime["execution_receipt"] = {
        "schema": "laya-npu-dispatch/1",
        "decision_id": "decision-1",
        "category": category,
        "suggestion": suggestion,
        "execution_devices": ["NPU"],
        "native_execution_devices": ["NPU.0"],
        "npu_placement": placement,
        **{field: runtime[field] for field in (
            "model_id", "revision", "model_digest", "tokenizer_digest",
            "provider", "device", "runtime_version",
        )},
        "input_sha256": INPUT_DIGEST,
        "result_sha256": _dispatch_hash({"category": category, "suggestion": suggestion}),
    }
    return runtime


def test_candidate_receipt_accepts_exact_openvino51_physical_placement() -> None:
    placement = observe_openvino51_npu(FakeCore(), EXACT_VERSION)
    runtime = _runtime(placement)

    assert _valid_execution_receipt(
        runtime, "decision-1", "repo_context", {"source": "indexed"}, INPUT_DIGEST,
    )


@pytest.mark.parametrize("mutation", ["cpu", "plugin_id", "device_name", "runtime_version"])
def test_candidate_receipt_rejects_tampered_openvino51_placement(mutation: str) -> None:
    placement = observe_openvino51_npu(FakeCore(), EXACT_VERSION)
    runtime = _runtime(placement)
    receipt = runtime["execution_receipt"]
    if mutation == "cpu":
        receipt["native_execution_devices"] = ["CPU"]
    elif mutation == "plugin_id":
        receipt["npu_placement"]["plugin_device_ids"] = ["3700"]
    elif mutation == "device_name":
        receipt["npu_placement"]["device_name"] = "Different device"
    else:
        runtime["runtime_version"] = "2026.5.1"
        receipt["runtime_version"] = "2026.5.1"

    assert not _valid_execution_receipt(
        runtime, "decision-1", "repo_context", {"source": "indexed"}, INPUT_DIGEST,
    )


def test_legacy_candidate_receipt_keeps_openvino31_logical_npu_contract() -> None:
    placement = observe_openvino51_npu(FakeCore(), EXACT_VERSION)
    runtime = _runtime(placement)
    runtime["runtime_version"] = "2026.3.1"
    receipt = runtime["execution_receipt"]
    receipt["runtime_version"] = "2026.3.1"
    receipt.pop("native_execution_devices")
    receipt.pop("npu_placement")

    assert _valid_execution_receipt(
        runtime, "decision-1", "repo_context", {"source": "indexed"}, INPUT_DIGEST,
    )
