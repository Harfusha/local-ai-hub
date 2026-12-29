from contextlib import closing
import time

import pytest

from local_ai_hub.business_logic_js_graph import project_js_graph
from tests.test_business_logic_js_graph import store


@pytest.mark.parametrize("header", [
    "const valid of []",
    "let valid in {}",
    "const {check: valid} of []",
    "const [valid] of []",
    "var valid of []",
])
def test_loop_binding_hides_import_from_graph(tmp_path, header):
    root, con = store(tmp_path, {
        "a.ts": "export function valid(x: number) { return x > 0; }",
        "order.ts": ("import {valid} from './a';\n"
                     "export function order(x:number){for(" + header + "){return valid(x);}}"),
    })
    with closing(con):
        graph = project_js_graph(con, str(root), deadline=time.monotonic() + 15)
    assert graph["status"] == "available", graph
    assert graph["relationships"] == graph["evidence"] == []


@pytest.mark.parametrize(("kind", "expected"), [("let", 1), ("const", 1), ("var", 0)])
def test_only_lexical_loop_binding_expires_after_loop(tmp_path, kind, expected):
    root, con = store(tmp_path, {
        "a.js": "export function valid(x) { return x > 0; }",
        "order.js": ("import * as rules from './a.js';\n"
                     "export function order(x) {\n"
                     f"  for ({kind} rules of []) {{\n"
                     "    for (const other of []) rules.valid(other);\n"
                     "    rules.valid(x);\n"
                     "  }\n"
                     "  return rules.valid(x);\n"
                     "}"),
    })
    with closing(con):
        graph = project_js_graph(con, str(root), deadline=time.monotonic() + 15)
    assert graph["status"] == "available", graph
    assert len(graph["relationships"]) == expected
    assert not any(e["source"]["start_line"] in {4, 5} for e in graph["evidence"])
