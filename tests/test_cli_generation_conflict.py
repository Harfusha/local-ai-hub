import pytest

from local_ai_hub.__main__ import main
from local_ai_hub import config, generator


@pytest.mark.parametrize("error", [ValueError("managed generation conflict: generated/agent-policy.md"),
                                   OSError("write failed"), RuntimeError("rollback requires recovery")])
def test_generate_reports_failure_without_traceback(tmp_path, monkeypatch, capsys, error):
    monkeypatch.setattr(config, "load_config", lambda _: {})

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(generator, "write_all_generated", fail)
    assert main(["--generate", "--output-dir", str(tmp_path)]) == 1
    output = capsys.readouterr()
    assert "Generation failed:" in output.err
    assert str(error) in output.err
    assert "Traceback" not in output.err
