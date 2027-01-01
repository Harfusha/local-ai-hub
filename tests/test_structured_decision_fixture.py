import json

import pytest

from tools.model_training.structured_decision_fixture import retrieval_scenarios, scenarios, structured_manifest
from tools.model_training.train_decision_classical import train_manifest
from tools.model_training.train_decision_tfidf import train


@pytest.mark.parametrize("kwargs", [{"groups": 49}, {"groups": 0}, {"seed": -1}])
def test_invalid_fixture_bounds(kwargs):
    with pytest.raises(ValueError):
        list(scenarios(**kwargs))


def test_scenarios_are_reproducible_grouped_and_have_no_target_tokens():
    rows = list(scenarios())
    assert rows == list(scenarios())
    assert rows != list(scenarios(seed=18))
    assert {label for _, label in rows} == {None, "compact", "standard", "expanded"}
    for (sample, _), (variant, _) in zip(rows[::2], rows[1::2], strict=True):
        assert sample["group_id"] == variant["group_id"]
        assert sample["input"]["features"] != variant["input"]["features"]
    for sample, _ in rows:
        serialized = json.dumps(sample["input"]).lower()
        assert not any(option in serialized for option in sample["allowed_options"])


def test_retrieval_signals_do_not_contain_target_labels():
    rows = list(retrieval_scenarios())
    assert rows == list(retrieval_scenarios())
    assert {label for _, label in rows} == {None, "ast_graph", "hybrid", "lexical_bm25", "dense_rag"}
    for sample, _ in rows:
        assert not any(option in json.dumps(sample["input"]) for option in sample["allowed_options"])


def test_structured_fixture_trains_both_cpu_candidates(tmp_path):
    manifest = structured_manifest(tmp_path)
    assert len(manifest["examples"]) == 96
    groups = {}
    for row in manifest["examples"]:
        group = row["sample"]["group_id"]
        assert groups.setdefault(group, row["split"]) == row["split"]
    assert set(groups.values()) == {"train", "dev", "test"}
    for trainer in (train_manifest, train):
        artifact, report = trainer(manifest, role="context_budget", seed=17, evaluate_test=False)
        assert artifact
        assert report["qualification"] == "training_only_not_qualified"
