"""Focused namespace checks for read-only Nomic shadow coverage."""

import pytest

from tools.nomic_shadow_coverage import _matches_declared_namespace


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_shadow_route_matches_declared_namespace(device):
    route = {
        "operation": "document",
        "language": "en",
        "backend": "llama_cpp",
        "device": device,
        "embedding_space_id": "a" * 64,
    }

    assert _matches_declared_namespace(route, language="en", space="a" * 64, device=device)


@pytest.mark.parametrize(
    ("field", "value", "expected_device", "expected_space"),
    [
        ("backend", "sentence-transformers", "cpu", "a" * 64),
        ("device", "cuda:0", "cpu", "a" * 64),
        ("device", "cpu", "cuda:0", "a" * 64),
        ("embedding_space_id", "b" * 64, "cpu", "a" * 64),
        ("language", "fr", "cpu", "a" * 64),
        ("operation", "query", "cpu", "a" * 64),
    ],
)
def test_shadow_route_rejects_mismatched_namespace(field, value, expected_device, expected_space):
    route = {
        "operation": "document",
        "language": "en",
        "backend": "llama_cpp",
        "device": "cpu",
        "embedding_space_id": "a" * 64,
    }
    route[field] = value

    assert not _matches_declared_namespace(
        route, language="en", space=expected_space, device=expected_device)
