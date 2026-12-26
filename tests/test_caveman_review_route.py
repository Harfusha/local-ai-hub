from local_ai_hub import __main__ as cli, caveman_instructions, config


def test_review_uses_configured_route_without_legacy_default(tmp_path, monkeypatch):
    source = tmp_path / "repo" / "AGENTS.md"
    source.parent.mkdir()
    source.write_text("Run the tests before committing changes.\n", encoding="utf-8")
    monkeypatch.setattr(config, "load_config", lambda path: {"models": {"reasoning": "configured-reviewer"}})
    monkeypatch.setattr(caveman_instructions, "compress_with_caveman", lambda text, **kwargs: "Test before commit.\n")
    seen = []

    def review(original, candidate, *, model, endpoint):
        seen.append(model)
        return {"equivalent": True, "missing": [], "weakened": [], "changed": [], "uncertain": []}

    monkeypatch.setattr(caveman_instructions, "review_instruction_semantics", review)
    assert cli.main(["--stage-caveman", str(source), "--caveman-model", "compressor",
                     "--caveman-staging-dir", str(tmp_path / "stage"), "--apply-caveman"]) == 0
    assert seen == ["configured-reviewer"]
    assert source.read_text(encoding="utf-8") == "Test before commit.\n"


def test_staging_does_not_require_a_reviewer(tmp_path, monkeypatch):
    source = tmp_path / "repo" / "AGENTS.md"
    source.parent.mkdir()
    source.write_text("Run the tests before committing changes.\n", encoding="utf-8")
    monkeypatch.setattr(config, "load_config", lambda *_: (_ for _ in ()).throw(AssertionError("unexpected config")))
    monkeypatch.setattr(caveman_instructions, "compress_with_caveman", lambda text, **kwargs: "Test before commit.\n")
    monkeypatch.setattr(caveman_instructions, "review_instruction_semantics", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("unexpected review")))
    assert cli.main(["--stage-caveman", str(source), "--caveman-model", "compressor",
                     "--caveman-staging-dir", str(tmp_path / "stage")]) == 0
    assert source.read_text(encoding="utf-8") == "Run the tests before committing changes.\n"
