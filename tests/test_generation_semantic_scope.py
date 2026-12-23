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


def test_diff_test_generation_preserves_source_completeness(monkeypatch):
    from types import SimpleNamespace
    from local_ai_hub import service_code_assist

    generated_inputs = []
    def generate(_services, payload, **_kwargs):
        generated_inputs.append(payload["code"])
        return {"success": True, "test_code": "def test_example(): pass"}

    monkeypatch.setattr(service_code_assist, "generate_tests", generate)
    for metadata, expected in (({"truncated": False}, True), ({"truncated": True}, False), ({}, False)):
        deterministic = SimpleNamespace(
            git_diff=lambda *_a, **_kw: {"success": True, "diff": "synthetic diff", **metadata},
            generate_tests_for_diff=lambda *_a, **_kw: {"files": ["example.py"]},
        )
        services = SimpleNamespace(
            deterministic=deterministic,
            deterministic_operation=lambda _name, _root, _params, compute: compute(),
        )
        result = service_code_assist.generate_tests_for_diff(services, "synthetic-root")
        assert result["success"] is True
        assert result["complete"] is expected
        assert result["source_truncated"] is metadata.get("truncated")
        assert result["validated"] is False
    assert generated_inputs == ["synthetic diff"] * 3
