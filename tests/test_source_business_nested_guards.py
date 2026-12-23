import hashlib

from local_ai_hub.source_business_guards import source_business_rule_evidence


def test_nested_python_guards_preserve_branch_provenance(tmp_path):
    source = tmp_path / "policy.py"
    text = (
        "def checkout(member, balance, blocked):\n"
        "    if member:\n"
        "        if balance < 0:\n"
        "            raise ValueError('balance')\n"
        "    else:\n"
        "        if blocked:\n"
        "            return False\n"
        "    for item in []:\n"
        "        if item:\n"
        "            raise RuntimeError()\n"
    )
    source.write_text(text, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rules = [item for item in source_business_rule_evidence(source, digest) if item["field"] == "business_rules"]
    nested = [item for item in rules if "when reached" in item["value"]]
    assert len(nested) == 2
    assert "under member" in nested[0]["value"]
    assert "under not (member)" in nested[1]["value"]
    assert all(item["quote"] in source.read_bytes().decode("utf-8") for item in nested)
    assert all("RuntimeError" not in item["quote"] for item in nested)


def test_nested_boolean_decisions_keep_enclosing_conditions(tmp_path):
    source = tmp_path / "policy.py"
    source.write_bytes(
        b"def allowed(member, paid, enabled):\n"
        b"    if member:\n"
        b"        if paid:\n"
        b"            return True\n"
        b"    else:\n"
        b"        return enabled and paid\n"
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rules = source_business_rule_evidence(source, digest)
    decisions = [item for item in rules if item.get("source_kind") == "python_return_decision"]
    assert len(decisions) == 2
    assert "under member" in decisions[0]["value"]
    assert "under not (member)" in decisions[1]["value"]
    assert all(item["quote"] in source.read_bytes().decode() for item in decisions)
