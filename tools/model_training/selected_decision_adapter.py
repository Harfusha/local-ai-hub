"""Durable CPU Decision selection with atomic publication of a local candidate."""
import hashlib
import json
from pathlib import Path
import tempfile

from local_ai_hub.classical_decisions import LinearDecisionModel
from .orchestrator_adapters import _decision_manifest_identity
from .train_decision_classical import _canonical
from .train_selected_decision import train_selected


def _contract(manifest, *, role, output_dir, output_root, limits, seed=17, include_tfidf=False, include_stumps=False, include_mlp=False, include_hybrid=False, teacher_quality=None):
    digest = _decision_manifest_identity(manifest, role=role)
    if type(seed) is not int or seed < 0 or type(include_tfidf) is not bool or type(include_stumps) is not bool or type(include_mlp) is not bool or type(include_hybrid) is not bool:
        raise ValueError("invalid selection settings")
    root, destination = Path(output_root).resolve(), Path(output_dir).resolve()
    if destination == root or not destination.is_relative_to(root):
        raise ValueError("selection output must be below output_root")
    policy = {"role": role, "seed": seed, "limits": dict(limits), "include_tfidf": include_tfidf}
    if include_stumps:
        policy["include_stumps"] = True
    if include_mlp:
        policy["include_mlp"] = True
    if include_hybrid:
        policy["include_hybrid"] = True
    from .decision_training_admission import decision_training_admission
    from .teacher_evidence_identity import teacher_evidence_identity
    data_class = decision_training_admission(manifest, role, teacher_quality)
    evidence = teacher_evidence_identity(teacher_quality, data_class)
    binding = {"policy": policy, "output": str(destination)}
    if evidence is not None:
        binding["teacher_evidence_identity"] = evidence
    policy_sha = hashlib.sha256(_canonical(binding)).hexdigest()
    recipe = {"trainer": f"decision_selected:{role}", "kind": "decision_selected",
              "role": role, "seed": seed, "policy_sha256": policy_sha}
    return digest, recipe, policy, destination, root


def register_selected_decision(orchestrator, *, manifest, teacher_quality=None, **settings):
    """Keep approved rows in the worker, never in the durable job recipe."""
    snapshot = json.loads(_canonical(manifest))
    quality_snapshot = json.loads(_canonical(teacher_quality))
    digest, recipe, policy, destination, root = _contract(snapshot, teacher_quality=quality_snapshot, **settings)
    from .decision_training_admission import decision_training_admission
    from .teacher_evidence_identity import teacher_evidence_identity
    data_class = decision_training_admission(snapshot, policy["role"], quality_snapshot)
    evidence = teacher_evidence_identity(quality_snapshot, data_class)

    def run(job):
        if job.get("manifest_sha256") != digest or job.get("recipe") != recipe:
            raise ValueError("selected Decision job identity changed")
        if destination.resolve() != destination or not destination.is_relative_to(root):
            raise ValueError("selected Decision output path changed")
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix="decision-job-", dir=destination.parent) as tmp:
                staged = Path(tmp) / "candidate"
                result = train_selected(snapshot, policy["role"], policy["limits"], staged,
                    seed=policy["seed"], include_tfidf=policy["include_tfidf"], include_stumps=policy.get("include_stumps", False),
                    include_mlp=policy.get("include_mlp", False), include_hybrid=policy.get("include_hybrid", False),
                    teacher_quality=quality_snapshot)
                if not result["written"]:
                    raise ValueError("no Decision candidate passed development limits")
                staged.rename(destination)
        artifact, report = destination / "decision.json", destination / "training.json"
        if destination.is_symlink() or artifact.is_symlink() or report.is_symlink():
            raise ValueError("selected Decision outputs cannot be symlinks")
        raw = artifact.read_bytes()
        report_bytes = report.read_bytes()
        receipt = json.loads(report_bytes)
        artifact_sha = hashlib.sha256(raw).hexdigest()
        if (receipt.get("data_class") != data_class or receipt.get("teacher_evidence_identity") != evidence
                or receipt.get("selection_policy") != policy or receipt.get("dataset_manifest_sha256") != digest
                or receipt.get("artifact_sha256") != artifact_sha or receipt.get("role") != policy["role"]
                or receipt.get("qualification") != "training_only_not_qualified"
                or receipt.get("activation") != "not_performed"
                or receipt.get("candidate_selection", {}).get("selected_index") is None):
            raise ValueError("selected Decision output identity mismatch")
        model = LinearDecisionModel.from_dict(json.loads(raw))
        if model.role != policy["role"]:
            raise ValueError("selected Decision artifact role mismatch")
        return {"artifact_sha256": artifact_sha, "report_sha256": hashlib.sha256(report_bytes).hexdigest(),
                "qualified": False, "activated": False}

    orchestrator.register(recipe["trainer"], run)
    return recipe


def enqueue_selected_decision(orchestrator, job_id, *, manifest, **settings):
    digest, recipe, *_ = _contract(manifest, **settings)
    return orchestrator.enqueue(job_id, recipe, digest)
