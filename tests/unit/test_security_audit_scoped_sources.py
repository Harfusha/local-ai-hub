from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools


def test_scoped_php_audit_and_unsupported_source(tmp_path):
    root = tmp_path / "src" / "Security"
    root.mkdir(parents=True)
    (root / "Policy.php").write_text("<?php\nreturn true;\n", encoding="utf-8")
    (root / "notes.md").write_text("notes", encoding="utf-8")
    tools = RepositoryTools({"rag": {"extensions": [".py"]}})
    engine = DeterministicEngine({}, tools)

    result = engine.security_audit(str(root))
    assert result["scanned_files"] == 1
    assert result["out_of_scope_files"] == 1
    assert result["scan_complete"] is True

    (root / "Other.java").write_text("class Other {}", encoding="utf-8")
    result = engine.security_audit(str(root))
    assert result["scanned_files"] == 1
    assert result["unsupported_file_types"] == {".java": 1}
    assert result["unsupported_files"] == 1
    assert result["scan_complete"] is False
    assert result["is_clean"] is False
    assert result["stop_reason"] == "unsupported_file_types"


def test_scoped_php_findings_are_not_hidden(tmp_path):
    root = tmp_path / "Services" / "Security"
    root.mkdir(parents=True)
    (root / "Config.php").write_text("<?php\n$password = 'synthetic-value';\n", encoding="utf-8")
    engine = DeterministicEngine({}, RepositoryTools({"rag": {"extensions": [".py"]}}))
    result = engine.security_audit(str(root))
    assert result["scanned_files"] == 1
    assert result["scan_complete"] is True
    assert result["is_clean"] is False
    assert result["findings"][0]["path"] == "Config.php"
    assert "synthetic-value" not in str(result["findings"])
