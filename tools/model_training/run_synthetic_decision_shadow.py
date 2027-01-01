"""Train and compare typed and TF-IDF Decision candidates on synthetic fixtures only."""
from __future__ import annotations

import argparse
import inspect
import json
from pathlib import Path
import subprocess
import uuid

from local_ai_hub.laya_decisions import DecisionCategory
from .artifact_identity import sha256_file
from .benchmark_decision_shadow import benchmark_shadow
from .synthetic_decision_benchmark import synthetic_manifest
from .structured_decision_fixture import structured_manifest
from .train_decision_classical import train_manifest, write_artifact
from .train_decision_tfidf import train

BENCHMARK_ROOT = Path("C:/AI/benchmarks/local-ai-hub")
MODEL_ROOT = Path("C:/AI/models/local-ai-hub/experimental")


def _write_json(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")


def run(roles: list[str], seed: int, fixture: str = "legacy") -> dict:
    allowed = {category.value for category in DecisionCategory}
    if (not roles or len(set(roles)) != len(roles) or not set(roles) <= allowed
            or type(seed) is not int or seed < 0):
        raise ValueError("distinct registered roles and nonnegative seed required")
    if fixture not in ("legacy", "structured") or (fixture == "structured" and not set(roles) <= {"context_budget", "retrieval_strategy"}):
        raise ValueError("structured fixture supports context_budget and retrieval_strategy only")
    if any(not root.is_absolute() or root.resolve() != root.absolute()
           for root in (BENCHMARK_ROOT, MODEL_ROOT)):
        raise ValueError("canonical absolute AI storage paths required")
    run_id = "decision-shadow-" + uuid.uuid4().hex
    evidence = BENCHMARK_ROOT / run_id
    models = MODEL_ROOT / run_id
    evidence.mkdir(parents=True, exist_ok=False)
    models.mkdir(parents=True, exist_ok=False)
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.SubprocessError):
        revision = None
    results = {"schema": "synthetic-decision-shadow-run-v1", "run_id": run_id,
               "seed": seed, "fixture": fixture, "repository_revision": revision, "synthetic_only": True,
               "qualification": "not_assessed", "activation": "not_performed", "roles": {}}
    sources = {"runner": __file__, "fixture": inspect.getsourcefile(synthetic_manifest),
               "structured_fixture": inspect.getsourcefile(structured_manifest),
               "typed": inspect.getsourcefile(train_manifest), "tfidf": inspect.getsourcefile(train),
               "shadow": inspect.getsourcefile(benchmark_shadow)}
    results["source_files_sha256"] = {name: sha256_file(Path(path)) for name, path in sources.items()}
    for role in roles:
        role_evidence, role_models = evidence / role, models / role
        role_evidence.mkdir()
        role_models.mkdir()
        fixture_dir = role_evidence / "fixture"
        fixture_dir.mkdir()
        manifest = (structured_manifest(fixture_dir, seed=seed, role=role) if fixture == "structured"
                    else synthetic_manifest(fixture_dir, include_text=True, role=role))
        manifest_path = role_evidence / "manifest.json"
        _write_json(manifest_path, manifest)
        paths = {}
        for name, trainer in (("typed", train_manifest), ("tfidf", train)):
            artifact, report = trainer(manifest, role=role, seed=seed, evaluate_test=False)
            path = role_models / (name + ".json")
            write_artifact(path, artifact)
            paths[name] = (path, sha256_file(path))
            _write_json(role_evidence / (name + "-training.json"), report)
        paired = benchmark_shadow(manifest_path, sha256_file(manifest_path), role,
                                  baseline=paths["typed"][0], baseline_sha256=paths["typed"][1],
                                  candidate=paths["tfidf"][0], candidate_sha256=paths["tfidf"][1])
        _write_json(role_evidence / "shadow.json", paired)
        results["roles"][role] = {"manifest_file_sha256": sha256_file(manifest_path),
                                  "shadow_sha256": sha256_file(role_evidence / "shadow.json"),
                                  "typed_sha256": paths["typed"][1], "tfidf_sha256": paths["tfidf"][1]}
    _write_json(evidence / "run.json", results)
    return {"run_id": run_id, "roles": list(results["roles"]),
            "receipt_sha256": sha256_file(evidence / "run.json"),
            "synthetic_only": True, "activation": "not_performed"}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roles", nargs="+", choices=[c.value for c in DecisionCategory],
                        default=[c.value for c in DecisionCategory])
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--fixture", choices=("legacy", "structured"), default="legacy")
    args = parser.parse_args(argv)
    print(json.dumps(run(args.roles, args.seed, args.fixture), sort_keys=True, allow_nan=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
