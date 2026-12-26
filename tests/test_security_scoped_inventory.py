from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools


def test_scoped_php_audit_counts_real_files_and_excludes_siblings(tmp_path):
    root = tmp_path / "src"
    nested = root / "Services" / "Security"
    nested.mkdir(parents=True)
    (root / "entry.php").write_text("<?php\n$x = 1;\n", encoding="utf-8")
    (nested / "check.php").write_text("<?php\neval($input);\n", encoding="utf-8")
    (tmp_path / "outside.php").write_text("<?php\neval($outside);\n", encoding="utf-8")
    engine = DeterministicEngine({}, RepositoryTools({}))
    whole = engine.security_audit(str(root))
    scoped = engine.security_audit(str(nested))
    assert whole["scan_complete"] and whole["scanned_files"] == 2
    assert scoped["scan_complete"] and scoped["scanned_files"] == 1
    assert scoped["findings"][0]["path"] == "check.php"
    assert not scoped["is_clean"]


def test_security_audit_covers_large_nested_php_source_tree_independent_of_rag_extensions(tmp_path):
    root = tmp_path / "src"
    groups = {
        root / "Services" / "Security": 64,
        root / "Security" / "Crypto": 43,
        root / "private-admin": 43,
        root / "public-booking": 35,
        root: 87,
    }
    for directory, count in groups.items():
        directory.mkdir(parents=True, exist_ok=True)
        for index in range(count):
            (directory / f"fixture-{index:03}.php").write_text("<?php\n$value = 1;\n", encoding="utf-8")

    config = {"rag": {"extensions": [".py"]}}
    engine = DeterministicEngine(config, RepositoryTools(config))

    result = engine.security_audit(str(root))
    scoped = engine.security_audit(str(root / "Services" / "Security"))

    assert result["scanned_files"] == 272
    assert result["scan_complete"] is True
    assert result["is_clean"] is True
    assert result["unsupported_files"] == 0
    assert scoped["scanned_files"] == 64
    assert scoped["scan_complete"] is True
    assert scoped["is_clean"] is True


def test_ignored_and_unsupported_sources_are_not_clean(tmp_path):
    (tmp_path / "a.php").write_text("<?php\n$x = 1;\n", encoding="utf-8")
    (tmp_path / "b.sql").write_text("select 1;\n", encoding="utf-8")
    config = {"rag": {"ignore_extensions": [".php"]}}
    result = DeterministicEngine(config, RepositoryTools(config)).security_audit(str(tmp_path))
    assert result["ignored_audit_files"] == 1
    assert result["unsupported_file_types"] == {".sql": 1}
    assert not result["scan_complete"] and not result["is_clean"]


def test_launched_preset_digest_requires_same_process_and_unchanged_artifact():
    from local_ai_hub.llama_cpp_runtime import LlamaCppManagedRuntime

    runtime = object.__new__(LlamaCppManagedRuntime)
    runtime._launched_model_digests = ((123, 456), {"primary": "a" * 64})
    runtime.process_identity = lambda: (123, 456)
    runtime.verified_preset_model_digest = lambda _model: "a" * 64
    assert runtime.launched_model_digest("primary") == "a" * 64
    runtime.verified_preset_model_digest = lambda _model: "b" * 64
    assert runtime.launched_model_digest("primary") is None
    runtime.process_identity = lambda: (123, 789)
    runtime.verified_preset_model_digest = lambda _model: "a" * 64
    assert runtime.launched_model_digest("primary") is None


def test_security_compaction_keeps_coverage_counts():
    from local_ai_hub import mcp_server

    counts = {"ignored_audit_files": 2, "failed_files": 1,
              "unscanned_eligible_files": 3, "inventory_complete": True}
    result = mcp_server._compact({"success": True, "scan_complete": False,
                                  "is_clean": False, "findings": [], **counts}, "security")
    assert all(result[key] == value for key, value in counts.items())
