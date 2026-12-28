import pytest

from local_ai_hub import __main__ as cli


@pytest.mark.parametrize("arguments", [
    ["--output-dir", "unused"],
    ["--output-dir", "unused", "--restore-caveman", "manifest.json"],
])
def test_output_directory_requires_generation_before_any_action(arguments, monkeypatch, capsys):
    monkeypatch.setattr(cli, "serve", lambda *_: pytest.fail("service started"))
    with pytest.raises(SystemExit) as error:
        cli.main(arguments)
    assert error.value.code == 2
    assert "--output-dir requires --generate" in capsys.readouterr().err
