import hashlib
import json
from collections import defaultdict
from pathlib import Path

import pytest
from tools.model_training.embedding_training_dataset import full_candidate_judgments


def test_semantic_seed_keeps_paired_families_independent_and_unknown_unscored():
    p = Path(__file__).resolve().parents[1] / "tools/model_training/examples/semantic-code-retrieval-seed.v1.json"
    seed = json.loads(p.read_text(encoding="utf-8"))
    assert seed["status"] == "draft_source_anchored_known_positive_not_qualification"
    docs = {row["document_id"]: row for row in seed["documents"]}
    assert len(docs) == len(seed["documents"]) == 18
    groups = defaultdict(set)
    family_roles = defaultdict(set)
    families = defaultdict(list)
    for doc in docs.values():
        assert doc["data_class"] == "synthetic_non_private"
        assert hashlib.sha256(doc["text"].encode()).hexdigest() == doc["source_sha256"]
        groups[doc["dataset_role"]].add(doc["group_id"])
    assert groups["validation"].isdisjoint(groups["holdout"])
    for case in seed["cases"]:
        roles = {docs[id_]["dataset_role"] for id_ in case["candidate_document_ids"]}
        origins = {docs[id_]["group_id"] for id_ in case["candidate_document_ids"]}
        assert roles == {case["dataset_role"]} and origins == {case["group_id"]}
        family_roles[case["query_group_id"]].add(case["dataset_role"])
        families[case["query_group_id"]].append(case)
        positive, negative, unknown = (set(case[k]) for k in ("relevant_document_ids", "judged_negative_document_ids", "unjudged_document_ids"))
        assert positive and negative and unknown
        assert not positive & negative and not positive & unknown and not negative & unknown
        assert positive | negative | unknown == set(case["candidate_document_ids"])
        source = case["label_provenance"]
        assert set(source["explicit_nonanswer_reasons"]) == negative
        assert source["positive_source_id"] in positive and source["independent_gold_ready"] is False
        with pytest.raises(ValueError, match="judg"):
            full_candidate_judgments(case, set(docs))
    assert all(len(roles) == 1 for roles in family_roles.values())
    assert len(families) == 6
    for rows in families.values():
        assert {r["language"] for r in rows} == {"cs", "en"} and len(rows) == 2
        for key in ("relevant_document_ids", "judged_negative_document_ids", "unjudged_document_ids", "candidate_document_ids"):
            assert rows[0][key] == rows[1][key]
