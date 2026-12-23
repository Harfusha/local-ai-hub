import ast
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]


def test_v4_acceptance_map_references_existing_tests():
    spec = (ROOT / "docs/superpowers/specs/2026-11-25-git-first-unified-project-intelligence-v4.md").read_text(
        encoding="utf-8-sig"
    )
    document = (ROOT / "docs/PLAN_TASK_RECONCILIATION_2026-12-16.md").read_text(encoding="utf-8-sig")
    section = document.split("## V4 acceptance evidence map", 1)[1].split(
        "## Source-task crosswalk verification", 1
    )[0]
    evidence, anchors = section.split("Representative test anchors", 1)
    expected = set(re.findall(r"^\| (V4-E\d{2}) \|", spec, re.MULTILINE))
    assert expected == {f"V4-E{number:02}" for number in range(1, 19)}

    def rows(text):
        found = re.findall(r"^\| (V4-E\d{2}) \| (.*?) \|", text, re.MULTILINE)
        assert len(found) == len(expected)
        result = dict(found)
        assert set(result) == expected
        return result

    files_by_requirement, anchors_by_requirement = rows(evidence), rows(anchors)
    for requirement in sorted(expected):
        files = re.findall(r"`(test_[A-Za-z0-9_]+\.py)`", files_by_requirement[requirement])
        anchor = re.fullmatch(r"`(test_[A-Za-z0-9_]+)`", anchors_by_requirement[requirement])
        assert files and anchor, requirement
        names = set()
        for file in files:
            path = ROOT / "tests" / file
            tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=file)
            names.update(node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)))
        assert anchor.group(1) in names, (requirement, anchor.group(1), files)
