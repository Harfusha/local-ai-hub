"""Synthetic decision scenarios for exercising the training pipeline.

Labels are a fixture policy, never human ground truth. Inputs contain observable
counts only. Related variants share a group to keep them in the same split.
"""
import hashlib
import random

from local_ai_hub.laya_decisions import allowed_decision_options
from local_ai_hub.model_pipeline import ModelPipelineStore
from local_ai_hub.teacher_adjudication import adjudicate_review
from local_ai_hub.teacher_review_queue import prepare_review, review_status, run_review
from local_ai_hub.training_teacher_worker import TeacherQueueWorker


def scenarios(seed=17, groups=48):
    """Yield reproducible inputs and separately computed fixture judgments."""
    if type(seed) is not int or seed < 0 or type(groups) is not int or not 1 <= groups <= 48:
        raise ValueError("nonnegative seed and 1..48 groups required")
    rng = random.Random(seed)
    for index in range(groups):
        group = hashlib.sha256(f"budget-scenario-v1:{seed}:{index}".encode()).hexdigest()
        available = rng.randint(700, 9000)
        input_tokens = rng.randint(150, 6000)
        evidence = rng.randint(0, 8)
        known = index % 13 != 0
        for variant in range(2):
            features = {
                "input_tokens": input_tokens + variant * 17,
                "available_tokens": available,
                "evidence_count": evidence,
                "estimate_known": known,
            }
            # Fixture policy combines signals and applies a resource ceiling.
            demand = features["input_tokens"] + evidence * 180
            if not known:
                label = None
            elif demand <= min(1800, available // 2):
                label = "compact"
            elif demand <= min(5500, available):
                label = "standard"
            elif available >= 5500:
                label = "expanded"
            else:
                label = None
            # Distinct text per group avoids identical-text leakage. Topic and
            # operation are sampled independently of the fixture judgment.
            topics = ("parser", "cache", "scheduler", "index", "config", "queue", "transport", "storage")
            operations = ("inspect boundaries", "trace errors", "review changes",
                          "compare records", "check references", "summarize findings")
            topic = topics[index % len(topics)]
            operation = operations[(index // len(topics)) % len(operations)]
            text = (f"Zkontroluj {topic}: {operation}." if index % 2
                    else f"For {topic}, {operation}.")
            sample = {
                "task_types": ["context_budget"], "role": "context_budget",
                "contract_version": "synthetic-budget-v1", "group_id": group,
                "provenance": {"source": "synthetic-budget-v1", "repository_sha256": group},
                "allowed_options": ["compact", "expanded", "standard"],
                "input": {"features": features, "text": text},
            }
            yield sample, label


def retrieval_scenarios(seed=17, groups=48):
    """Synthetic retrieval policy over observable index and query signals."""
    rng = random.Random(seed ^ 0x5A17)
    for index, (sample, _) in enumerate(scenarios(seed, groups)):
        # Draw once per group so related variants share source availability.
        if index % 2 == 0:
            signals = {
                "symbol_query": bool(rng.getrandbits(1)),
                "graph_current": bool(rng.getrandbits(1)),
                "lexical_hits": rng.randint(0, 12),
                "semantic_ready": bool(rng.getrandbits(1)),
                "query_chars": rng.randint(20, 800),
                "index_age_seconds": rng.randint(10, 90000),
            }
        if index % 16 in (0, 2):
            # Include missing lexical evidence and unavailable semantic indexes.
            signals.update(symbol_query=False, lexical_hits=0, semantic_ready=index % 16 == 0)
        features = dict(signals)
        if index % 2:
            features["lexical_hits"] += 1
            features["query_chars"] += 1
        if features["symbol_query"] and features["graph_current"]:
            label = "ast_graph"
        elif features["lexical_hits"] and features["semantic_ready"]:
            label = "hybrid"
        elif features["lexical_hits"]:
            label = "lexical_bm25"
        elif features["semantic_ready"]:
            label = "dense_rag"
        else:
            label = None
        group = hashlib.sha256(("retrieval:" + sample["group_id"]).encode()).hexdigest()
        sample.update(role="retrieval_strategy", task_types=["retrieval_strategy"],
                      contract_version="synthetic-retrieval-v1", group_id=group,
                      provenance={"source": "synthetic-retrieval-v1", "repository_sha256": group},
                      allowed_options=sorted(allowed_decision_options("retrieval_strategy")))
        sample["input"]["features"] = features
        yield sample, label


def structured_manifest(directory, *, seed=17, groups=48, role="context_budget"):
    """Exercise capture, independent fixture review and adjudication."""
    store = ModelPipelineStore(directory / "structured-synthetic.sqlite3")
    generators = {"context_budget": scenarios, "retrieval_strategy": retrieval_scenarios}
    if role not in generators:
        raise ValueError("unsupported structured fixture role")
    for sample, selected in generators[role](seed, groups):
        record = store.record(sample, capture_authorized=True)
        queue = store.enqueue_teacher(record["record_id"], "decision", capture_authorized=True)

        def generate(_task, _prompt):
            return {"ideal_output": selected, "label": {"selected": selected, "abstain": selected is None},
                    "reason": "Synthetic decision policy fixture.", "confidence": 0.9, "evidence": []}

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
