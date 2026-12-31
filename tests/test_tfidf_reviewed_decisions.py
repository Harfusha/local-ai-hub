import json

from test_decision_teacher_training import _resign, _synthetic_manifest
from tools.model_training.select_decision_candidate import select
from tools.model_training.train_decision_classical import _canonical
from tools.model_training.train_decision_tfidf import train


def test_reviewed_abstentions_train_and_select_tfidf_on_dev(tmp_path):
    manifest = _synthetic_manifest(tmp_path)
    for row in manifest["examples"]:
        features = row["sample"]["input"]["features"]
        row["sample"]["input"]["text"] = f"synthetic {features['pressure']} entry{features['tokens']}"
    _resign(manifest)
    artifact, report = train(manifest, "context_budget")
    assert report["activation"] == "not_performed"
    assert report["test"]["confusion"]["ABSTAIN"]
    model_path, report_path = tmp_path / "model.json", tmp_path / "report.json"
    model_path.write_bytes(_canonical(artifact))
    report_path.write_text(json.dumps(report), encoding="utf-8")
    result = select(manifest, "context_budget", [{"artifact": model_path, "training": report_path}],
                    {"min_macro_f1": 0.0, "min_coverage": 0.0, "max_false_accept_rate": 1.0})
    assert result["selected_index"] == 0
    assert result["split"] == "dev"
    assert result["qualification"] == "not_performed"
