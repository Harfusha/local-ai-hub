import hashlib

import pytest

from local_ai_hub.source_business_guards import _BusinessParserUnavailable, source_business_rule_evidence


@pytest.fixture(autouse=True)
def isolate_parser_breaker(monkeypatch):
    # Earlier tests can trip the process-lifetime breaker. Exercise real
    # grammar parsing independently of that earlier workload.
    from local_ai_hub import treesitter_parser

    monkeypatch.setattr(treesitter_parser, "_WORKER_DISABLED_CAUSE", None)


@pytest.mark.parametrize(("suffix", "source", "guard_line", "exit_text"), [
    (".go", 'package orders\nfunc Ship(paid bool) error {\n paid = check(paid)\n'
     ' if !paid { return errors.New("unpaid") }\n return nil\n}\n', 4, "errors.New"),
    (".go", 'package orders\nfunc Ship() (Order, error) {\n order, err := load()\n'
     ' if err != nil { return Order{}, err }\n return order, nil\n}\n', 4, ", err"),
    (".rs", 'fn ship(paid: bool) -> Result<(), Error> {\n let paid = paid;\n'
     ' if !paid { return Err(Error::Unpaid); }\n Ok(())\n}\n', 3, "Err"),
    (".cpp", 'void ship(bool paid) {\n normalize();\n'
     ' if (!paid) { throw Unpaid(); }\n}\n', 3, "throw"),
])
def test_explicit_failure_guards_after_statements(tmp_path, suffix, source, guard_line, exit_text):
    path = tmp_path / ("orders" + suffix)
    path.write_bytes(source.encode())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    observations = source_business_rule_evidence(path, digest, strict=True)
    matching = [item for item in observations if item.get("line_start") == guard_line
                and exit_text in item["quote"]]
    assert matching, observations
    assert "when reached" in matching[0]["value"]
    assert matching[0]["quote"] in source
    path.write_bytes((source + "\n").encode())
    with pytest.raises(_BusinessParserUnavailable):
        source_business_rule_evidence(path, digest, strict=True)


@pytest.mark.parametrize(("suffix", "source"), [
    (".go", "package orders\nfunc Count(x int) int { if x > 0 { return x }; return 0 }"),
    (".rs", "fn count(x: i32) -> i32 { if x > 0 { return x; } 0 }"),
    (".cpp", "int count(int x) { if (x > 0) { return x; } return 0; }"),
])
def test_ordinary_branches_are_not_failure_guards(tmp_path, suffix, source):
    path = tmp_path / ("count" + suffix)
    path.write_bytes(source.encode())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert not any("when reached" in item["value"] for item in
                   source_business_rule_evidence(path, digest, strict=True))


@pytest.mark.parametrize(("suffix", "source", "exit_text"), [
    (".py", "def ship(paid):\n state = normalize()\n if not paid:\n  raise ValueError('unpaid')\n return state\n", "raise"),
    (".js", 'function ship(paid) {\n const state = read();\n if (!paid) { throw new Error("unpaid"); }\n return state;\n}', "throw"),
    (".ts", 'function ship(paid: boolean) {\n const state = read();\n if (!paid) { throw new Error("unpaid"); }\n return state;\n}', "throw"),
    (".cs", "class Orders { bool Ship(bool paid) {\n var state = Read();\n if (!paid) { return false; }\n return true;\n} }", "return false"),
    (".java", "class Orders { boolean ship(boolean paid) {\n int state = read();\n if (!paid) { return false; }\n return true;\n} }", "return false"),
])
def test_direct_guards_after_initial_work_are_source_bound(tmp_path, suffix, source, exit_text):
    path = tmp_path / ("orders" + suffix)
    path.write_bytes(source.encode())
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    observations = source_business_rule_evidence(path, digest, strict=True)
    assert any(item.get("line_start") == 3 and exit_text in item["quote"]
               and "when reached" in item["value"] for item in observations), observations


def test_failed_business_extraction_is_not_cached_as_empty_success(monkeypatch):
    from local_ai_hub import treesitter_parser
    from local_ai_hub.source_business_guards import _cached_parsed_business_observations

    calls = []

    def failed(*args, **kwargs):
        calls.append(1)
        return {"status": "ok", "business_status": "failed"}

    monkeypatch.setattr(treesitter_parser, "parse_treesitter_with_status", failed)
    for _ in range(2):
        with pytest.raises(_BusinessParserUnavailable, match="business parser unavailable: failed"):
            _cached_parsed_business_observations("unique failed business extraction", "rust")
    assert len(calls) == 2


def test_disabled_parser_preserves_cause(monkeypatch):
    from local_ai_hub import treesitter_parser
    from local_ai_hub.source_business_guards import _cached_parsed_business_observations

    monkeypatch.setattr(treesitter_parser, "parse_treesitter_with_status", lambda *a, **kw: {
        "status": "unavailable", "fallback_reason": "worker_disabled",
        "worker_disabled_cause": "worker_timeout:TimeoutError",
    })
    with pytest.raises(_BusinessParserUnavailable, match="worker_disabled: worker_timeout:TimeoutError"):
        _cached_parsed_business_observations("unique disabled parser cause", "rust")


@pytest.mark.parametrize(("suffix", "source", "quote", "exit_text", "count"), [
    (".php", """<?php
// Přístup:
class OrdersController {
    public function approve($allowed) {
        if (!$allowed) {
            $this->log('denied');
            throw new ForbiddenException();
        }
    }
}""", """if (!$allowed) {
            $this->log('denied');
            throw new ForbiddenException();
        }""", "throw new ForbiddenException()", 1),
    (".php", """<?php class Orders {
public function confirm($ok) {
    if (!$ok) { Audit::note($this->id); audit('denied'); return false; }
    return true;
}
}""", "if (!$ok) { Audit::note($this->id); audit('denied'); return false; }", "return false", 2),
    (".cs", """class Orders { bool Ship(bool paid) {
    if (!paid) { Audit.Warn("denied"); return false; }
    return true;
} }""", 'if (!paid) { Audit.Warn("denied"); return false; }', "return false", 1),
    (".js", """function ship(paid) {
    if (!paid) { audit(); log("denied"); notify(); throw new Error("denied"); }
}""", 'if (!paid) { audit(); log("denied"); notify(); throw new Error("denied"); }', 'throw new Error("denied")', 3),
    (".rs", """fn ship(paid: bool) -> Result<(), Error> {
    if !paid { core::audit(&paid); return Err(Error::Denied); }
    Ok(())
}""", "if !paid { core::audit(&paid); return Err(Error::Denied); }", "return Err(Error::Denied)", 1),
    (".go", """package orders
func Ship(paid bool) error {
    if !paid { audit.Log("denied"); return errors.New("denied") }
    return nil
}""", 'if !paid { audit.Log("denied"); return errors.New("denied") }', 'return errors.New("denied")', 1),
])
def test_direct_logged_guard_preserves_literal_exit_and_source_identity(tmp_path, suffix, source, quote, exit_text, count):
    path = tmp_path / ("orders" + suffix)
    data = source.encode()
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    for limit in (16, None):
        observations = source_business_rule_evidence(path, digest, strict=True, observation_limit=limit)
        observed = [item for item in observations if "the branch contains" in item["value"]]
        assert len(observed) == 1, observations
        row = observed[0]
        anchor = source.index(quote)
        assert row["quote"] == quote
        assert row["line_start"] == source.count("\n", 0, anchor) + 1
        assert f"{count} preceding call" in row["value"] and exit_text in row["value"]
        assert row["value"].endswith("Verify its domain meaning.")
    path.write_bytes(data + b"\n")
    with pytest.raises(_BusinessParserUnavailable):
        source_business_rule_evidence(path, digest, strict=True)


@pytest.mark.parametrize("branch", [
    "flag = false; return false;",  # assignment
    "if (other) { audit(); } return false;",  # nested control
    "return false; audit(); return false;",  # earlier exit
    "audit(); return true;",  # not an accepted failure outcome
    "audit(flag = false); return false;",  # argument assignment
    "audit(other ? 1 : 0); return false;",  # conditional argument
    "audit(() => { return false; }); return false;",  # callback body
    "audit(log()); return false;",  # nested call
    "audit(); audit(); audit(); audit(); return false;",  # outside bounded prefix
    "audit('" + ("x" * 510) + "'); return false;",  # outside existing citation bound
])
def test_complex_or_unbounded_branch_is_not_new_direct_logged_guard(tmp_path, branch):
    source = f"function approve(flag, other) {{ if (!flag) {{ {branch} }} return true; }}"
    path = tmp_path / "orders.js"
    path.write_bytes(source.encode())
    digest = hashlib.sha256(source.encode()).hexdigest()
    observations = source_business_rule_evidence(path, digest, strict=True)
    assert not any("the branch contains" in item["value"] for item in observations)


def test_logged_guard_does_not_infer_else_branch_rule(tmp_path):
    source = "function approve(flag) { if (!flag) { audit(); return false; } else { return true; } }"
    path = tmp_path / "orders.js"
    path.write_bytes(source.encode())
    observations = source_business_rule_evidence(path, hashlib.sha256(source.encode()).hexdigest(), strict=True)
    assert not any("the branch contains" in item["value"] for item in observations)


@pytest.mark.parametrize(("suffix", "source", "quote", "functions", "lines"), [
    (".cs", """class Orders {
    void Approve(bool paid) {
        if (!paid) { throw new InvalidOperationException(); }
    }
    void Release(bool paid) {
        Audit();
        if (!paid) { throw new InvalidOperationException(); }
    }
}""", "if (!paid) { throw new InvalidOperationException(); }", ("Approve", "Release"), (3, 7)),
    (".js", """function approve(paid) {
    if (!paid) { throw new Error("denied"); }
}
function release(paid) {
    audit();
    if (!paid) { throw new Error("denied"); }
}""", 'if (!paid) { throw new Error("denied"); }', ("approve", "release"), (2, 6)),
    (".cs", """class Orders {
    bool Approve(bool paid) {
        if (!paid) { return false; }
        return true;
    }
    bool Release(bool paid) {
        Audit();
        if (!paid) { return false; }
        return true;
    }
}""", "if (!paid) { return false; }", ("Approve", "Release"), (3, 8)),
])
def test_identical_guards_in_distinct_locations_keep_both_citations(tmp_path, suffix, source, quote, functions, lines):
    from local_ai_hub.source_slice import locate_source_quotes
    path = tmp_path / ("orders" + suffix)
    data = source.encode()
    path.write_bytes(data)
    digest = hashlib.sha256(data).hexdigest()
    for limit in (16, None):
        observations = source_business_rule_evidence(path, digest, strict=True, observation_limit=limit)
        rows = [item for item in observations if item["quote"] == quote]
        assert [row["line_start"] for row in rows] == list(lines)
        assert [fn for fn, row in zip(functions, rows) if f"In {fn}," in row["value"]] == list(functions)
        assert "when reached" not in rows[0]["value"] and "when reached" in rows[1]["value"]
        located = locate_source_quotes(str(tmp_path), path.name, [row["quote"] for row in rows],
                                       line_starts=[row["line_start"] for row in rows],
                                       expected_file_sha256=digest)
        assert located["success"] is True
        assert located["matches"] == [{"start_line": line, "end_line": line} for line in lines]
    path.write_bytes(data + b"\n")
    stale = locate_source_quotes(str(tmp_path), path.name, [quote, quote], line_starts=list(lines),
                                 expected_file_sha256=digest)
    assert stale["success"] is False
    with pytest.raises(_BusinessParserUnavailable):
        source_business_rule_evidence(path, digest, strict=True)


def test_same_line_identical_guard_remains_ambiguous_for_source_locator(tmp_path):
    from local_ai_hub.source_slice import locate_source_quotes
    quote = 'if (!paid) { throw new Error("denied"); }'
    source = f"function approve(paid) {{ {quote} }} function release(paid) {{ audit(); {quote} }}"
    path = tmp_path / "orders.js"
    path.write_bytes(source.encode())
    digest = hashlib.sha256(source.encode()).hexdigest()
    observations = source_business_rule_evidence(path, digest, strict=True)
    rows = [item for item in observations if item["quote"] == quote]
    assert len(rows) == 1 and rows[0]["line_start"] == 1
    located = locate_source_quotes(str(tmp_path), path.name, [quote], line_starts=[1], expected_file_sha256=digest)
    assert located["success"] is True and located["matches"] == [None]
