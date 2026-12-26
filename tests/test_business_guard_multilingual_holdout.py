"""Synthetic multilingual source cases; not independently reviewed quality labels."""

import hashlib

import pytest

from local_ai_hub.source_business_guards import python_guard_evidence


@pytest.mark.parametrize(("source", "condition", "quote"), [
    ("def refund(paid):\n    if not paid:\n        return False\n", "not paid",
     "if not paid:\n        return False"),
    ("def vrátit(zaplaceno):\n    if not zaplaceno:\n        return False\n", "not zaplaceno",
     "if not zaplaceno:\n        return False"),
    ("def erstatten(überwiesen):\n    if not überwiesen:\n        return False\n", "not überwiesen",
     "if not überwiesen:\n        return False"),
])
def test_guard_evidence_preserves_multilingual_source(tmp_path, source, condition, quote):
    path = tmp_path / "rules.py"
    path.write_bytes(source.encode("utf-8"))
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    evidence = python_guard_evidence(path, digest)
    assert len(evidence) == 1
    assert evidence[0]["line_start"] == 2
    assert evidence[0]["quote"] == quote
    assert condition in evidence[0]["value"]
    assert python_guard_evidence(path, "0" * 64) == []


def test_multilingual_comments_do_not_become_business_guards(tmp_path):
    source = '# Nezaplaceno: vrať False. Nicht bezahlt: ablehnen.\ndef stav():\n    return "čeká"\n'
    path = tmp_path / "rules.py"
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert python_guard_evidence(path, digest) == []
