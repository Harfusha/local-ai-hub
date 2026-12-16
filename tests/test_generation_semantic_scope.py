from test_generation_execution_policy import MODEL, ROUTE, SYSTEM, _service


def test_installed_semantic_cache_binds_prompt_context_and_output_format(tmp_path):
    service, _runtime, _scheduler = _service(tmp_path)
    service.config["_execution_manifest"] = {}

    def generate(question, evidence, output_format=None):
        service.semantic_cache.get.reset_mock()
        result = service._generate(
            MODEL, f"Evidence: {evidence}\nQuestion: {question}", SYSTEM, 64, 0.0,
            source="delegate:worker", priority=5, route=ROUTE, format=output_format,
            semantic_query=question, semantic_context_fingerprint="snapshot",
        )
        assert result["success"]
        assert service.semantic_cache.get.called
        return service.semantic_cache.get.call_args.args[0]

    scope = generate("find alpha", "file A")
    assert generate("find beta", "file A") == scope
    assert generate("find gamma", "file B") != scope
    assert generate("find delta", "file A", "json") != scope
