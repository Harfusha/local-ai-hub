"""Curated source-observation regression cases, not independent model review."""

import hashlib

import pytest

from local_ai_hub.source_business_guards import source_business_rule_evidence


CASES = (
    ("refund.py", "def refund(age):\n    if age > 10:\n        raise RefundExpired()\n    return issue_refund()\n",
     ("age > 10",)),
    ("pricing.py", "def total(price, quantity):\n    return price * quantity\n", ("price * quantity",)),
    ("logging.py", "# if paid: ship()\ndef debug(x):\n    print(x)\n", ()),
    ("orders.sql", "CREATE TABLE orders (amount int CHECK (amount >= 0));\n", ("amount >= 0",)),
    ("report.sql", "SELECT amount FROM orders;\n", ()),
    ("policy.md", "Refunds must be approved.\nObjednávky musí být zaplaceny před odesláním.\n",
     ("Refunds must be approved", "Objednávky musí být zaplaceny")),
    ("notes.md", "The dashboard shows order totals.\n", ()),
    ("shipping.ts", "function ship(order: Order) { if (!order.paid) { throw new Error('unpaid'); } }",
     ("order.paid",)),
    ("logging.ts", "function debug(x: number) { console.log(x); }", ()),
)


@pytest.mark.parametrize(("name", "source", "expected"), CASES, ids=[case[0] for case in CASES])
def test_source_observations_match_curated_boundaries(tmp_path, name, source, expected):
    if name.endswith(".ts"):
        from local_ai_hub.treesitter_parser import is_treesitter_available

        if not is_treesitter_available("typescript"):
            pytest.skip("optional TypeScript parser unavailable")
    path = tmp_path / name
    data = source.encode("utf-8")
    path.write_bytes(data)
    rows = source_business_rule_evidence(path, hashlib.sha256(data).hexdigest(), strict=True)
    unmatched = set(range(len(expected)))
    for row in rows:
        matches = [index for index in unmatched if expected[index] in row["quote"]]
        assert len(matches) == 1, (name, "unexpected or duplicate observation", row)
        unmatched.remove(matches[0])
    assert not unmatched, (name, "missing observations", [expected[index] for index in unmatched])
