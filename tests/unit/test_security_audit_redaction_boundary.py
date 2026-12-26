from types import SimpleNamespace

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools


def test_code_findings_do_not_publish_source_literals(tmp_path):
    source = tmp_path / "example.php"
    source.write_text("<?php\neval($input); $private = 'fixture-sensitive-literal';\n", encoding="utf-8")
    engine = SimpleNamespace(_root=lambda value: value, repo_tools=RepositoryTools({}))
    result = DeterministicEngine.security_audit(engine, str(tmp_path))
    finding = next(item for item in result["findings"] if item["title"] == "Unsafe eval/exec")
    assert finding["path"] == "example.php"
    assert finding["line"] == 2
    assert "fixture-sensitive-literal" not in repr(result)
