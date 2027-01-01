import pytest

from local_ai_hub.training_teacher_worker import OllamaTeacherGenerator


class Client:
    def __init__(self, digests):
        self.digests = iter(digests)
        self.calls = 0

    def model_digest(self, model, **kwargs):
        assert model == "fixture"
        assert kwargs == {"force_refresh": True, "single_attempt": True}
        return next(self.digests)

    def chat(self, *args, **kwargs):
        self.calls += 1
        return {"message": {"content": '{"label":"fixture"}'}}


@pytest.mark.parametrize("revision, observed", [
    ("mutable-tag", "a" * 64),
    ("a" * 64, None),
    ("a" * 64, "b" * 64),
])
def test_unverified_identity_never_calls_model(revision, observed):
    client = Client([observed])
    with pytest.raises(ValueError, match="teacher"):
        OllamaTeacherGenerator(client, "fixture", revision)("decision", {})
    assert client.calls == 0


def test_identity_change_during_generation_discards_response():
    client = Client(["a" * 64, "b" * 64])
    with pytest.raises(ValueError, match="identity"):
        OllamaTeacherGenerator(client, "fixture", "sha256:" + "a" * 64)("decision", {})
    assert client.calls == 1


def test_matching_digest_accepts_response():
    client = Client(["sha256:" + "a" * 64, "a" * 64])
    assert OllamaTeacherGenerator(client, "fixture", "a" * 64)("decision", {}) == {"label": "fixture"}
