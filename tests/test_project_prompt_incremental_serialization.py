"""Preserve exact existing project/page model input while avoiding intermediate JSON."""
import copy
import hashlib
import json
import random
from types import SimpleNamespace

import pytest

from local_ai_hub import preprocess_cards as cards
from local_ai_hub.preprocess import PROJECT_SCHEMA


def _reference(profile, repo_map, modules, inventory, limit=40000):
    """Previous source packer's whole-payload serialization oracle."""
    groups = list(cards._business_evidence_groups(inventory["evidence"]))
    coverage = dict(inventory["coverage"])
    if any(len(group) > cards._MAX_BUSINESS_CITATIONS for group in groups):
        coverage.update(citation_group_limit_reached=True, truncated=True)
    payload = {"profile": {}, "repo_map": {}, "modules": [],
               "business_logic_evidence": [], "business_logic_coverage": coverage}
    def fits():
        return len(json.dumps(payload,ensure_ascii=False,separators=(",",":"))) <= limit
    ids=set()
    for group in groups:
        if len(group)>cards._MAX_BUSINESS_CITATIONS:
            continue
        start=len(payload["business_logic_evidence"])
        for item in group:
            alias=f"E{len(payload['business_logic_evidence'])+1}"
            payload["business_logic_evidence"].append({**item,"id":alias})
        if not fits():
            del payload["business_logic_evidence"][start:]
            continue
        ids.update(item["id"] for item in group)
    for key,value in (("profile",profile),("repo_map",repo_map)):
        payload[key]=value
        if not fits():
            payload[key]={}
    for module in modules:
        payload["modules"].append(module)
        if not fits():
            payload["modules"].pop()
            break
    return json.dumps(payload,ensure_ascii=False,separators=(",",":")),ids


def _fixture(n, nav=True):
    evidence=[{"id":f"source-{i}","source":{"path":f"src/synthetic_{i}.py",
        "line_start":i+1,"quote":("if value is not None: cite čtyři 🚀 \\ \"\n" * 10)},
        "kind":"rule","statement":"synthetic observation"} for i in range(n)]
    for i in range(0,n,4):
        if i+1<n:
            evidence[i]["source_relation_id"]=f"g{i}"
            evidence[i+1]["source_relation_id"]=f"g{i}"
    inventory={"evidence":evidence,"coverage":{"total_count":n}}
    profile={"name":"Synthetic","description":"text"*100} if nav else {}
    repo_map={"symbols":["name"*10]*100} if nav else {}
    modules=[{"module":f"module{i}","actions":["test"*50]*4} for i in range(24)] if nav else []
    return profile,repo_map,modules,inventory


@pytest.mark.parametrize("count,nav",[(4,False),(8,False),(16,False),(16,True),(64,True)])
def test_actual_page_and_project_packer_exact_bytes_and_no_input_mutation(count,nav):
    args=_fixture(count,nav)
    original=copy.deepcopy(args)
    actual=cards._project_generation_prompt(*args)
    assert actual==_reference(*args)
    assert actual[0].encode("utf-8")==_reference(*args)[0].encode("utf-8")
    assert args==original
    payload=json.loads(actual[0])
    assert [item["id"] for item in payload["business_logic_evidence"]]==[
        f"E{i}" for i in range(1,len(payload["business_logic_evidence"])+1)]


def test_exact_character_boundaries_with_unicode_controls_groups_and_rejected_modules():
    evidence=[{"id":"giant-a","source_relation_id":"giant","source":{"quote":"x"*10000}},
              {"id":"a","source_relation_id":"link","source":{"quote":"čtyři 🚀\u2028\n\x00\t\\\""}},
              {"id":"giant-b","source_relation_id":"giant","source":{"quote":"x"*10000}},
              {"id":"ordinary","source":{"quote":"第二"}},
              {"id":"b","source_relation_id":"link","source":{"quote":"other"}}]
    args=({"p":"🚀"},{'r':['\x00','č']},[{"m":"x"*2000},{"m":"never admit after break"}],
          {"evidence":evidence,"coverage":{"source":"\n\r\""}})
    lengths={len(_reference(*args,limit=limit)[0]) for limit in
             (0,100,200,300,500,2000,2500,40000)}
    limits=sorted({max(0,n+delta) for n in lengths for delta in (-1,0,1)}|{500,1000,40000})
    for limit in limits:
        actual=cards._project_generation_prompt(*args,limit=limit)
        assert actual==_reference(*args,limit=limit)
        assert actual[0].encode("utf-8")==_reference(*args,limit=limit)[0].encode("utf-8")
    p,ids=cards._project_generation_prompt(*args,limit=1000)
    assert "giant-a" not in ids and "giant-b" not in ids
    assert {"a","b"} <= ids
    assert json.loads(p)["modules"]==[]


def test_indivisible_oversized_citation_group_flag_and_alias_contiguity():
    args=({}, {}, [], {"coverage":{"complete":False},"evidence":
        [{"id":f"oversized-{i}","source_relation_id":"group","quote":"text"} for i in range(13)] +
        [{"id":"small","source":{"quote":"natural"}}]})
    p,ids=cards._project_generation_prompt(*args)
    assert (p,ids)==_reference(*args)
    value=json.loads(p)
    assert ids=={"small"}
    assert value["business_logic_evidence"][0]["id"]=="E1"
    assert value["business_logic_coverage"]=={"complete":False,"citation_group_limit_reached":True,"truncated":True}


def test_seeded_randomized_nested_json_and_exact_char_limit_parity():
    rng=random.Random(3107)
    values=["",'"\\\r\n\x00',"čtyři 🚀", "中文", "\u2028\u2029", "a"*300]
    for case in range(150):
        n=rng.randrange(0,65)
        evidence=[]
        for i in range(n):
            item={"id":f"s{case}-{i}","source":{"path":f"synthetic-{i}","quote":rng.choice(values)*rng.randrange(1,8),
                "line_start":i+1,"nested":[True,None,{"n":i,"text":rng.choice(values)}]}}
            if rng.randrange(3)==0:
                item["source_relation_id"]=f"g{rng.randrange(6)}"
            evidence.append(item)
        args=({"p":rng.choice(values)}, {"r":[rng.choice(values),False,0]},
              [{"m":rng.choice(values)*rng.randrange(1,5)} for _ in range(rng.randrange(0,15))],
              {"evidence":evidence,"coverage":{"truncated":False,"note":rng.choice(values)}})
        unbounded,_=_reference(*args,limit=100000)
        for limit in (rng.randrange(0,40000),len(unbounded)-1,len(unbounded),len(unbounded)+1):
            actual=cards._project_generation_prompt(*args,limit=limit)
            expected=_reference(*args,limit=limit)
            assert actual==expected
            assert hashlib.sha256(actual[0].encode()).digest()==hashlib.sha256(expected[0].encode()).digest()


@pytest.mark.parametrize("budget",[1,180,600,2000,9000,64000])
def test_actual_adaptive_context_and_schema_fit_exact_parity(monkeypatch,budget):
    args=_fixture(16,True)
    schema_for_count=lambda n,group:cards._project_business_generation_schema(PROJECT_SCHEMA,n,group)
    policy=SimpleNamespace(profile=lambda *a,**kw:SimpleNamespace(prompt_budget_tokens=budget))
    actual=cards._fit_project_business_prompt(*args,schema_for_count,policy,"configured","system",1400)
    monkeypatch.setattr(cards,"_project_generation_prompt",_reference)
    assert actual==cards._fit_project_business_prompt(*args,schema_for_count,policy,"configured","system",1400)


@pytest.mark.parametrize("count,nav",[(16,False),(64,True)])
def test_actual_packer_serializes_only_new_member_sizes_and_final_payload(monkeypatch,count,nav):
    args=_fixture(count,nav)
    original=json.dumps
    sizes=[]
    def counted(*a,**kw):
        result=original(*a,**kw)
        sizes.append(len(result))
        return result
    monkeypatch.setattr(json,"dumps",counted)
    actual=cards._project_generation_prompt(*args)
    actual_chars=sum(sizes)
    sizes.clear()
    expected=_reference(*args)
    assert actual==expected
    reference_chars=sum(sizes)
    assert actual_chars<reference_chars/3
