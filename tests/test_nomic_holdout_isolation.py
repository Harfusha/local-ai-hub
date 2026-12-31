import hashlib
import json

import pytest

from test_qualify_nomic_export import paired
from tools.model_training.nomic_holdout_isolation import _check_text_overlap
from tools.model_training.qualify_nomic_export import measure_nomic_export


@pytest.mark.parametrize("left,right,reason", [
    (["search_query: Café  Example"], ["café example"], "exact"),
    (["the quick brown fox jumps over the lazy dog"],
     ["the quick brown fox jumps over the lazy dog!"], "near-duplicate"),
])
def test_text_leakage_across_roles_is_rejected(left, right, reason):
    with pytest.raises(ValueError, match=reason):
        _check_text_overlap(left, right)


def test_group_and_source_provenance_are_bound_to_training(paired):
    provenance = json.loads(paired["holdout_provenance_raw"])
    first = next(iter(provenance["documents"].values()))
    first["group_id"] = "project-train"
    with pytest.raises(ValueError, match="group or source leakage"):
        measure_nomic_export(**{**paired, "holdout_provenance_raw": json.dumps(provenance).encode()})

    provenance = json.loads(paired["holdout_provenance_raw"])
    provenance["dataset_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="does not bind"):
        measure_nomic_export(**{**paired, "holdout_provenance_raw": json.dumps(provenance).encode()})


def test_changed_training_input_and_text_overlap_are_rejected(paired):
    dataset = json.loads(paired["dataset_raw"])
    dataset["cases"][0]["text"] = "query about project-train"
    raw = json.dumps(dataset).encode()
    provenance = json.loads(paired["holdout_provenance_raw"])
    provenance["dataset_sha256"] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(ValueError, match="exact text leakage"):
        measure_nomic_export(**{**paired, "dataset_raw": raw, "holdout_provenance_raw": json.dumps(provenance).encode()})

    paired["training_dataset"].write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="bytes do not match"):
        measure_nomic_export(**paired)
