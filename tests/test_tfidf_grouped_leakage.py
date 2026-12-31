from tools.model_training.train_decision_tfidf import _text_fold
from tools.model_training.train_decision_classical import _grouped_regularization


def test_fold_vocabulary_never_contains_held_group_tokens(monkeypatch):
    rows = [{"split": "train", "group_id": f"group-{i}", "label": "a" if i % 2 else "b",
             "text": f"shared uniqueword{i}", "features": {}} for i in range(6)]
    seen = []

    def transform(fit, held):
        fit_vectors, held_vectors = _text_fold(fit, held)
        vocabulary = {term for row in fit_vectors for term in row["features"]}
        for row in held_vectors:
            assert row["text"].split()[1] not in vocabulary
        seen.append((fit_vectors, held_vectors))
        return fit_vectors, held_vectors

    monkeypatch.setattr("tools.model_training.train_decision_classical._fit", lambda *a, **k: ({}, {}))
    monkeypatch.setattr("tools.model_training.train_decision_classical._predict", lambda *a: {"a": .5, "b": .5})
    _, report = _grouped_regularization(rows, ["a", "b"], 17, fold_transform=transform)
    assert report["status"] == "selected"
    assert len(seen) == 3
