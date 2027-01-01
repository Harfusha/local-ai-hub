"""File-card evidence is exact source provenance, not semantic verification."""
from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_cards import _has_grounded_purpose_claim


def _card(purpose, purpose_quote, evidence):
    return {
        "purpose": purpose,
        "business_rules": [row["value"] for row in evidence if isinstance(row, dict) and row.get("field") == "business_rules"],
        "evidence": [{"field": "purpose", "value": purpose, "quote": purpose_quote}, *evidence],
        "symbols": [], "dependencies": [], "side_effects": [],
        "risks": [], "tests": [], "keywords": [],
    }


def _rule(value, quote):
    return {"field": "business_rules", "value": value, "quote": quote}


def test_casefold_only_quote_cannot_persist_file_card_rule():
    source = 'def eligible(mode):\n    return mode == "READY"\n    # Straße\n'
    purpose = "Report whether the mode permits the action"
    valid = _rule("Requires the READY mode", 'return mode == "READY"')
    wrong_case = _rule("Claims a lowercase mode", 'return mode == "ready"')
    wrong_unicode = _rule("Claims expanded spelling", "# STRASSE")
    baseline = {"epistemic_class": "deterministic_fact", "symbols": ["eligible"]}
    card = _card(purpose, "def eligible(mode):", [valid, wrong_case, wrong_unicode])
    grounded = ProjectPreprocessor._ground_card_data(card, "fixture.py", source, baseline)
    assert grounded["business_rules"] == [valid["value"]]
    assert grounded["evidence"] == [
        {"field": "purpose", "value": purpose, "quote": "def eligible(mode):"}, valid,
    ]
    assert grounded["symbols"] == ["eligible"]
    assert grounded["epistemic_class"] == "llm_draft"
    assert _has_grounded_purpose_claim(grounded, source)


def test_quote_validation_keeps_exact_unicode_and_existing_invalid_denials():
    source = 'def state():\n    return "Straße"\n'
    purpose = "Returns a state string"
    valid = _rule("Returns the written spelling", 'return "Straße"')
    invalid = [_rule("Empty", ""), _rule("Whitespace", " "), _rule("Absent", "no such excerpt"),
               _rule("Wrong type", 123), {"field": "unknown", "value": "Ignore", "quote": "def state():"}]
    grounded = ProjectPreprocessor._ground_card_data(
        _card(purpose, "def state():", [valid, *invalid]), "fixture.py", source,
    )
    assert grounded["business_rules"] == [valid["value"]]
    assert grounded["evidence"][-1] == valid
    assert len(grounded["evidence"]) == 2
    assert grounded["epistemic_class"] == "llm_draft"


def test_exact_quote_provenance_does_not_upgrade_semantic_support():
    source = "def thresholds():\n    return 17"
    # Exact quote is provenance only, even when the draft claim isn't entailed.
    purpose = "Returns a value"
    unverified = _rule("Returns nineteen", "return 17")
    grounded = ProjectPreprocessor._ground_card_data(
        _card(purpose, "def thresholds():", [unverified]), "fixture.py", source,
    )
    assert grounded["business_rules"] == [unverified["value"]]
    assert grounded["epistemic_class"] == "llm_draft"
    assert "confidence" not in grounded


def test_overlong_exact_quote_existing_grounding_behavior_is_unchanged():
    # The generation schema separately caps quotes at 500. Direct grounding
    # retains the existing bounded projection instead of changing that API.
    source = "def sample():\n#" + "x" * 510
    purpose = "Sample function"
    too_long = _rule("Candidate", "#" + "x" * 510)
    grounded = ProjectPreprocessor._ground_card_data(
        _card(purpose, "def sample():", [too_long]), "fixture.py", source,
    )
    assert grounded["evidence"][-1]["quote"] == too_long["quote"][:500]
    assert grounded["epistemic_class"] == "llm_draft"
