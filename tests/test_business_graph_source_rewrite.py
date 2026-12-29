"""A parsed graph must not publish citations from a replaced source snapshot."""
import os
import time
from contextlib import closing

import pytest

from local_ai_hub import business_logic_go_graph as go
from local_ai_hub import business_logic_js_graph as js
from test_business_logic_js_graph import store


@pytest.mark.parametrize(("module", "scan", "edited", "sources"), [
    (js, js.project_js_graph, "rules.ts", {
        "rules.ts": "export function eligible(n: number) { return n > 0; }\n",
        "orders.ts": ("import { eligible } from './rules.js';\n"
                      "export function create(n: number) { return eligible(n); }\n"),
    }),
    (go, go.project_go_graph, "rules/rules.go", {
        "go.mod": "module example.com/shop\n\ngo 1.24\n",
        "rules/rules.go": "package rules\nfunc Valid(n int) bool { return n > 0 }\n",
        "orders/orders.go": ('package orders\nimport r "example.com/shop/rules"\n'
                             'func Create(n int) bool { return r.Valid(n) }\n'),
    }),
])
def test_same_stat_edit_during_module_parse_invalidates_graph(tmp_path, monkeypatch, module, scan, edited, sources):
    pytest.importorskip("tree_sitter_language_pack")
    root, con = store(tmp_path, sources)
    parse = module.parse_module_links_batch
    source = root / edited

    def parse_then_edit(*args, **kwargs):
        parsed = parse(*args, **kwargs)
        assert parsed["status"] == "ok"
        before = source.stat()
        original = source.read_bytes()
        changed = original.replace(b"> 0", b"> 9")
        assert changed != original
        source.write_bytes(changed)
        os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
        after = source.stat()
        assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
        return parsed

    with closing(con):
        assert len(scan(con, str(root), deadline=time.monotonic() + 10)["relationships"]) == 1
        monkeypatch.setattr(module, "parse_module_links_batch", parse_then_edit)
        result = scan(con, str(root), deadline=time.monotonic() + 10)
        assert result == {"status": "source_unavailable", "relationships": [], "evidence": []}
