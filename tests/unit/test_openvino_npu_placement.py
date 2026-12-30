from __future__ import annotations

import copy
from typing import Any

import pytest

from local_ai_hub.openvino_npu_placement import (
    exact_openvino51,
    is_openvino51,
    npu_placement_matches,
    observe_openvino51_npu,
)


EXACT_VERSION = "2026.5.1-23908-ab249a03430-releases/2026/5.1"


class FakeCore:
    def __init__(
        self,
        *,
        available_devices: Any = ("CPU", "NPU.0"),
        plugin_devices: Any = ("3720",),
        architectures: dict[str, Any] | None = None,
        names: dict[str, Any] | None = None,
    ) -> None:
        self.available_devices = available_devices
        self.properties = {
            ("NPU", "AVAILABLE_DEVICES"): plugin_devices,
            ("NPU", "DEVICE_ARCHITECTURE"): "3720",
            ("NPU.0", "DEVICE_ARCHITECTURE"): "3720",
            ("NPU", "FULL_DEVICE_NAME"): "Intel(R) AI Boost",
            ("NPU.0", "FULL_DEVICE_NAME"): "Intel(R) AI Boost",
        }
        if architectures is not None:
            for device, value in architectures.items():
                self.properties[(device, "DEVICE_ARCHITECTURE")] = value
        if names is not None:
            for device, value in names.items():
                self.properties[(device, "FULL_DEVICE_NAME")] = value

    def get_property(self, device: str, name: str) -> Any:
        return self.properties[(device, name)]


@pytest.mark.parametrize("devices, selector", [
    (("CPU", "NPU"), "NPU"),
    (("CPU", "NPU.0"), "NPU.0"),
])
def test_exact_openvino51_records_one_physical_3720_npu(devices, selector) -> None:
    core = FakeCore(available_devices=devices)

    placement = observe_openvino51_npu(core, EXACT_VERSION)

    assert placement == {
        "schema": "openvino-2026.5.1-npu3720-placement/1",
        "runtime_version": EXACT_VERSION,
        "requested_device": "NPU",
        "device_selector": selector,
        "plugin_device_ids": ["3720"],
        "architecture": "3720",
        "device_name": "Intel(R) AI Boost",
    }
    assert npu_placement_matches(EXACT_VERSION, ["NPU.0"], placement)
    assert exact_openvino51(EXACT_VERSION)
    assert is_openvino51(EXACT_VERSION)


@pytest.mark.parametrize("version", [
    "2026.5.1",
    "2026.5.1-23908-other-build",
    "2026.5.1-23908-ab249a03430-releases/2026/5.0",
])
def test_nearby_openvino51_versions_cannot_claim_qualified_placement(version: str) -> None:
    assert is_openvino51(version)
    assert not exact_openvino51(version)
    with pytest.raises(RuntimeError, match="Unqualified OpenVINO NPU runtime version"):
        observe_openvino51_npu(FakeCore(), version)
    assert not npu_placement_matches(version, ["NPU.0"], None)


@pytest.mark.parametrize("devices", [
    ("CPU",),
    ("CPU", "NPU", "NPU.0"),
    ("CPU", "NPU.0", "NPU.0"),
    ("CPU", 7),
    "CPU,NPU.0",
])
def test_ambiguous_or_malformed_device_inventory_is_rejected(devices: Any) -> None:
    with pytest.raises(RuntimeError, match="Invalid OpenVINO device inventory|OpenVINO NPU is not a unique physical device"):
        observe_openvino51_npu(FakeCore(available_devices=devices), EXACT_VERSION)


@pytest.mark.parametrize("core", [
    FakeCore(plugin_devices=("3720", "3720")),
    FakeCore(plugin_devices=("3700",)),
    FakeCore(architectures={"NPU.0": "3700"}),
    FakeCore(names={"NPU.0": "Other NPU"}),
    FakeCore(names={"NPU": "\x00bad"}),
    FakeCore(names={"NPU": " "}),
    FakeCore(names={"NPU": "x" * 161}),
])
def test_wrong_plugin_identity_or_device_metadata_is_rejected(core: FakeCore) -> None:
    with pytest.raises(RuntimeError):
        observe_openvino51_npu(core, EXACT_VERSION)


def test_compiled_device_receipt_requires_exact_raw_npu_dot_zero_and_unmodified_proof() -> None:
    placement = observe_openvino51_npu(FakeCore(), EXACT_VERSION)

    assert npu_placement_matches(EXACT_VERSION, ["NPU.0"], placement)
    for execution_devices in (["NPU"], ["CPU"], ("NPU.0",), ["NPU.0", "CPU"]):
        assert not npu_placement_matches(EXACT_VERSION, execution_devices, placement)

    for field, altered in (
        ("runtime_version", "2026.5.1"),
        ("device_selector", "NPU.1"),
        ("plugin_device_ids", ["3700"]),
        ("architecture", "3700"),
        ("device_name", ""),
        ("device_name", "x" * 161),
        ("device_name", "\x00bad"),
    ):
        tampered = copy.deepcopy(placement)
        tampered[field] = altered
        assert not npu_placement_matches(EXACT_VERSION, ["NPU.0"], tampered)

    extra_field = copy.deepcopy(placement)
    extra_field["cpu_fallback"] = True
    assert not npu_placement_matches(EXACT_VERSION, ["NPU.0"], extra_field)


def test_legacy_openvino31_keeps_the_existing_npu_contract() -> None:
    assert not is_openvino51("2026.3.1")
    assert npu_placement_matches("2026.3.1", ["NPU"], None)
    assert not npu_placement_matches("2026.3.1", ["NPU.0"], None)
    assert not npu_placement_matches("2026.3.1", ["NPU"], {})
