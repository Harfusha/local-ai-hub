from __future__ import annotations

import ast
import textwrap
from typing import Any


def mutation_candidates(tree: ast.AST) -> list[dict[str, Any]]:
    inverses = {"Eq": "NotEq", "NotEq": "Eq", "Lt": "GtE", "LtE": "Gt", "Gt": "LtE", "GtE": "Lt",
                "Is": "IsNot", "IsNot": "Is", "In": "NotIn", "NotIn": "In"}
    rows: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        changes = []
        if isinstance(node, ast.Compare):
            changes = [("comparison_boundary", type(op).__name__, inverses[type(op).__name__])
                       for op in node.ops if type(op).__name__ in inverses]
        elif isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
            changes = [("arithmetic_inversion", type(node.op).__name__, "Sub" if isinstance(node.op, ast.Add) else "Add")]
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            changes = [("boolean_flip", str(node.value), str(not node.value))]
        for kind, original, replacement in changes:
            line = getattr(node, "lineno", 0)
            rows.append({"id": f"MUT_{len(rows) + 1:03d}", "type": kind, "line": line,
                         "original": original, "mutant": replacement,
                         "description": f"Replace {original} with {replacement} at L{line}"})
    return rows


def diff_mutation_candidates(diff: str, target: str | None = None) -> dict[str, Any]:
    from .semantic_quality import _diff_source_lines

    lines = _diff_source_lines(diff)
    added = _diff_source_lines(diff, added_only=True)
    if not lines or added is None:
        return {"success": False, "error_code": "invalid_diff", "error": "A valid bounded unified diff is required"}
    if target is not None:
        lines = {key: value for key, value in lines.items() if key[0] == target}
        if not lines:
            return {"success": False, "error_code": "target_not_in_diff", "error": "Target is absent from the diff"}
    groups: list[tuple[str, int, list[str]]] = []
    for (path, number), content in sorted(lines.items()):
        if not path.endswith(".py"):
            continue
        if groups and groups[-1][0] == path and groups[-1][1] + len(groups[-1][2]) == number:
            groups[-1][2].append(content)
        else:
            groups.append((path, number, [content]))
    rows: list[dict[str, Any]] = []
    incomplete = []
    for path, start, source_lines in groups:
        try:
            tree = ast.parse(textwrap.dedent("\n".join(source_lines)))
        except SyntaxError:
            incomplete.append(path)
            continue
        for row in mutation_candidates(tree):
            line = start + row["line"] - 1
            if (path, line) not in added:
                continue
            rows.append({**row, "id": f"MUT_{len(rows) + 1:03d}", "file": path, "line": line,
                         "description": f"Replace {row['original']} with {row['mutant']} at L{line}"})
    return {"success": True, "target_file": None, "mutants_count": len(rows), "mutants": rows[:50],
            "vulnerability_index": round(min(1.0, len(rows) / 20.0), 2),
            "analysis_scope": "displayed_python_additions", "complete": False,
            "unparsed_files": sorted(set(incomplete))}
