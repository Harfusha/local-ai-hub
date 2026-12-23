import hashlib

from local_ai_hub import repo_knowledge_discovery, source_business_guards
from local_ai_hub.preprocess_cards import _business_logic_failure_code


def _publish(root, source, monkeypatch):
    path = root / "billing.py"
    path.write_bytes(source)
    monkeypatch.setattr(repo_knowledge_discovery, "auto_publish_authorized", lambda *_: True)
    return repo_knowledge_discovery.publish_source_business_candidates(
        {}, str(root), "billing.py", hashlib.sha256(source).hexdigest(),
    )


def test_oversized_source_is_an_analysis_limit_not_publication_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(source_business_guards, "BUSINESS_SOURCE_MAX_BYTES", 1)

    outcome = _publish(tmp_path, b"def charge(): return True\n", monkeypatch)

    assert outcome == "analysis_limited"


def test_unavailable_business_parser_is_an_analysis_limit(tmp_path, monkeypatch):
    def unavailable(*_args, **_kwargs):
        raise source_business_guards._BusinessParserUnavailable

    monkeypatch.setattr(source_business_guards, "source_business_rule_evidence", unavailable)

    outcome = _publish(tmp_path, b"def charge(): return True\n", monkeypatch)

    assert outcome == "analysis_limited"


def test_generation_failure_diagnostic_keeps_only_safe_code():
    assert _business_logic_failure_code({"error_code": "invalid_source_span"}) == "invalid_source_span"
    assert _business_logic_failure_code({"error": "provider text with sensitive details"}) == "unspecified"
