"""Train CPU candidates, select on dev only, then evaluate the winner on test."""
import argparse
import json
from pathlib import Path
import tempfile

from .select_decision_candidate import select
from .train_decision_stumps import StumpCandidateUnavailable
from .train_decision_mlp import MlpCandidateUnavailable
from .train_decision_classical import train_manifest, write_artifact, write_report
from .train_decision_tfidf import train as train_tfidf


def train_selected(manifest, role, limits, output_dir, *, seed=17, include_tfidf=False, include_stumps=False, include_mlp=False, include_hybrid=False, teacher_quality=None):
    """Write an unqualified winner only if it passes the explicit dev limits."""
    from .decision_training_admission import decision_training_admission
    decision_training_admission(manifest, role, teacher_quality)
    output = Path(output_dir)
    artifact_path, report_path = output / "decision.json", output / "training.json"
    if artifact_path.exists() or report_path.exists() or artifact_path.is_symlink() or report_path.is_symlink():
        raise FileExistsError("decision output already exists")
    trainers = [("typed", lambda evaluate: train_manifest(manifest, role=role, seed=seed, evaluate_test=evaluate, teacher_quality=teacher_quality))]
    if include_tfidf:
        trainers.append(("tfidf", lambda evaluate: train_tfidf(manifest, role, seed, evaluate_test=evaluate, teacher_quality=teacher_quality)))
    if include_stumps:
        from .train_decision_stumps import train as train_stumps
        trainers.append(("stumps", lambda evaluate: train_stumps(manifest, role, seed, evaluate_test=evaluate, teacher_quality=teacher_quality)))
    if include_mlp:
        from .train_decision_mlp import train as train_mlp
        trainers.append(("mlp", lambda evaluate: train_mlp(manifest, role, seed, evaluate_test=evaluate, teacher_quality=teacher_quality)))
    if include_hybrid:
        from .train_decision_hybrid import train as train_hybrid
        trainers.append(("hybrid", lambda evaluate: train_hybrid(manifest, role, seed, evaluate_test=evaluate, teacher_quality=teacher_quality)))
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="decision-selection-", dir=output) as temporary:
        candidates = []
        digests, active, unavailable = [], [], []
        for index, (name, trainer) in enumerate(trainers):
            try:
                artifact, report = trainer(False)
            except (StumpCandidateUnavailable, MlpCandidateUnavailable) as exc:
                unavailable.append({"candidate": name, "reason": str(exc)})
                continue
            active.append((name, trainer))
            path = Path(temporary) / f"candidate-{index}.json"
            receipt = Path(temporary) / f"candidate-{index}-training.json"
            digests.append(write_artifact(path, artifact))
            write_report(receipt, report)
            candidates.append({"artifact": path, "training": receipt})
        selection = select(manifest, role, candidates, limits)
        selection["candidate_names"] = [name for name, _ in active]
        selection["unavailable"] = unavailable
    winner = selection["selected_index"]
    if winner is None:
        return {"selection": selection, "written": False}
    # Repeat the deterministic fit only for the selected candidate. The test
    # split is evaluated only after selection and the artifact must match.
    artifact, report = active[winner][1](True)
    from .train_decision_classical import _canonical, _sha256
    if _sha256(_canonical(artifact)) != digests[winner]:
        raise ValueError("selected candidate changed during final fit")
    if (report.get("data_class") != selection["data_class"]
            or report.get("teacher_evidence_identity") != selection["teacher_evidence_identity"]):
        raise ValueError("selected candidate teacher evidence changed during final fit")
    report["candidate_selection"] = selection
    report["selection_policy"] = {"role": role, "seed": seed, "limits": dict(limits),
                                  "include_tfidf": include_tfidf}
    if include_stumps:
        report["selection_policy"]["include_stumps"] = True
    if include_mlp:
        report["selection_policy"]["include_mlp"] = True
    if include_hybrid:
        report["selection_policy"]["include_hybrid"] = True
    write_artifact(artifact_path, artifact)
    write_report(report_path, report)
    return {"selection": selection, "written": True}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--limits", type=Path, required=True, help="JSON development selection limits")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--teacher-quality", type=Path, help="Pinned teacher quality evidence JSON")
    parser.add_argument("--include-tfidf", action="store_true", help="Requires authorized text in all examples")
    parser.add_argument("--include-stumps", action="store_true", help="Compare a bounded boosted-stump candidate")
    parser.add_argument("--include-mlp", action="store_true", help="Compare a compact CPU MLP candidate")
    parser.add_argument("--include-hybrid", action="store_true", help="Compare typed plus authorized text features")
    args = parser.parse_args(argv)
    result = train_selected(json.loads(args.manifest.read_text(encoding="utf-8")), args.role,
                            json.loads(args.limits.read_text(encoding="utf-8")), args.output_dir,
                            teacher_quality=json.loads(args.teacher_quality.read_text(encoding="utf-8")) if args.teacher_quality else None,
                            seed=args.seed, include_tfidf=args.include_tfidf, include_stumps=args.include_stumps, include_mlp=args.include_mlp, include_hybrid=args.include_hybrid)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 0 if result["written"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
