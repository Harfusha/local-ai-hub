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
