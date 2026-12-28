"""Literal mixed production/test source controls; no real corpus or models."""
import hashlib
from concurrent.futures import Future

import pytest

from local_ai_hub import treesitter_parser as parser
from local_ai_hub import source_business_guards as observations

RUST = '''// Přesný zdroj
#[cfg(test)]
// attached comment
#[allow(dead_code)]
mod fixture {
    fn fake() -> Result<(), Error> {
        if !fake_paid() { return Err(Fake); }
        Ok(())
    }
}
#[test]
fn sample() { if !fake_token() { panic!("fake"); } }
#[cfg(not(test))]
mod actual { fn real() -> Result<(), Error> { if !paid() { return Err(Unpaid); } Ok(()) } }
#[cfg(any(test, feature = "checks"))]
fn feature_rule() -> Result<(), Error> { if !enabled() { return Err(Disabled); } Ok(()) }
mod tests { fn utility() -> Result<(), Error> { if !valid() { return Err(Invalid); } Ok(()) } }
fn after() -> Result<(), Error> { if !ready() { return Err(NotReady); } Ok(()) }
'''
CS = '''// Přesný zdroj
using Xunit;
class C {
 [Fact] public void Mock() { if (!FakePaid()) throw new Fake(); }
 [global::Xunit.Theory, InlineData(2)] public bool MockDecision(int x) { return x > 2; }
 [Xunit.FactAttribute] public void MockTransition(Order order) { if (order.State == "pending") { order.State = "fake"; } }
 [Factish] public void NameOnly() { if (!Known()) throw new Unknown(); }
 [Marker(Fact)] public void ArgumentOnly() { if (!Valid()) throw new Invalid(); }
 [return: Fact] public bool ReturnTarget(int x) { return x != 9; }
 [method: Fact] public bool FakeMethodTarget(int x) { return x != 8; }
 public void After() { if (!Paid()) throw new Unpaid(); }
 public bool ActualDecision(int x) { return x >= 5; }
 public void ActualTransition(Order order) { if (order.State == "pending") { order.State = "actual"; } }
}
'''
CS_SHADOWED = '''using Xunit;
using Fact = Local.FactAttribute;
class C {
 [Fact] public void Real() { if (!Paid()) throw new Unpaid(); }
 [global::Xunit.Fact] public void Test() { if (!Fake()) throw new Fake(); }
}
'''


def require_parser(language):
    if not parser.is_treesitter_available(language):
        pytest.skip(f"actual {language} parser unavailable")


def exact_rows(tmp_path, source, suffix, *, test=False, full=False):
    path = tmp_path / f"mixed{suffix}"
    path.write_text(source, encoding="utf-8")
    dg = hashlib.sha256(path.read_bytes()).hexdigest()
    rows = observations.source_business_rule_evidence(
        path, dg, strict=True, include_test_code=test, observation_limit=None if full else 16)
    lines = source.splitlines()
    for row in rows:
        quote = row["quote"]
        assert quote.splitlines()[0] in lines[row["line_start"] - 1]
        assert quote in source
    return rows


@pytest.mark.parametrize("full", [False, True])
@pytest.mark.parametrize(("language", "suffix", "source", "fake", "actual"), [
 ("rust", ".rs", RUST, ["fake_paid()", "fake_token()"], ["paid()", "enabled()", "valid()", "ready()"]),
 ("csharp", ".cs", CS, ["FakePaid()", "x > 2", '"fake"', "x != 8"], ["Known()", "Valid()", "Paid()", "x >= 5", '"actual"', "x != 9"]),
])
def test_exact_inline_test_scope_and_explicit_evidence(tmp_path, language, suffix, source, fake, actual, full):
    require_parser(language)
    # Explicit-first and default-first must never share the wrong cached receipt.
    observations._cached_parsed_business_observations.cache_clear()
    observations._cached_full_business_observations.cache_clear()
    test_rows = exact_rows(tmp_path, source, suffix, test=True, full=full)
    production = exact_rows(tmp_path, source, suffix, full=full)
    for marker in fake:
        assert any(marker in row["quote"] for row in test_rows), marker
        assert not any(marker in row["quote"] for row in production), marker
    for marker in actual:
        assert any(marker in row["quote"] for row in production), marker
    assert production == [row for row in test_rows if not any(marker in row["quote"] for marker in fake)]
    observations._cached_parsed_business_observations.cache_clear()
    observations._cached_full_business_observations.cache_clear()
    assert exact_rows(tmp_path, source, suffix, full=full) == production
    assert exact_rows(tmp_path, source, suffix, test=True, full=full) == test_rows
    assert exact_rows(tmp_path, source, suffix, full=full) == production
    # Structural symbol/sequence result is not narrowed by the business filter.
    normal = parser.parse_treesitter_with_status(source, language, include_business_guards=True)
    explicit = parser.parse_treesitter_with_status(source, language, include_business_guards=True, include_test_code=True)
    assert normal["result"] == explicit["result"]
    assert normal["business_sequences"] == explicit["business_sequences"]


@pytest.mark.parametrize("source", [CS_SHADOWED, '''using Xunit;
class FactAttribute : System.Attribute {}
class C { [Fact] void Real() { if (!Paid()) throw new Unpaid(); }
[global::Xunit.Fact] void Test() { if (!Fake()) throw new Fake(); } }''', '''class C {
 [Fact] void Real() { if (!Paid()) throw new Unpaid(); }
 [global::Xunit.Fact] void Test() { if (!Fake()) throw new Fake(); }
}'''])
def test_csharp_bare_unknown_or_same_file_shadow_is_not_excluded(tmp_path, source):
    require_parser("csharp")
    normal = exact_rows(tmp_path, source, ".cs")
    assert any("Paid()" in row["quote"] for row in normal)
    assert not any("Fake()" in row["quote"] for row in normal)
    assert any("Fake()" in row["quote"] for row in exact_rows(tmp_path, source, ".cs", test=True))


@pytest.mark.parametrize(("language", "suffix", "source"), [
 ("rust", ".rs", '#[cfg(test)] mod fixture {' + ''.join(f'fn f{i}() {{ if !fake{i}() {{ panic!("fake"); }} }}\n' for i in range(24)) + '}\nfn production() { if !actual() { panic!("real"); } }'),
 ("csharp", ".cs", 'using Xunit; class C {' + ''.join(f'[Fact] void F{i}() {{ if (!Fake{i}()) throw new Fake(); }}\n' for i in range(24)) + 'void Real() { if (!actual()) throw new Real(); } }'),
])
def test_skip_scopes_before_preview_evidence_limit(tmp_path, language, suffix, source):
    require_parser(language)
    default = exact_rows(tmp_path, source, suffix)
    assert len(default) == 1 and "actual()" in default[0]["quote"]
    explicit = exact_rows(tmp_path, source, suffix, test=True, full=True)
    assert len(explicit) == 25 and any("actual()" in row["quote"] for row in explicit)


def test_isolated_dispatch_transports_explicit_flag(monkeypatch):
    require_parser("rust")
    calls = []
    class Pool:
        def submit(self, function, *args):
            calls.append(args)
            result = Future()
            result.set_result(function(*args))
            return result
    # Exercise the actual dispatch argument list and actual worker entrypoint.
    # The future is local; this is not a native Windows process qualification.
    monkeypatch.setattr(parser, "_get_worker_pool", lambda: Pool())
    monkeypatch.setattr(parser, "_use_isolated_worker", lambda: True)
    monkeypatch.setattr(parser, "_IN_WORKER", True)
    default = parser.parse_treesitter_with_status(RUST, "rust", include_business_guards=True)
    explicit = parser.parse_treesitter_with_status(RUST, "rust", include_business_guards=True, full_business=True, include_test_code=True)
    assert calls[0] == (RUST, "rust", None, True)
    assert calls[1] == (RUST, "rust", None, True, True, False, True)
    assert not any("fake_paid()" in row["quote"] for row in default["business_guards"])
    assert any("fake_paid()" in row["quote"] for row in explicit["business_guards"])


@pytest.mark.parametrize(("language", "suffix", "source", "fakes", "actual"), [
 ("rust", ".rs", RUST, ["fake_paid()", "fake_token()"], "enabled()"),
 ("csharp", ".cs", CS, ["FakePaid()", '"fake"', "x != 8"], "Paid()"),
])
def test_actual_source_publication_excludes_explicit_inline_test_rules(tmp_path, language, suffix, source, fakes, actual):
    require_parser(language)
    import json
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
    root = tmp_path / "project"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    path = root / ("Mixed" + suffix)
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), path.name, digest) == "published"
    catalog = RepoKnowledgeStore(root).catalog()
    records = [row["record"] for row in catalog["records"] if row["record"]["kind"] in {"business_rule", "process"}]
    assert records
    lines = source.splitlines()
    citations = []
    for record in records:
        assert record["provenance"]["origin_kind"] == "deterministic"
        for evidence in record["evidence"]:
            assert evidence["path"] == path.name and evidence["content_digest"] == digest
            citations.append("\n".join(lines[evidence["start_line"] - 1:evidence["end_line"]]))
    assert any(actual in citation for citation in citations)
    assert not any(fake in citation for citation in citations for fake in fakes)
