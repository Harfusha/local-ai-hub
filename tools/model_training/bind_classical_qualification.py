"""Bind classical qualification to its training receipt and CPU artifact."""
import hashlib
import json
from pathlib import Path

from local_ai_hub.classical_decisions import LinearDecisionModel
from local_ai_hub.tfidf_decisions import qualification_features
from local_ai_hub.qualification_metrics import decision_promotion_ready
from .artifact_identity import artifact_bundle_sha256
from .qualification import qualify_candidate
from .train_decision_classical import _validated_rows


def _contains_synthetic(manifest: dict) -> bool:
    for row in manifest["examples"]:
        provenance = row["sample"].get("provenance", {})
        source = provenance.get("source", "")
        if (provenance.get("synthetic") is True or provenance.get("evidence_class") == "synthetic-fixture"
                or isinstance(source, str) and source.casefold().startswith("synthetic")):
            return True
    return False


def _require_forward_evidence(manifest: dict) -> None:
    if manifest.get("split_policy") != "forward_available_v1":
        raise ValueError("operator-reviewed qualification requires forward-available splits")


def bind(manifest: dict, training_path: Path, artifact_path: Path, baseline_path: Path, config_path: Path,
         *, evidence_class: str = "unverified") -> dict:
    if evidence_class not in {"unverified", "synthetic-fixture", "operator-reviewed-local"}:
        raise ValueError("unsupported evidence class")
    config = json.loads(config_path.read_text(encoding="utf-8"))
    role = config["role"]
    validated, options, _ = _validated_rows(manifest, role)
    if evidence_class == "operator-reviewed-local":
        if _contains_synthetic(manifest):
            raise ValueError("synthetic data cannot qualify for operator-reviewed activation")
        _require_forward_evidence(manifest)
    labels = {row["record_id"]: item["label"] if item["label"] is not None else "ABSTAIN"
              for row, item in zip(manifest["examples"], validated, strict=True)}
    training = json.loads(training_path.read_text(encoding="utf-8"))
    artifact_bytes = artifact_path.read_bytes()
    artifact_hash = hashlib.sha256(artifact_bytes).hexdigest()
    if (training.get("role") != role or training.get("dataset_manifest_sha256") != manifest["sha256"]
            or training.get("artifact_sha256") != artifact_hash
            or training.get("qualification") != "training_only_not_qualified"
            or training.get("activation") != "not_performed"):
        raise ValueError("training receipt does not match artifact and approved manifest")
    from .teacher_evidence_identity import validate_teacher_evidence_identity
    teacher_evidence = validate_teacher_evidence_identity(training.get("teacher_evidence_identity"), training.get("data_class"))
    if evidence_class == "operator-reviewed-local" and training.get("data_class") != evidence_class:
        raise ValueError("reviewed qualification requires reviewed training evidence")
    if evidence_class == "synthetic-fixture" and training.get("data_class") != evidence_class:
        raise ValueError("synthetic qualification requires synthetic training evidence")
    model = LinearDecisionModel.from_dict(json.loads(artifact_bytes))
    for split, filename in config["splits"].items():
        split_rows = [json.loads(line) for line in (config_path.parent / filename).read_text(encoding="utf-8").splitlines() if line.strip()]
        expected = {(row["record_id"], row["group_id"], labels[row["record_id"]])
                    for row in manifest["examples"] if row["split"] == split}
        if len(split_rows) != len(expected) or {(r["id"], r["group_id"], r["label"]) for r in split_rows} != expected:
            raise ValueError("qualification splits differ from training manifest")
    test = {row["record_id"]: row for row in manifest["examples"] if row["split"] == "test"}
    baseline_bytes = baseline_path.read_bytes()
    baseline = LinearDecisionModel.from_dict(json.loads(baseline_bytes))
    for name, predictor, digest in (("baseline", baseline, hashlib.sha256(baseline_bytes).hexdigest()),
                                    ("candidate", model, artifact_hash)):
        cases = config[name]["cases"]
        if (predictor.role != role or set(predictor.options) != set(options) or len(predictor.options) != len(options)
                or len(cases) != len(test)
                or {case["id"] for case in cases} != set(test) or config[name]["model"]["artifact_sha256"] != digest):
            raise ValueError(f"{name} evidence does not match artifact and test split")
        for case in cases:
            row = test[case["id"]]
            prediction = predictor.predict(qualification_features(predictor, row["sample"]), row["sample"]["allowed_options"])
            if (case["expected"] != labels[row["record_id"]] or case["prediction"] != prediction.suggestion
                    or case.get("confidence") != prediction.probability
                    or case.get("abstained", False) != (prediction.suggestion is None)):
                raise ValueError(f"{name} case does not match CPU inference")
    result = qualify_candidate(role=role, splits={k: config_path.parent / v for k, v in config["splits"].items()},
                               baseline_report=config["baseline"], candidate_report=config["candidate"],
                               thresholds=config["thresholds"], contract_version=config["contract_version"],
                               legal_options=config["legal_options"])
    versions = {row["sample"]["contract_version"] for row in manifest["examples"]}
    if versions != {config["contract_version"]} or options != config["legal_options"]:
        raise ValueError("qualification contract differs from manifest")
    result["decision_contract"]["legal_options"] = sorted(options)
    result["provenance"].update({
        "training_run_sha256": hashlib.sha256(training_path.read_bytes()).hexdigest(),
        "candidate_artifact_bundle_sha256": artifact_bundle_sha256({artifact_path.name: artifact_hash}),
        "trainer": "decision_classical", "dataset_manifest_sha256": manifest["sha256"],
        "evidence_class": evidence_class, "teacher_evidence_identity": teacher_evidence,
    })
    result["activation_eligible"] = (evidence_class == "operator-reviewed-local"
                                     and result["recommendation"] == "shadow_candidate"
                                     and decision_promotion_ready(result))
    encoded = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    result["qualification_id"] = hashlib.sha256(encoded).hexdigest()
    return result


if __name__ == "__main__":
    import argparse
    from .qualification import write_manifest

    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("manifest", "training", "artifact", "baseline", "config", "output"):
        parser.add_argument(f"--{name}", type=Path, required=True)
    parser.add_argument("--evidence-class", default="unverified",
                        choices=("unverified", "synthetic-fixture", "operator-reviewed-local"))
    args = parser.parse_args()
    write_manifest(args.output, bind(json.loads(args.manifest.read_text(encoding="utf-8")),
                                   args.training, args.artifact, args.baseline, args.config, evidence_class=args.evidence_class))
