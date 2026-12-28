from local_ai_hub.preprocess import ProjectPreprocessor
from local_ai_hub.preprocess_cards import _normalize_generated_card


def test_generated_card_removes_only_blank_string_entries():
    original = {
        "purpose": "Tracks inventory",
        "symbols": [],
        "dependencies": ["  ", " sqlite ", ""],
        "side_effects": [],
        "risks": [],
        "tests": [],
        "keywords": ["inventory"],
    }
    assert not ProjectPreprocessor._valid_enriched_file_card(original)
    normalized = _normalize_generated_card(original)
    assert normalized["dependencies"] == ["sqlite"]
    assert original["dependencies"] == ["  ", " sqlite ", ""]
    assert ProjectPreprocessor._valid_enriched_file_card(normalized)


def test_generated_card_keeps_invalid_types_and_unknown_fields_rejected():
    assert not ProjectPreprocessor._valid_enriched_file_card(
        _normalize_generated_card({"purpose": "x", "dependencies": [42], "unexpected": True})
    )
