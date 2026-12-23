from local_ai_hub.preprocess_cards import _source_business_logic_candidates


def test_source_candidates_fill_missing_kinds_without_duplicates():
    inventory = {
        "evidence": [
            {"kind": "business_rule", "statement": "Reject expired tokens", "id": "r1"},
            {"kind": "business_rule", "statement": "reject expired tokens", "id": "r2"},
            {"kind": "process", "statement": "Validate then publish", "id": "p1"},
        ]
    }
    result = _source_business_logic_candidates(inventory)
    assert result["rules"] == [{
        "statement": "Reject expired tokens", "evidence_ids": ["r1"], "source_candidate": True,
    }]
    assert result["processes"][0]["evidence_ids"] == ["p1"]
    assert result["processes"][0]["source_candidate"] is True


def test_source_candidates_preserve_existing_claims():
    inventory = {
        "rules": [{"statement": "Existing rule", "evidence_ids": ["existing"]}],
        "evidence": [
            {"kind": "business_rule", "statement": "Other rule", "id": "r1"},
            {"kind": "process", "statement": "Publish", "id": "p1"},
        ],
    }
    result = _source_business_logic_candidates(inventory)
    assert result["rules"][0] == inventory["rules"][0]
    assert result["rules"][1] == {
        "statement": "Other rule", "evidence_ids": ["r1"], "source_candidate": True,
    }
    assert result["processes"][0]["evidence_ids"] == ["p1"]
