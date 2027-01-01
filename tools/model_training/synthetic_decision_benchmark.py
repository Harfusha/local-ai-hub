"""CPU-only synthetic Decision benchmark. Never accepts production data.

Run with python -m tools.model_training.synthetic_decision_benchmark.
The fixture deliberately correlates features and labels. It cannot establish
production quality. Timings and tie breaks can vary by machine.
"""
import argparse
import hashlib
import json
from pathlib import Path
import tempfile
import time

from local_ai_hub.laya_decisions import DecisionCategory, allowed_decision_options
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker


def synthetic_manifest(tmp_path, *, include_text=False, role=None):
    """Build fixture-only reviewed examples, optionally using the full role contract."""
    legacy_fixture = role is None
    options = sorted(allowed_decision_options(role)) if role is not None else ["compact", "standard"]
    role = role or "context_budget"
    store = ModelPipelineStore(tmp_path / "synthetic.sqlite3")
    for index in range(48):
        group = hashlib.sha256(f"synthetic-repo-{index}".encode()).hexdigest()
        if index % 5 == 0:
            selected = None
        elif legacy_fixture:
            selected = "compact" if index % 2 else "standard"
        else:
            selected = options[(index - index // 5 - 1) % len(options)]
        sample = {
            "task_types": [role], "role": role,
            "contract_version": "decision-fixture-v1", "group_id": group,
            "provenance": {"source": "synthetic-fixture", "repository_sha256": group},
            "allowed_options": options,
            "input": {"features": {"tokens": 500 + index * 10,
                                    "pressure": "uncertain" if selected is None else selected}},
        }
        if include_text:
            sample["input"]["text"] = f"synthetic {selected or 'uncertain'} entry{index}"
        record = store.record(sample, capture_authorized=True)
        queue = store.enqueue_teacher(record["record_id"], "decision", capture_authorized=True)

        def generate(_task, _prompt):
            return {"ideal_output": selected, "label": {"selected": selected, "abstain": selected is None},
                    "reason": "Synthetic fixture judgment.", "confidence": 0.9, "evidence": []}

        worker = TeacherQueueWorker(store, "fixture-worker", generate, model_id="primary",
                                    model_revision="r1", admit=lambda _: True)
        if worker.run_one(queue["queue_id"])["status"] != "verified":
            raise RuntimeError("synthetic primary verification failed")
        handle = prepare_review(store, queue["queue_id"], "secondary", "r2")
        if run_review(store, handle, generate)["status"] != "agreement":
            raise RuntimeError("synthetic secondary review failed")
        revision = review_status(store, queue["queue_id"])[0]["revision"]
        adjudicate_review(store, queue["queue_id"], "secondary", "r2", handle["primary_sha256"],
                          expected_revision=revision, decision="primary", reviewer="fixture-human",
                          reason="Synthetic fixture checked.", human_confirmed=True)
    return store.build_manifest(task_type=role)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=17)
    parser.add_argument("--role", choices=[category.value for category in DecisionCategory],
                        help="Use the full registered option set for this role")
    parser.add_argument("--manifest-output", type=Path, help="New synthetic manifest under C:/AI/benchmarks")
    args = parser.parse_args()
    if args.manifest_output is not None:
        root = Path("C:/AI/benchmarks").resolve()
        target = args.manifest_output
        if not target.is_absolute() or target.absolute() != target.resolve() or not target.resolve().is_relative_to(root):
            parser.error("manifest output must be an unlinked absolute path under C:/AI/benchmarks")
    from .train_selected_decision import train_selected

    with tempfile.TemporaryDirectory(prefix="synthetic-decision-") as directory:
        root = Path(directory)
        manifest = synthetic_manifest(root, include_text=True, role=args.role)
        manifest_file_sha256 = None
        if args.manifest_output is not None:
            raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
            args.manifest_output.parent.mkdir(parents=True, exist_ok=True)
            with args.manifest_output.open("xb") as stream:
                stream.write(raw)
            manifest_file_sha256 = hashlib.sha256(raw).hexdigest()
        started = time.perf_counter()
        train_selected(manifest, manifest["task_type"],
                       {"min_macro_f1": 0, "min_coverage": 0, "max_false_accept_rate": 1},
                       root / "candidate", seed=args.seed, include_tfidf=True,
                       include_stumps=True, include_mlp=True, include_hybrid=True)
        report = json.loads((root / "candidate" / "training.json").read_text(encoding="utf-8"))
        print(json.dumps({"scope": "synthetic_cpu_unqualified",
                          "fixture_note": "Features and text intentionally correlate with synthetic labels.",
                          "role": manifest["task_type"], "seed": args.seed, "elapsed_seconds": time.perf_counter() - started,
                          "manifest_sha256": manifest["sha256"], "manifest_file_sha256": manifest_file_sha256,
                          "artifact_sha256": report["artifact_sha256"],
                          "selection": report["candidate_selection"], "test": report["test"],
                          "qualification": report["qualification"], "activation": report["activation"]},
                         allow_nan=False, indent=2))


if __name__ == "__main__":
    main()
