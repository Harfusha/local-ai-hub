"""Deferred static scan contracts; fixtures contain invented credentials only."""
import re
from types import SimpleNamespace

import local_ai_hub.deterministic as deterministic
import local_ai_hub.security_audit as security_audit
from local_ai_hub.deterministic import DeterministicEngine, _pattern_match_lines


def _scan(root, paths, limit=50):
    engine = SimpleNamespace(
        _root=lambda value: str(root),
        repo_tools=SimpleNamespace(security_inventory=lambda value, **kwargs: (list(paths), {"complete": True, "reasons": [], "_identity": {str(path): () for path in paths}}), max_file_bytes=2_000_000),
    )
    return DeterministicEngine.security_audit(engine, str(root), limit=limit)


def test_aggregate_byte_budget_stops_before_partial_file_read(tmp_path, monkeypatch):
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    first.write_bytes(b"first123")
    second.write_bytes(b"second12")
    monkeypatch.setattr(security_audit, "_SECURITY_AUDIT_TOTAL_BYTES", 10)

    result = _scan(tmp_path, [first, second])

    assert result["scan_complete"] is False
    assert result["stop_reason"] == "byte_budget"
    assert result["scanned_files"] == 1
    assert result["scanned_bytes"] == len(b"first123")
    assert result["scan_errors"] == []


def test_php_source_is_scanned_and_secret_is_redacted(tmp_path):
    source = tmp_path / "example.php"
    source.write_text("<?php\n$pass" + "word = 'invented_php_secret_f72Xa91';\n", encoding="utf-8")
    result = _scan(tmp_path, [source])
    assert result["scanned_files"] == 1
    assert result["scan_complete"] is True
    assert result["is_clean"] is False
    assert result["findings"][0]["type"] == "secret_leak"
    assert "invented_php_secret" not in result["findings"][0]["snippet"]


def test_encoded_source_is_scanned_and_invalid_bytes_are_incomplete(tmp_path):
    source = tmp_path / "example.php"
    source.write_text("<?php\n$pass" + "word = 'synthetic-value';\n", encoding="utf-16")
    result = _scan(tmp_path, [source])
    assert result["scan_complete"] and result["findings_present"]
    source.write_bytes(b"<?php\n\xff")
    result = _scan(tmp_path, [source])
    assert not result["scan_complete"] and not result["is_clean"]
    assert not result["triage_complete"] and result["scan_error_count"] == 1


def test_skipped_unsupported_formats_cannot_produce_clean_verdict(tmp_path):
    source = tmp_path / "existing.py"
    source.write_text("x = 1\n", encoding="utf-8")
    unsupported = tmp_path / "unhandled.java"
    unsupported.write_text("class Example {}\n", encoding="utf-8")
    result = _scan(tmp_path, [source, unsupported])
    assert result["scanned_files"] == 1
    assert result["unsupported_files"] == 1
    assert result["unsupported_file_types"] == {".java": 1}
    assert result["scan_complete"] is False
    assert result["is_clean"] is False
    assert result["triage_complete"] is False
    assert result["stop_reason"] == "unsupported_file_types"


def test_credential_like_test_value_is_not_automatically_safe(tmp_path):
    source = tmp_path / "tests" / "test_fixture.py"
    source.parent.mkdir()
    assignment = "api" + "_key = " + repr("invented_untrusted_value_f72Xa91") + "\n"
    source.write_text(assignment, encoding="utf-8")
    result = _scan(tmp_path, [source])
    assert result["is_clean"] is False
    assert result["release_blocking_findings"] == 1
    assert result["triage_complete"] is False
    assert result["findings"][0]["is_test"] is True
    assert result["findings"][0]["classification"] == "untriaged"
    assert "invented_untrusted_value" not in result["findings"][0]["snippet"]


def test_medium_finding_remains_visible_without_clean_verdict(tmp_path):
    source = tmp_path / "unsafe.py"
    source.write_text("pickle.loads(payload)\n", encoding="utf-8")
    result = _scan(tmp_path, [source])
    assert result["medium_severity_count"] == 1
    assert result["findings_present"] is True
    assert result["release_blocking_findings"] == 0
    assert result["is_clean"] is False
    assert result["scan_complete"] is True


def test_findings_limit_is_incomplete_even_if_later_production_file_unseen(tmp_path):
    first = tmp_path / "test_many.py"
    later = tmp_path / "production.py"
    first.write_text("pass" + "word = " + repr("invented_first_value") + "\n", encoding="utf-8")
    later.write_text("pass" + "word = " + repr("invented_later_value") + "\n", encoding="utf-8")
    result = _scan(tmp_path, [first, later], limit=1)
    assert result["limit_reached"] is True
    assert result["scan_complete"] is False
    assert result["is_clean"] is False
    assert result["scanned_files"] == 0
    assert result["unscanned_eligible_files"] == 2
    assert result["eligible_files_total"] is None


def test_invalid_python_is_not_counted_as_fully_scanned(tmp_path):
    source = tmp_path / "broken.py"
    source.write_text("def broken(:\n", encoding="utf-8")
    result = _scan(tmp_path, [source])
    assert result["scanned_files"] == 0
    assert result["failed_files"] == 1
    assert result["unscanned_eligible_files"] == 1
    assert not result["scan_complete"] and not result["is_clean"]


def test_unreadable_source_prevents_clean_verdict(tmp_path):
    result = _scan(tmp_path, [tmp_path / "missing.py"])
    assert result["scan_complete"] is False
    assert result["is_clean"] is False
    assert result["skipped_files"] == 1
    assert result["scan_errors"][0]["error_type"] == "FileNotFoundError"
    assert "error" in result["scan_errors"][0]
    assert len(result["scan_errors"][0]["error"]) > 0


def test_pattern_match_line_mapping_scans_each_prefix_span_once():
    class CountingText(str):
        counted_chars = 0

        def count(self, sub, start=0, end=None):
            end = len(self) if end is None else end
            type(self).counted_chars += max(0, end - start)
            return super().count(sub, start, end)

    text = CountingText("\n".join("pickle.loads(payload)" for _ in range(512)))
    assert _pattern_match_lines(text, re.compile(r"pickle\.loads")) == list(range(1, 513))
    assert CountingText.counted_chars <= len(text)


def test_security_audit_parses_each_python_file_once(tmp_path, monkeypatch):
    source = tmp_path / "unsafe.py"
    source.write_text(
        "import subprocess\nsubprocess.run(command, shell=True)\n",
        encoding="utf-8",
    )
    parse_count = 0
    original_parse = deterministic.ast.parse

    def count_parse(*args, **kwargs):
        nonlocal parse_count
        parse_count += 1
        return original_parse(*args, **kwargs)

    monkeypatch.setattr(deterministic.ast, "parse", count_parse)
    result = _scan(tmp_path, [source])
    assert result["scan_complete"] is True
    assert parse_count == 1


def test_shell_injection_finding_belongs_to_call_with_shell_enabled(tmp_path):
    source = tmp_path / "unsafe.py"
    source.write_text(
        "import subprocess\n"
        "subprocess.run([\"git\", \"status\"], check=True)\n"
        "subprocess.run(\n"
        "    command,\n"
        "    shell=True,\n"
        ")\n",
        encoding="utf-8",
    )

    result = _scan(tmp_path, [source])

    shell_findings = [
        finding for finding in result["findings"]
        if finding["title"] == "Shell Injection Risk"
    ]
    assert [(finding["line"], finding["severity"]) for finding in shell_findings] == [
        (3, "MEDIUM"),
    ]


def test_shell_injection_finding_supports_subprocess_import_aliases(tmp_path):
    source = tmp_path / "unsafe_alias.py"
    source.write_text(
        "import subprocess as process\n"
        "from subprocess import run as execute\n"
        "process.run(command, shell=True)\n"
        "execute(command, shell=True)\n",
        encoding="utf-8",
    )

    result = _scan(tmp_path, [source])

    shell_findings = [
        finding for finding in result["findings"]
        if finding["title"] == "Shell Injection Risk"
    ]
    assert [(finding["line"], finding["severity"]) for finding in shell_findings] == [
        (3, "MEDIUM"),
        (4, "MEDIUM"),
    ]


def test_shell_injection_finding_detects_literal_expanded_shell_keyword(tmp_path):
    source = tmp_path / "unsafe_expanded_keyword.py"
    source.write_text(
        "import subprocess\n"
        "subprocess.run(command, **{\"shell\": True})\n"
        "subprocess.run(command, **{\"shell\": False})\n"
        "subprocess.run(command, **{\"shell\": True, \"shell\": False})\n"
        "subprocess.run(command, **{\"shell\": True, **{\"shell\": False}})\n",
        encoding="utf-8",
    )

    result = _scan(tmp_path, [source])

    shell_findings = [
        finding for finding in result["findings"]
        if finding["title"] == "Shell Injection Risk"
    ]
    assert [(finding["line"], finding["severity"]) for finding in shell_findings] == [
        (2, "MEDIUM"),
    ]


def test_shell_injection_finding_detects_positional_popen_shell_argument(tmp_path):
    source = tmp_path / "unsafe_positional.py"
    source.write_text(
        "import subprocess\n"
        "from subprocess import Popen as spawn\n"
        "subprocess.Popen(command, -1, None, None, None, None, None, True, True)\n"
        "spawn(command, -1, None, None, None, None, None, True, True)\n",
        encoding="utf-8",
    )

    result = _scan(tmp_path, [source])

    shell_findings = [
        finding for finding in result["findings"]
        if finding["title"] == "Shell Injection Risk"
    ]
    assert [(finding["line"], finding["severity"]) for finding in shell_findings] == [
        (3, "MEDIUM"),
        (4, "MEDIUM"),
    ]


def test_shell_injection_finding_ignores_shadowed_subprocess_name(tmp_path):
    source = tmp_path / "shadowed.py"
    source.write_text(
        "def run_with_local_object(subprocess):\n"
        "    subprocess.run(command, shell=True)\n",
        encoding="utf-8",
    )

    result = _scan(tmp_path, [source])

    assert not any(
        finding["title"] == "Shell Injection Risk" for finding in result["findings"]
    )


def test_shell_injection_finding_ignores_function_shadowing_import(tmp_path):
    source = tmp_path / "function_shadow.py"
    source.write_text(
        "import subprocess\n"
        "def subprocess():\n"
        "    return None\n"
        "subprocess.run(command, shell=True)\n",
        encoding="utf-8",
    )

    result = _scan(tmp_path, [source])

    assert not any(
        finding["title"] == "Shell Injection Risk" for finding in result["findings"]
    )


def test_shell_injection_finding_skips_class_scope_when_resolving_method_name(tmp_path):
    source = tmp_path / "class_scope.py"
    source.write_text(
        "import subprocess\n"
        "class Runner:\n"
        "    subprocess = object()\n"
        "    def run(self):\n"
        "        subprocess.run(command, shell=True)\n",
        encoding="utf-8",
    )

    result = _scan(tmp_path, [source])

    shell_findings = [
        finding for finding in result["findings"]
        if finding["title"] == "Shell Injection Risk"
    ]
    assert [(finding["line"], finding["severity"]) for finding in shell_findings] == [
        (5, "MEDIUM"),
    ]


def test_shell_injection_finding_supports_dotted_subprocess_import(tmp_path):
    source = tmp_path / "unsafe_dotted_import.py"
    source.write_text(
        "import subprocess.tools\n"
        "subprocess.run(command, shell=True)\n",
        encoding="utf-8",
    )

    result = _scan(tmp_path, [source])

    shell_findings = [
        finding for finding in result["findings"]
        if finding["title"] == "Shell Injection Risk"
    ]
    assert [(finding["line"], finding["severity"]) for finding in shell_findings] == [
        (2, "MEDIUM"),
    ]

