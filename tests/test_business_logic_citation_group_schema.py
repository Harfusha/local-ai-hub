"""Complete source-link groups must be representable by the generation schema."""
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from local_ai_hub.budget import estimate_tokens
from local_ai_hub.preprocess import PROJECT_SCHEMA
from local_ai_hub.preprocess_cards import (
    _fit_project_business_prompt,
    _include_verified_source_links,
    _merge_project_source_links,
    _project_business_generation_schema,
    _project_generation_prompt,
    _validated_project_business_logic,
)


def _graph(paths):
    evidence = []
    for index,(path,quote) in enumerate(paths.items()):
        evidence.append({"id":f"source-{index}","source":{"path":path,"quote":quote}})
    return {"status":"available","evidence":evidence,"relationships":[{
        "source_entity":"Create","target_entity":"Valid","statement":"Create calls valid.",
        "evidence_ids":[item["id"] for item in evidence],
    }]}


def _fit(inventory, *, budget=20000):
    policy = SimpleNamespace(profile=lambda *a, **k: SimpleNamespace(prompt_budget_tokens=budget))
    return _fit_project_business_prompt({}, {}, [], inventory,
        lambda n, group: _project_business_generation_schema(PROJECT_SCHEMA,n,group),
        policy,"configured","system",1400)


def _ordinary(count=4):
    return [{"id":f"ordinary-{i}","kind":"business_rule","statement":f"Order rule {i}.",
             "source":{"path":"ordinary.py","quote":f"order rule {i} is checked"}}
            for i in range(count)]


@pytest.mark.parametrize("kind,paths",[
    ("rust",{
        "Cargo.toml":'[package]\nname = "shop"\nversion = "0.1.0"\nedition = "2021"\n',
        "src/lib.rs":"pub mod rules;\npub mod orders;\n",
        "src/rules.rs":"pub fn valid(n: i32) -> bool { n > 0 }\n",
        "src/orders.rs":"pub fn create(n: i32) -> bool { check(n) && crate::rules::valid(n) }\n",
    }),
    ("python",{
        "shop/__init__.py":"from .orders import create",
        "shop/rules.py":"def valid(n): return n > 0",
        "shop/orders.py":"def create(n): return valid(n)",
        "shop/config.py":"from .rules import valid",
    }),
    ("sql",{
        "customers.sql":"CREATE TABLE customers (id INTEGER PRIMARY KEY);",
        "orders.sql":"CREATE TABLE orders (id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers(id));",
        "queries.sql":"SELECT * FROM orders",
    }),
])
def test_complete_real_shape_group_is_admitted_by_schema_and_partial_group_rejected(kind,paths):
    inventory = _merge_project_source_links({"coverage":{},"evidence":_ordinary()},[(kind,_graph(paths))],24)
    fitted = _fit(inventory)
    assert fitted is not None
    prompt, supplied, schema = fitted
    payload = json.loads(prompt)["business_logic_evidence"]
    group = [item for item in inventory["evidence"] if item.get("source_relation_id")]
    aliases = [item["id"] for item in payload if item.get("source_relation_id")]
    assert len(group) == len(paths) == len(aliases)
    assert {item["id"] for item in group} <= supplied
    assert estimate_tokens(prompt)+estimate_tokens("system")+estimate_tokens(
        json.dumps(schema,ensure_ascii=False,separators=(",",":"))) <= 20000
    fields = schema["properties"]["business_logic"]["properties"]
    assert fields["summary_evidence_ids"]["maxItems"] == max(3,len(paths))
    for k in ("rules","processes","entities","relationships"):
        assert fields[k]["items"]["properties"]["evidence_ids"]["maxItems"] == max(3,len(paths))
    # A supported source word gives the actual lexical/numeric validator a
    # conservative claim for all participating excerpts. No model or gold.
    statement = "Create calls valid." if kind != "sql" else "Orders reference customers."
    data = {"summary":statement,"summary_evidence_ids":aliases,
            "rules":[{"statement":statement,"evidence_ids":aliases}],
            "processes":[],"entities":[],"relationships":[]}
    Draft202012Validator(schema).validate({"business_logic":data})
    subset = {**inventory,"evidence":[item for item in inventory["evidence"] if item["id"] in supplied]}
    accepted = _validated_project_business_logic(data,subset)
    assert accepted["rules"][0]["evidence_ids"] == [item["id"] for item in group]
    partial = {**data,"summary_evidence_ids":aliases[:-1],
               "rules":[{"statement":statement,"evidence_ids":aliases[:-1]}]}
    assert _validated_project_business_logic(partial,subset)["rules"] == []


def test_only_supplied_complete_group_controls_dynamic_schema_cap():
    # The group exceeds the existing 40,000 character JSON prompt cap; the
    # smaller ordinary evidence still fits. Do not inflate its citation cap.
    huge = [{"id":f"link-{i}","source_relation_id":"large","source":{"quote":"long " * 3000}}
            for i in range(4)]
    ordinary = _ordinary(4)
    inventory = {"coverage":{},"evidence":huge+ordinary}
    fitted = _fit(inventory)
    assert fitted is not None
    _,ids,schema = fitted
    assert ids == {item["id"] for item in ordinary}
    assert schema["properties"]["business_logic"]["properties"]["summary_evidence_ids"]["maxItems"] == 3


def test_oversized_indivisible_group_omitted_from_prompt_not_source_inventory():
    huge = [{"id":f"link-{i}","source_relation_id":"large","source":{"quote":"valid"}}
            for i in range(13)]
    inventory = {"coverage":{"complete":False},"evidence":huge+_ordinary(4)}
    before = json.dumps(inventory,sort_keys=True)
    prompt,ids = _project_generation_prompt({}, {}, [], inventory)
    payload = json.loads(prompt)
    assert ids == {f"ordinary-{i}" for i in range(4)}
    assert payload["business_logic_coverage"]["citation_group_limit_reached"] is True
    assert payload["business_logic_coverage"]["truncated"] is True
    assert json.dumps(inventory,sort_keys=True) == before
    fitted = _fit(inventory)
    assert fitted is not None and fitted[1] == ids
    assert fitted[2]["properties"]["business_logic"]["properties"]["summary_evidence_ids"]["maxItems"] == 3
    assert _fit({"coverage":{},"evidence":huge}) is None


def test_oversized_link_graph_reports_typed_limit_instead_of_impossible_prompt():
    graph = _graph({f"path-{i}":"valid create" for i in range(13)})
    inventory = _include_verified_source_links({"coverage":{},"evidence":_ordinary()},graph,64,kind="rust")
    assert inventory["coverage"]["citation_group_limit_reached"] is True
    assert len([item for item in inventory["evidence"] if item.get("source_relation_id")]) == 13
    _,ids = _project_generation_prompt({}, {}, [], inventory)
    assert ids == {f"ordinary-{i}" for i in range(4)}
    # Even when the existing inventory link budget cannot retain the group,
    # report why synthesis cannot represent it; do not broaden that budget.
    smaller = _include_verified_source_links({"coverage":{},"evidence":_ordinary()},graph,24,kind="rust")
    assert smaller["coverage"]["citation_group_limit_reached"] is True
    assert smaller["coverage"]["truncated"] is True
    assert len(smaller["evidence"]) == 4


def test_twelve_member_group_bound_and_invalid_group_size():
    evidence = [{"id":f"x-{i}","source_relation_id":"group","source":{"quote":"valid create"}}
                for i in range(12)]
    fitted = _fit({"coverage":{},"evidence":evidence})
    assert fitted is not None and len(fitted[1]) == 12
    fields = fitted[2]["properties"]["business_logic"]["properties"]
    assert fields["summary_evidence_ids"]["maxItems"] == 12
    for invalid in (0,13,True):
        with pytest.raises(ValueError,match="group size"):
            _project_business_generation_schema(PROJECT_SCHEMA,12,invalid)
    with pytest.raises(ValueError,match="group size"):
        _project_business_generation_schema(PROJECT_SCHEMA,2,3)
