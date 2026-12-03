import ast
import json
from pathlib import Path

from local_ai_hub.http_server import _json_bytes


def test_http_json_bytes_are_compact_without_changing_value():
    value = {"items": [{"name": "žluťoučký", "ok": True}], "count": 1}

    encoded = _json_bytes(value).decode("utf-8")

    assert encoded == '{"items":[{"name":"žluťoučký","ok":true}],"count":1}'
    assert json.loads(encoded) == value


def test_gci_production_json_dumps_are_compact():
    source_root = Path(__file__).parents[1] / "src" / "local_ai_hub"
    violations = []

    for path in sorted(source_root.glob("change_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if (isinstance(node.func.value, ast.Name) and node.func.value.id == "json"
                    and node.func.attr == "dumps"
                    and not any(keyword.arg == "separators" for keyword in node.keywords)):
                violations.append(f"{path.name}:{node.lineno}")

    assert violations == [], "noncompact GCI JSON: " + ", ".join(violations)


def test_production_json_dumps_are_compact_or_explicitly_human_readable():
    source_root = Path(__file__).parents[1] / "src" / "local_ai_hub"
    human_readable_files = {
        "agent_tasks.py",
        "artifacts.py",
        "agent_dispatcher.py",  # Direct CLI result is formatted for terminal operators.
        "benchmark.py",
        "command_broker.py",
        "deterministic.py",
        "diagnostics_export.py",  # Redacted config and archive manifest are operator-readable.
        "generator.py",
        "generated_assets.py",  # Generated capability manifests are inspected by operators.
        "repo_knowledge.py",  # Git-first knowledge records are intentionally operator-editable.
        "task_qualification.py",  # Persisted qualification records are operator-auditable.
        "token_economy.py",
        "work_orchestrator.py",
    }
    byte_sensitive_internal_dumps = {
        ("execution_admission.py", "model_input_tokens"): 2,  # Whitespace is part of the existing token estimate.
        ("owned_model.py", "_load"): 1,  # Preserve the established 65536-byte prompt metadata limit.
        ("resilience.py", "allow_execution"): 2,  # Existing circuit identity hashes are byte-stable.
    }
    observed_byte_sensitive_dumps = {key: 0 for key in byte_sensitive_internal_dumps}
    violations = []

    for path in sorted(source_root.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            if not isinstance(node.func.value, ast.Name) or node.func.value.id != "json":
                continue
            if node.func.attr != "dumps":
                continue
            keywords = {keyword.arg for keyword in node.keywords if keyword.arg}
            has_pretty_exception = "indent" in keywords and path.name in human_readable_files
            if path.name == "json_utils.py" or "separators" in keywords or has_pretty_exception:
                continue
            owner = node
            while owner in parents and not isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)):
                owner = parents[owner]
            callsite = (path.name, owner.name) if isinstance(owner, (ast.FunctionDef, ast.AsyncFunctionDef)) else None
            if (callsite in byte_sensitive_internal_dumps
                    and observed_byte_sensitive_dumps[callsite] < byte_sensitive_internal_dumps[callsite]):
                observed_byte_sensitive_dumps[callsite] += 1
                continue
            if path.name != "json_utils.py":
                violations.append(f"{path.name}:{node.lineno}")

    assert observed_byte_sensitive_dumps == byte_sensitive_internal_dumps
    assert violations == [], "noncompact production JSON: " + ", ".join(violations)
