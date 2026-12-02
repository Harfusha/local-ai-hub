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
        "repo_knowledge.py",  # Git-first knowledge records are intentionally operator-editable.
        "token_economy.py",
        "work_orchestrator.py",
        "generated_assets.py",  # Generated setup instructions are operator-readable.
        "task_qualification.py",  # Qualification evidence is inspected by operators.
    }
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
            ancestor = node
            stable_hash_identity = False
            while ancestor in parents:
                ancestor = parents[ancestor]
                if (isinstance(ancestor, ast.Call) and isinstance(ancestor.func, ast.Attribute)
                        and ancestor.func.attr == "sha256"):
                    stable_hash_identity = True
                    break
            if (path.name != "json_utils.py" and "separators" not in keywords
                    and not has_pretty_exception and not stable_hash_identity):
                violations.append(f"{path.name}:{node.lineno}")

    assert violations == [], "noncompact production JSON: " + ", ".join(violations)
