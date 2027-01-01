"""Synthetic-only tests for cross-hardware vector screening."""
import copy
import hashlib
import json

import pytest

from tools.model_training.nomic_cross_hardware import compare_nomic_cross_hardware, main


def fixture():
    corpus = [{"case_id": "q1", "text": "Synthetic query one"},
              {"case_id": "q2", "text": "Synthetic query two"}]
    raw = json.dumps(corpus, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    corpus_sha = hashlib.sha256(raw.encode()).hexdigest()
    identity = {"artifact_sha256": "a" * 64, "runtime_sha256": "b" * 64,
                "hardware_sha256": "c" * 64, "device": "cpu", "dimension": 256}
    cpu = {"schema": "nomic-query-vectors.v1", "identity": identity,
           "corpus_sha256": corpus_sha, "evidence_class": "synthetic-fixture",
           "cases": [{"case_id": row["case_id"], "vector": [1.0, 0.0] + [0.0] * 254}
                     for row in corpus]}
    cuda = copy.deepcopy(cpu)
    cuda["identity"].update(device="cuda:0", runtime_sha256="d" * 64, hardware_sha256="e" * 64)
    tolerances = {"cosine_distance": 0.001, "max_absolute": 0.02, "l2_distance": 0.03}
    return dict(corpus=corpus, cpu_report=cpu, cuda_report=cuda, tolerances=tolerances)


def test_identical_and_small_drift_are_content_bound_without_activation():
    args = fixture()
    args["cuda_report"]["cases"].reverse()
    args["cuda_report"]["cases"][0]["vector"][1] = 0.01
    result = compare_nomic_cross_hardware(**args)
    assert result["status"] == "within_tolerance"
    assert result["summary"]["max_absolute"]["max"] == 0.01
    assert result["cases"][0]["case_id"] == "q1"
    assert result["activation_allowed"] is False
    assert result["qualification_receipt_issued"] is False
    json.dumps(result, allow_nan=False)
    args["cuda_report"]["cases"][0]["vector"][1] = 0.5
    changed = compare_nomic_cross_hardware(**args)
    assert changed["status"] == "drift_exceeded"
    assert changed["report_sha256"]["cuda"] != result["report_sha256"]["cuda"]


@pytest.mark.parametrize("change", ["artifact", "device", "dimension", "corpus", "missing",
                                   "duplicate", "unknown", "short", "zero", "nan", "inf", "bool"])
def test_reject_invalid_evidence(change):
    args = fixture()
    report = args["cuda_report"]
    if change == "artifact":
        report["identity"]["artifact_sha256"] = "f" * 64
    elif change == "device":
        report["identity"]["device"] = "cpu"
    elif change == "dimension":
        report["identity"]["dimension"] = 768
    elif change == "corpus":
        args["corpus"][0]["text"] += " changed"
    elif change == "missing":
        report["cases"].pop()
    elif change == "duplicate":
        report["cases"][1]["case_id"] = "q1"
    elif change == "unknown":
        report["cases"][1]["case_id"] = "other"
    elif change == "short":
        report["cases"][0]["vector"].pop()
    elif change == "zero":
        report["cases"][0]["vector"][0] = 0
    else:
        report["cases"][0]["vector"][0] = {"nan": float("nan"), "inf": float("inf"), "bool": True}[change]
    with pytest.raises(ValueError):
        compare_nomic_cross_hardware(**args)


@pytest.mark.parametrize("limits", [{}, {"cosine_distance": 3, "max_absolute": 1, "l2_distance": 1},
                                    {"cosine_distance": 0, "max_absolute": -1, "l2_distance": 1},
                                    {"cosine_distance": 0, "max_absolute": float("nan"), "l2_distance": 1}])
def test_reject_invalid_tolerances(limits):
    args = fixture()
    args["tolerances"] = limits
    with pytest.raises(ValueError):
        compare_nomic_cross_hardware(**args)


def test_cli_strict_json(tmp_path, capsys):
    args = fixture()
    flags = []
    for key, value in args.items():
        path = tmp_path / (key + ".json")
        path.write_text(json.dumps(value), encoding="utf-8")
        flags.extend(["--" + key.replace("_", "-"), str(path)])
    assert main(flags) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "within_tolerance"
    (tmp_path / "corpus.json").write_text('{"a":1,"a":2}', encoding="utf-8")
    assert main(flags) == 2
    assert "duplicate JSON key" in capsys.readouterr().err
