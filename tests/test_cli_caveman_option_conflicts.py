import pytest

from local_ai_hub import __main__ as cli


@pytest.mark.parametrize("option", [
    "--caveman-skill-dir",
    "--caveman-model",
    "--caveman-review-model",
    "--caveman-endpoint",
    "--caveman-staging-dir",
])
def test_restore_rejects_compression_options_before_writing(option, monkeypatch):
    from local_ai_hub import caveman_instructions

    monkeypatch.setattr(caveman_instructions, "restore_instruction_manifest",
                        lambda *_: pytest.fail("restore started"))
    with pytest.raises(SystemExit, match="cannot be combined"):
        cli.main(["--restore-caveman", "manifest.json", option, "value"])
