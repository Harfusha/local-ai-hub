from types import SimpleNamespace

import pytest

from local_ai_hub.preprocess_cards import PreprocessCardsMixin


class ReachedRagRevision(Exception):
    """Stop the genuine enabled path before any revision or search work."""


@pytest.mark.parametrize("features,hot_queries_enabled,skip", [
    ({"rag": False}, True, True),
    ({"rag": True}, False, True),
    ({"rag": False}, False, True),
    ({"rag": True, "local_models": False}, True, False),
    ({}, True, False),
])
def test_hot_query_preprocessing_skips_disabled_rag_before_revision(
    features, hot_queries_enabled, skip,
):
    observed = []

    def revision(*, workspace):
        observed.append(("revision", workspace))
        raise ReachedRagRevision

    fake = SimpleNamespace(
        config={"features": features},
        cfg={"hot_queries_enabled": hot_queries_enabled},
        rag=SimpleNamespace(revision=revision),
        _set_project=lambda root, **kwargs: observed.append((root, kwargs)),
    )
    row = {"root": "synthetic-project", "workspace": "synthetic-workspace"}
    if skip:
        assert PreprocessCardsMixin._step_hot_query(fake, row) is True
        assert observed == [("synthetic-project", {"phase": "diagnostics"})]
    else:
        with pytest.raises(ReachedRagRevision):
            PreprocessCardsMixin._step_hot_query(fake, row)
        assert observed == [("revision", "synthetic-workspace")]
