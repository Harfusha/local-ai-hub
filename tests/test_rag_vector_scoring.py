"""Check bounded vector scoring against the former BLAS calculation."""

import numpy as np
import pytest

from local_ai_hub.rag_centroids import _fine_cosine_scores


@pytest.mark.parametrize("dimension", [3, 128, 1024, 4096])
def test_row_scoring_matches_blas_within_existing_tolerance(dimension):
    rng = np.random.default_rng(128)
    matrix = rng.normal(size=(64, dimension)).astype(np.float32)
    matrix /= np.linalg.norm(matrix, axis=1)[:, None]
    query = rng.normal(size=dimension).astype(np.float32)
    query /= np.linalg.norm(query)
    norms = np.linalg.norm(matrix, axis=1)
    reference = np.dot(matrix, query) / norms
    scores = _fine_cosine_scores(matrix, query, norms.copy())
    np.testing.assert_allclose(scores, reference, rtol=0, atol=1e-6)


def test_identical_rows_tie_across_batches_and_invalid_norms_are_zero():
    rng = np.random.default_rng(72)
    vector = rng.normal(size=1024).astype(np.float32)
    matrix = np.stack([vector, vector, np.zeros_like(vector), vector])
    query = vector / np.linalg.norm(vector)
    scores = _fine_cosine_scores(matrix, query)
    split = np.concatenate([
        _fine_cosine_scores(matrix[:2], query),
        _fine_cosine_scores(matrix[2:], query),
    ])
    np.testing.assert_array_equal(scores, split)
    assert scores[0] == scores[1] == scores[3]
    assert scores[2] == 0
