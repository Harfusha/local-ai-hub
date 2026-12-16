from local_ai_hub.auxiliary_execution import admit_auxiliary, ollama_auxiliary_execution


def test_cold_ollama_embedding_does_not_require_resident_device_or_show():
    class Runtime:
        def model_digest(self, model):
            assert model == "fixture"
            return "a" * 64

        def version(self):
            return "fixture-version"

        def request(self, *args, **kwargs):
            raise AssertionError("cold embedding needs no show request")

        def loaded_model_details(self):
            raise AssertionError("cold embedding need not be resident")

    payload = {"model": "fixture", "input": ["hello"], "truncate": False}
    execution = ollama_auxiliary_execution(Runtime(), "fixture", payload, "embedding-v1")
    assert execution["device"] == ""
    assert execution["model_digest"] == "a" * 64
    result = admit_auxiliary(
        {}, kind="embedding", model="fixture", purpose="document", payload=payload,
        execution=execution, input_tokens=10, resource_counts={"items": 1},
    )
    assert result["success"]
