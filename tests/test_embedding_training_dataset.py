from hashlib import sha256
import pytest
from tools.model_training.embedding_training_dataset import validate_partitions, validate_train, validate_evaluation, evaluate_rankings, compare_metrics


def h(s): return sha256(s.encode()).hexdigest()

def train_row(**overrides):
    return {"triplet_id":"t1", "split":"train", "query":"where train", "positive":"train positive", "negative":"train negative",
            "group_id":"train-project", "negative_group_id":"train-project", "query_group_id":"train-family",
            "positive_source_sha256":h("train-file"), "negative_source_sha256":h("neg-file"),
            "label_source":"source_anchored", "label_reference":"source:1", **overrides}

def evaluation(role):
    return {"schema":"embedding_retrieval_dataset.v1", "dataset_role":role, "held_out":role=="holdout",
            "provenance":{"label_source":"source_anchored","label_reference":"source labels"},
            "documents":[{"document_id":str(i),"text":f"{role} document {i}","language":"code", "group_id":role+"-project", "source_sha256":h(role+str(i))} for i in range(4)],
            "cases":[{"case_id":"q", "text":role+" query", "language":"en", "group_id":role+"-project", "query_group_id":role+"-family", "relevant_document_ids":["1","3"],"judged_negative_document_ids":["0","2"],"candidate_document_ids":["0","1","2","3"]}]}


def test_independent_project_source_query_partitions_and_multi_qrels_metrics():
    val, hold = evaluation('validation'), evaluation('holdout')
    report=validate_partitions([train_row()], val, hold)
    assert report['project_group_counts']=={'train':1,'validation':1,'holdout':1}
    baseline=evaluate_rankings(hold,{'q':['0','1','2','3']})
    candidate=evaluate_rankings(hold,{'q':['3','1','0','2']})
    assert baseline['by_language']['all']['hit_at_1']==0 and baseline['by_language']['all']['mrr']==.5
    assert baseline['by_language']['all']['recall_at_5']==1
    assert candidate['by_language']['all']['ndcg_at_10']==1
    assert compare_metrics(baseline,candidate)['outcome']=='improved'


@pytest.mark.parametrize('defect,reason',[
    ('project','project leakage'),('query_group','query_group leakage'),('query_text','query_text leakage'),
    ('source','source leakage'),('document_text','document_text leakage')])
def test_no_cross_partition_leak(defect,reason):
    train=train_row();val=evaluation('validation');hold=evaluation('holdout')
    if defect=='project':hold['documents'][0]['group_id']=train['group_id']
    elif defect=='query_group':hold['cases'][0]['query_group_id']=train['query_group_id']
    elif defect=='query_text':hold['cases'][0]['text']=' WHERE  TRAIN '
    elif defect=='source':hold['documents'][0]['source_sha256']=train['positive_source_sha256']
    else:hold['documents'][0]['text']='train  positive'
    with pytest.raises(ValueError,match=reason):validate_partitions([train],val,hold)


def test_pseudo_labels_and_conflicting_hard_negative_refused():
    with pytest.raises(ValueError,match='curated'):
        validate_train([train_row(label_source='model_distillation')])
    with pytest.raises(ValueError,match='conflicting hard-negative'):
        validate_train([train_row(),train_row(triplet_id='t2',query='paraphrase',positive='another',negative='train positive')])
    with pytest.raises(ValueError,match='identical normalized'):
        validate_train([train_row(negative='train  positive')])


def test_qrels_require_deduplicated_docs_and_complete_ranking():
    hold=evaluation('holdout')
    hold['documents'][2]['text']=hold['documents'][0]['text']
    with pytest.raises(ValueError,match='duplicate evaluation document'):validate_evaluation(hold,'holdout')
    hold=evaluation('holdout')
    with pytest.raises(ValueError,match='every candidate'):evaluate_rankings(hold,{'q':['1','1','3','2']})
    with pytest.raises(ValueError,match='every evaluation case'):evaluate_rankings(hold,{})
    hold['cases'][0]['candidate_document_ids']=['1','3']
    with pytest.raises(ValueError,match='>=3'):validate_evaluation(hold,'holdout')


@pytest.mark.parametrize("defect", ["missing", "unjudged", "overlap", "duplicate", "unknown_id", "non_string", "unjudged_conflict"])
def test_full_relevance_scoring_rejects_missing_or_ambiguous_judgments(defect):
    ds = evaluation("holdout")
    case = ds["cases"][0]
    if defect == "missing":
        case.pop("judged_negative_document_ids")
    elif defect == "unjudged":
        case["judged_negative_document_ids"] = ["0"]
        case["unjudged_document_ids"] = ["2"]
    elif defect == "overlap":
        case["judged_negative_document_ids"] = ["0", "1", "2"]
    elif defect == "duplicate":
        case["judged_negative_document_ids"] = ["0", "0", "2"]
    elif defect == "unknown_id":
        case["judged_negative_document_ids"] = ["0", "unknown"]
    elif defect == "non_string":
        case["judged_negative_document_ids"] = ["0", False]
    else:
        case["unjudged_document_ids"] = ["2"]
    # Direct scorer calls must not bypass the data validation precondition.
    with pytest.raises(ValueError, match="judg"):
        validate_evaluation(ds, "holdout")
    with pytest.raises(ValueError, match="judg"):
        evaluate_rankings(ds, {"q": ["0", "1", "2", "3"]})


def test_full_relevance_scorer_accepts_explicit_complete_judgments():
    ds = evaluation("holdout")
    ds["cases"][0]["unjudged_document_ids"] = []
    validate_evaluation(ds, "holdout")
    scored = evaluate_rankings(ds, {"q": ["1", "3", "0", "2"]})["by_language"]["all"]
    assert scored["mrr"] == scored["ndcg_at_10"] == scored["recall_at_5"] == 1.0


def test_exact_reviewed_code_labels_keep_indentation_but_partition_leakage_stays_conservative():
    p = "if ready:\n    audit()\n    notify()"
    n = "if ready:\n    audit()\nnotify()"
    assert " ".join(p.split()) == " ".join(n.split())
    exact = train_row(positive=p, negative=n, label_source="human_reviewed",
                      document_identity_mode="exact_code.v1")
    assert len(validate_train([exact])["document_text"]) == 1  # Same coarse leakage key, two valid labels.
    with pytest.raises(ValueError, match="identical content"):
        validate_train([{**exact, "negative": p}])
    with pytest.raises(ValueError, match="conflicting hard-negative"):
        validate_train([exact, {**exact, "triplet_id": "t2", "positive": n, "negative": p}])
    legacy = train_row(triplet_id="t2", positive=p, negative="distinct")
    for rows in ([legacy, exact], [exact, legacy]):
        with pytest.raises(ValueError, match="conflicting hard-negative"):
            validate_train(rows)
    hold = evaluation("holdout")
    hold["documents"][0]["text"] = " ".join(n.split())
    with pytest.raises(ValueError, match="document_text leakage"):
        validate_partitions([exact], evaluation("validation"), hold)


@pytest.mark.parametrize("mode", [None, "unknown", "exact_code.v2"])
def test_unknown_document_identity_modes_are_explicit_errors(mode):
    with pytest.raises(ValueError, match="unsupported document_identity_mode"):
        validate_train([train_row(document_identity_mode=mode, label_source="human_reviewed")])
    with pytest.raises(ValueError, match="human-reviewed labels"):
        validate_train([train_row(document_identity_mode="exact_code.v1")])


def test_explicit_qrels_candidates_do_not_sort_the_full_corpus(monkeypatch):
    import builtins
    from tools.model_training import embedding_training_dataset as dataset

    calls = []

    def tracked_sorted(values, *args, **kwargs):
        if isinstance(values, set):
            calls.append(len(values))
        return builtins.sorted(values, *args, **kwargs)

    monkeypatch.setattr(dataset, "sorted", tracked_sorted, raising=False)

    ds = evaluation("validation")
    ranking = {"q": ["1", "3", "0", "2"]}
    explicit = validate_evaluation(ds, "validation"), evaluate_rankings(ds, ranking)
    assert calls == []
    case = ds["cases"][0]
    del case["candidate_document_ids"]
    assert (validate_evaluation(ds, "validation"), evaluate_rankings(ds, ranking)) == explicit
    assert calls == [4, 4]
    # Explicit invalid values must not silently become the default full corpus.
    case["candidate_document_ids"] = None
    with pytest.raises(ValueError, match="unique known candidates"):
        validate_evaluation(ds, "validation")
    assert calls == [4, 4]
