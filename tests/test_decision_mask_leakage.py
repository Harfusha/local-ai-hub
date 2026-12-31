import copy

import pytest

from test_train_decision_classical import _manifest
from tools.model_training.train_decision_classical import _canonical, _sha256, _validated_rows


@pytest.mark.parametrize("change", ["mask", "version", "near"])
def test_related_inputs_cannot_cross_splits_with_changed_contract(change):
    manifest = _manifest()
    train = manifest["examples"][0]["sample"]
    dev = manifest["examples"][8]["sample"]
    dev["input"]["features"] = copy.deepcopy(train["input"]["features"])
    if change == "mask":
        dev["allowed_options"].append("extended")
    elif change == "version":
        dev["contract_version"] = "another-version"
    else:
        dev["allowed_options"].append("extended")
        dev["input"]["features"]["tokens"] += 0.01
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = _sha256(_canonical(body))
    with pytest.raises(ValueError, match="near-duplicate decision features cross"):
        _validated_rows(manifest, "context_budget")


def test_different_masks_in_same_split_are_allowed():
    manifest = _manifest()
    first, second = (row["sample"] for row in manifest["examples"][:2])
    second["input"]["features"] = copy.deepcopy(first["input"]["features"])
    second["allowed_options"].append("extended")
    body = {key: value for key, value in manifest.items() if key != "sha256"}
    manifest["sha256"] = _sha256(_canonical(body))
    rows, _, _ = _validated_rows(manifest, "context_budget")
    assert rows[0]["features"] == rows[1]["features"]
