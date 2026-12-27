import hashlib
import json

import pytest


def test_bare_return_and_explicit_none_are_equivalent_guards(tmp_path):
    source = tmp_path / "policy.py"
    source.write_text(
        "def validate(expected):\n"
        "    if expected is None:\n"
        "        return\n"
        "    if not valid(expected):\n"
        "        return None\n",
        encoding="utf-8",
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rules = python_guard_evidence(source, digest)
    assert len(rules) == 2
    assert all("returns None" in rule["value"] for rule in rules)
    assert [rule["line_start"] for rule in rules] == [2, 4]


def test_python_match_keeps_enclosing_conditions_and_omits_unrepresented_graphs(tmp_path):
    from local_ai_hub.source_business_guards import python_match_decision_evidence, source_state_transition_processes

    source = tmp_path / "policy.py"
    source.write_text(
        "def decide(enabled, status):\n"
        "    if enabled:\n"
        "        match status:\n"
        "            case 'paid': return True\n"
        "            case _: return False\n"
        "    else:\n"
        "        match status:\n"
        "            case 'paid': return False\n"
        "            case _: return None\n"
        "\n"
        "def repeated(items):\n"
        "    for status in items:\n"
        "        match status:\n"
        "            case 'paid': return True\n"
        "            case _: return False\n", encoding="utf-8",
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    rules = python_match_decision_evidence(source, digest)
    assert len(rules) == 4
    assert all("under enabled" in item["value"] for item in rules[:2])
    assert all("under not (enabled)" in item["value"] for item in rules[2:])
    assert all(item["quote"] in source.read_bytes().decode("utf-8") for item in rules)
    assert not source_state_transition_processes(source, digest)

from local_ai_hub.source_business_guards import python_guard_evidence, source_guard_evidence


def test_assert_preconditions_are_source_bound_and_optimization_qualified(tmp_path):
    source = tmp_path / "rules.py"
    content = b'def transfer(amount):\n    """Transfer funds."""\n    assert amount > 0\n    if amount > 100:\n        raise ValueError("limit")\n    return amount\n'
    source.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    evidence = python_guard_evidence(source, digest)
    assert len(evidence) == 2
    assert evidence[0]["quote"] == "assert amount > 0"
    assert "when assertions are enabled" in evidence[0]["value"]
    assert "raises ValueError" in evidence[1]["value"]
    source.write_bytes(content.replace(b"> 0", b"> 1"))
    assert python_guard_evidence(source, digest) == []


def test_python_lookup_table_unpack_marks_only_unpacked_table_unsafe(tmp_path):
    from local_ai_hub.source_business_guards import python_lookup_table_evidence

    source = tmp_path / "tables.py"
    base = (
        "DICT = {'a': 1}\n"
        "OTHER = {'b': 2}\n"
        "def direct(key):\n"
        "    return DICT[key]\n"
        "def unrelated(key):\n"
        "    return OTHER[key]\n"
    )
    source.write_text(base, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert {item["line_start"] for item in python_lookup_table_evidence(source, digest)} == {1, 2}

    source.write_text(base.replace("def direct", "copy = {**DICT}\ndef direct"), encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    evidence = python_lookup_table_evidence(source, digest)

    assert {item["line_start"] for item in evidence} == {2}


def test_python_lookup_table_local_rebind_does_not_mask_global_evidence(tmp_path):
    from local_ai_hub.source_business_guards import python_lookup_table_evidence

    source = tmp_path / "tables.py"
    content = (
        "LOOKUP = {'global': 1}\n"
        "def local_rebind():\n"
        "    LOOKUP = {'local': 2}\n"
        "    return LOOKUP['local']\n"
        "def price(key):\n"
        "    return LOOKUP[key]\n"
    )
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert {item["line_start"] for item in python_lookup_table_evidence(source, digest)} == {1, 3}

    source.write_text(content + "def global_rebind():\n    global LOOKUP\n    LOOKUP = {'changed': 3}\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert {item["line_start"] for item in python_lookup_table_evidence(source, digest)} == {3}


def test_python_lookup_table_local_mutations_do_not_mask_global_evidence(tmp_path):
    from local_ai_hub.source_business_guards import python_lookup_table_evidence

    source = tmp_path / "tables.py"
    content = (
        "LOOKUP = {'global': 1}\n"
        "def local_assignment():\n"
        "    LOOKUP = {'local': 2}\n"
        "    LOOKUP.update({'changed': 3})\n"
        "    LOOKUP['added'] = 4\n"
        "    return LOOKUP['local']\n"
        "def local_parameter(LOOKUP):\n"
        "    LOOKUP.clear()\n"
        "    return LOOKUP.get('local')\n"
        "def local_pattern(candidate):\n"
        "    match candidate:\n"
        "        case {'local': LOOKUP}:\n"
        "            LOOKUP.update({'pattern': 4})\n"
        "def price(key):\n"
        "    return LOOKUP[key]\n"
    )
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    evidence = python_lookup_table_evidence(source, digest)

    assert any(item["line_start"] == 1 and "In price" in item["value"] for item in evidence)

    content += "def global_mutation():\n    global LOOKUP\n    LOOKUP.update({'changed': 5})\n"
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    assert not any(item["line_start"] == 1 for item in python_lookup_table_evidence(source, digest))


@pytest.mark.parametrize("suffix", [".js", ".ts", ".tsx"])
def test_script_entry_guards_are_source_bound(tmp_path, suffix):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    language = {".js": "javascript", ".ts": "typescript", ".tsx": "tsx"}[suffix]
    if not is_treesitter_available(language):
        pytest.skip("optional tree-sitter grammar unavailable")
    source = tmp_path / ("rules" + suffix)
    content = b"function transfer(amount) { if (amount < 0) { throw new Error('limit'); } if (!amount) return false; return true; }"
    source.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    evidence = source_guard_evidence(source, digest)
    assert len(evidence) == 2
    assert evidence[0]["quote"] == "if (amount < 0) { throw new Error('limit'); }"
    assert "throws" in evidence[0]["value"]
    assert "return false" in evidence[1]["value"]
    source.write_bytes(content + b" ")
    assert source_guard_evidence(source, digest) == []


@pytest.mark.parametrize(("suffix", "language", "content"), [
    (".cs", "csharp", b"class Rules { bool Check(int n) { if (n < 0) { throw new Exception(); } return true; } }"),
    (".java", "java", b"class Rules { boolean check(int n) { if (n < 0) { throw new IllegalArgumentException(); } return true; } }"),
])
def test_managed_language_entry_guards(tmp_path, suffix, language, content):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available(language):
        pytest.skip("optional tree-sitter grammar unavailable")
    source = tmp_path / ("Rules" + suffix)
    source.write_bytes(content)
    evidence = source_guard_evidence(source, hashlib.sha256(content).hexdigest())
    assert len(evidence) == 1
    assert "throws" in evidence[0]["value"]
    assert evidence[0]["quote"].startswith("if (n < 0)")


@pytest.mark.parametrize("exit_statement", ["return false;", "throw new Exception('invalid');"])
def test_php_failure_guard_is_source_bound(tmp_path, exit_statement):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("php"):
        pytest.skip("optional tree-sitter grammar unavailable")
    source = tmp_path / "Rules.php"
    content = ("<?php function check($n) { if ($n < 0) { " + exit_statement + " } return true; }").encode()
    source.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    evidence = source_guard_evidence(source, digest)
    assert len(evidence) == 1
    assert exit_statement.rstrip(";") in evidence[0]["value"]
    source.write_bytes(content + b" ")
    assert source_guard_evidence(source, digest) == []


def test_php_interpolated_state_is_not_a_literal_transition(tmp_path):
    from local_ai_hub.source_business_guards import source_state_transition_process
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("php"):
        pytest.skip("optional tree-sitter grammar unavailable")
    source = tmp_path / "Orders.php"
    content = b'<?php function pay($order, $next) { if ($order->status == "pending") { $order->status = "$next"; } }'
    source.write_bytes(content)
    assert source_state_transition_process(source, hashlib.sha256(content).hexdigest()) is None


def test_php_match_returns_are_source_bound(tmp_path):
    from local_ai_hub.source_business_guards import source_business_rule_evidence
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("php"):
        pytest.skip("optional PHP grammar unavailable")
    source = tmp_path / "Fees.php"
    content = b'<?php function fee($status) { return match ($status) { "paid" => 0, "pending" => 10, default => 20 }; }'
    source.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    evidence = source_business_rule_evidence(source, digest)
    assert [item["quote"] for item in evidence] == ['"paid" => 0', '"pending" => 10', 'default => 20']
    assert all(item["source_kind"] == "parsed_match_decision" for item in evidence)
    source.write_bytes(content + b" ")
    assert source_business_rule_evidence(source, digest) == []


def test_php_switch_returns_do_not_infer_fallthrough(tmp_path):
    from local_ai_hub.source_business_guards import source_business_rule_evidence
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("php"):
        pytest.skip("optional PHP grammar unavailable")
    source = tmp_path / "Fees.php"
    content = b'<?php function fee($status) { switch ($status) { case "paid": return 0; case "pending": case "late": return 10; default: return 20; } }'
    source.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    evidence = source_business_rule_evidence(source, digest)
    assert [item["quote"] for item in evidence] == [
        'case "paid": return 0;', 'case "late": return 10;', 'default: return 20;',
    ]
    assert all(item["source_kind"] == "parsed_switch_decision" for item in evidence)


@pytest.mark.parametrize(("suffix", "language", "content"), [
    (".js", "javascript", 'function pay(order) { if (order.status === "pending") { order.status = "paid"; } }'),
    (".ts", "typescript", 'function pay(order: Order) { if (order.status === "pending") { order.status = "paid"; } }'),
    (".tsx", "tsx", 'function pay(order: Order) { if (order.status === "pending") { order.status = "paid"; } }'),
    (".cs", "csharp", 'class Orders { void Pay(Order order) { if (order.Status == "pending") { order.Status = "paid"; } } }'),
    (".java", "java", 'class Orders { void pay(Order order) { if (order.status == "pending") { order.status = "paid"; } } }'),
    (".go", "go", 'package orders\nfunc pay(order *Order) { if order.status == "pending" { order.status = "paid" } }'),
    (".rs", "rust", 'fn pay(order: &mut Order) { if order.status == "pending" { order.status = "paid"; } }'),
    (".cpp", "cpp", 'void pay(Order& order) { if (order.status == "pending") { order.status = "paid"; } }'),
    (".php", "php", '<?php function pay($order) { if ($order->status == "pending") { $order->status = "paid"; } }'),
])
def test_source_transition_process_is_bound_to_supported_language(tmp_path, suffix, language, content):
    from local_ai_hub.source_business_guards import source_business_rule_evidence, source_state_transition_process
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available(language):
        pytest.skip("optional tree-sitter grammar unavailable")
    source = tmp_path / ("Orders" + suffix)
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    card = source_state_transition_process(source, digest)
    assert card is not None
    assert "pending" in card["process_flow"]["transitions"][0]["condition"]
    assert "paid" in card["process_flow"]["steps"][1]["title"]
    assert any("paid" in item["value"] for item in source_business_rule_evidence(source, digest))
    assert source_state_transition_process(source, "0" * 64) is None


@pytest.mark.parametrize(("suffix", "language", "content"), [
    (".js", "javascript", 'function pay(order) { if (order.status === "pending") { order.status = "paid"; } else { order.status = "cancelled"; } }'),
    (".ts", "typescript", 'function pay(order: Order) { if (order.status === "pending") { order.status = "paid"; } else { order.status = "cancelled"; } }'),
    (".tsx", "tsx", 'function pay(order: Order) { if (order.status === "pending") { order.status = "paid"; } else { order.status = "cancelled"; } }'),
    (".cs", "csharp", 'class Orders { void Pay(Order order) { if (order.Status == "pending") { order.Status = "paid"; } else { order.Status = "cancelled"; } } }'),
    (".java", "java", 'class Orders { void pay(Order order) { if (order.status == "pending") { order.status = "paid"; } else { order.status = "cancelled"; } } }'),
    (".go", "go", 'package orders\nfunc pay(order *Order) { if order.status == "pending" { order.status = "paid" } else { order.status = "cancelled" } }'),
    (".rs", "rust", 'fn pay(order: &mut Order) { if order.status == "pending" { order.status = "paid"; } else { order.status = "cancelled"; } }'),
    (".cpp", "cpp", 'void pay(Order& order) { if (order.status == "pending") { order.status = "paid"; } else { order.status = "cancelled"; } }'),
    (".php", "php", '<?php function pay($order) { if ($order->status == "pending") { $order->status = "paid"; } else { $order->status = "cancelled"; } }'),
])
def test_source_transition_process_preserves_both_if_else_assignments(tmp_path, suffix, language, content):
    from local_ai_hub.source_business_guards import source_business_rule_evidence, source_state_transition_processes
    from local_ai_hub.treesitter_parser import is_treesitter_available
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
    from local_ai_hub.repo_knowledge_graph import process_flow_findings

    if not is_treesitter_available(language):
        pytest.skip("optional tree-sitter grammar unavailable")
    root = tmp_path / "project"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    source = root / ("Orders" + suffix)
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    processes = source_state_transition_processes(source, digest)

    assert len(processes) == 2
    flows = [item["process_flow"] for item in processes]
    conditions = {flow["transitions"][0]["condition"] for flow in flows}
    assert any("pending" in condition and not condition.startswith("not ") for condition in conditions)
    assert any("pending" in condition and condition.startswith("not ") for condition in conditions)
    assignments = {flow["steps"][1]["title"] for flow in flows}
    assert len(assignments) == 2
    assert any("paid" in assignment for assignment in assignments)
    assert any("cancelled" in assignment for assignment in assignments)
    assert all(item["evidence"][0]["quote"] in content for item in processes)
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), source.name, digest) == "published"
    store = RepoKnowledgeStore(root)
    records = [item["record"] for item in store.catalog()["records"]
               if item["record"]["kind"] == "process"]
    assert len(records) == 2
    assert all(record["provenance"]["origin_kind"] == "deterministic" for record in records)
    assert process_flow_findings(store.catalog()) == []


@pytest.mark.parametrize(("suffix", "language", "content"), [
    (".js", "javascript", 'function pay(order) { if (order.status === "created") { order.status = "paid"; } else if (order.status === "paid") { order.status = "shipped"; } else { order.status = "cancelled"; } }'),
    (".ts", "typescript", 'function pay(order: Order) { if (order.status === "created") { order.status = "paid"; } else if (order.status === "paid") { order.status = "shipped"; } else { order.status = "cancelled"; } }'),
    (".tsx", "tsx", 'function pay(order: Order) { if (order.status === "created") { order.status = "paid"; } else if (order.status === "paid") { order.status = "shipped"; } else { order.status = "cancelled"; } }'),
    (".cs", "csharp", 'class Orders { void Pay(Order order) { if (order.Status == "created") { order.Status = "paid"; } else if (order.Status == "paid") { order.Status = "shipped"; } else { order.Status = "cancelled"; } } }'),
    (".java", "java", 'class Orders { void pay(Order order) { if (order.status == "created") { order.status = "paid"; } else if (order.status == "paid") { order.status = "shipped"; } else { order.status = "cancelled"; } } }'),
    (".go", "go", 'package orders\nfunc pay(order *Order) { if order.status == "created" { order.status = "paid" } else if order.status == "paid" { order.status = "shipped" } else { order.status = "cancelled" } }'),
    (".rs", "rust", 'fn pay(order: &mut Order) { if order.status == "created" { order.status = "paid"; } else if order.status == "paid" { order.status = "shipped"; } else { order.status = "cancelled"; } }'),
    (".cpp", "cpp", 'void pay(Order& order) { if (order.status == "created") { order.status = "paid"; } else if (order.status == "paid") { order.status = "shipped"; } else { order.status = "cancelled"; } }'),
    (".php", "php", '<?php function pay($order) { if ($order->status == "created") { $order->status = "paid"; } elseif ($order->status == "paid") { $order->status = "shipped"; } else { $order->status = "cancelled"; } }'),
])
def test_source_transition_process_preserves_else_if_chain(tmp_path, suffix, language, content):
    from local_ai_hub.source_business_guards import source_state_transition_processes
    from local_ai_hub.treesitter_parser import is_treesitter_available
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
    from local_ai_hub.repo_knowledge_graph import process_flow_findings

    if not is_treesitter_available(language):
        pytest.skip("optional tree-sitter grammar unavailable")
    root = tmp_path / "project"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    source = root / ("Orders" + suffix)
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    processes = source_state_transition_processes(source, digest)

    assert len(processes) == 3
    flows = [item["process_flow"] for item in processes]
    conditions = [flow["transitions"][0]["condition"] for flow in flows]
    assert any("created" in condition and not condition.startswith("not ") for condition in conditions)
    assert any("created" in condition and "paid" in condition and "not (" in condition for condition in conditions)
    assert any("not (" in condition and "created" in condition for condition in conditions)
    assignments = {flow["steps"][1]["title"] for flow in flows}
    assert any("paid" in assignment for assignment in assignments)
    assert any("shipped" in assignment for assignment in assignments)
    assert any("cancelled" in assignment for assignment in assignments)
    assert all(item["evidence"][0]["quote"] in content for item in processes)
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), source.name, digest) == "published"
    store = RepoKnowledgeStore(root)
    records = [item["record"] for item in store.catalog()["records"]
               if item["record"]["kind"] == "process"]
    assert len(records) == 3
    assert process_flow_findings(store.catalog()) == []


def test_php_multiple_elseif_siblings_preserve_all_transitions(tmp_path):
    from local_ai_hub.source_business_guards import source_state_transition_processes
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("php"):
        pytest.skip("optional PHP grammar unavailable")
    content = '<?php function pay($order) { if ($order->status == "created") { $order->status = "paid"; } elseif ($order->status == "paid") { $order->status = "shipped"; } elseif ($order->status == "shipped") { $order->status = "complete"; } else { $order->status = "cancelled"; } }'
    source = tmp_path / "Orders.php"
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    processes = source_state_transition_processes(source, digest)

    assert len(processes) == 4
    assignments = {item["process_flow"]["steps"][1]["title"] for item in processes}
    assert {"$order->status = \"paid\"", "$order->status = \"shipped\"",
            "$order->status = \"complete\"", "$order->status = \"cancelled\""} == assignments
    assert all(item["evidence"][0]["quote"] in content for item in processes)


def test_python_elif_state_transitions_publish_with_source_provenance(tmp_path):
    from local_ai_hub.source_business_guards import source_state_transition_processes
    from local_ai_hub.treesitter_parser import is_treesitter_available
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
    from local_ai_hub.repo_knowledge_graph import process_flow_findings

    if not is_treesitter_available("python"):
        pytest.skip("optional tree-sitter Python grammar unavailable")
    root = tmp_path / "project"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    content = (
        'def pay(order):\n'
        '    if order.status == "created":\n'
        '        order.status = "paid"\n'
        '    elif order.status == "paid":\n'
        '        order.status = "shipped"\n'
        '    else:\n'
        '        order.status = "cancelled"\n'
    )
    source = root / "orders.py"
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    processes = source_state_transition_processes(source, digest)

    assert len(processes) == 3
    flows = [item["process_flow"] for item in processes]
    conditions = [flow["transitions"][0]["condition"] for flow in flows]
    assert any("created" in condition and not condition.startswith("not ") for condition in conditions)
    assert any("created" in condition and "paid" in condition and "not (" in condition for condition in conditions)
    assert any("not (" in condition and "created" in condition and "paid" in condition for condition in conditions)
    assignments = {flow["steps"][1]["title"] for flow in flows}
    assert assignments == {
        "order.status = 'paid'", "order.status = 'shipped'", "order.status = 'cancelled'",
    }
    raw_source = source.read_bytes().decode("utf-8")
    assert all(item["evidence"][0]["quote"] in raw_source for item in processes)
    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), source.name, digest) == "published"
    store = RepoKnowledgeStore(root)
    records = [item["record"] for item in store.catalog()["records"]
               if item["record"]["kind"] == "process"]
    assert len(records) == 3
    assert all(record["provenance"]["origin_kind"] == "deterministic" for record in records)
    assert process_flow_findings(store.catalog()) == []


def test_python_state_transition_fails_closed_for_unmodeled_else(tmp_path):
    from local_ai_hub.source_business_guards import source_state_transition_processes

    source = tmp_path / "orders.py"
    source.write_text(
        'def pay(order):\n'
        '    if order.status == "created":\n'
        '        order.status = "paid"\n'
        '    else:\n'
        '        order.status = next_status\n',
        encoding="utf-8",
    )
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    assert source_state_transition_processes(source, digest) == []


@pytest.mark.parametrize("else_statement", [
    'order.status = nextStatus;',
    'if (order.cancelled) { order.status = "cancelled"; }',
])
def test_source_transition_if_else_fails_closed_for_unmodeled_else(tmp_path, else_statement):
    from local_ai_hub.source_business_guards import source_state_transition_processes

    content = (
        'function pay(order) { if (order.status === "pending") { order.status = "paid"; } '
        f"else {{ {else_statement} }} }}"
    )
    source = tmp_path / "Orders.ts"
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    assert source_state_transition_processes(source, digest) == []


def test_parsed_observations_reuse_only_success_for_matching_source(tmp_path, monkeypatch):
    from local_ai_hub import source_business_guards as observations, treesitter_parser

    source = tmp_path / "rules.ts"
    source.write_text("function test() {}", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    calls = []
    def parse(text, language, **kwargs):
        calls.append((text, language))
        if len(calls) == 1:
            return {"status": "ok", "business_status": "failed"}
        return {"status": "ok", "business_status": "ok",
                "business_guards": [{"value": "observed", "quote": "source"}]}

    observations._cached_parsed_business_observations.cache_clear()
    monkeypatch.setattr(treesitter_parser, "parse_treesitter_with_status", parse)
    try:
        assert observations.source_business_rule_evidence(source, digest) == []
        assert observations.source_business_rule_evidence(source, digest) == [{"value": "observed", "quote": "source"}]
        assert observations.source_business_rule_evidence(source, digest) == [{"value": "observed", "quote": "source"}]
        assert len(calls) == 2
        source.write_text("function changed() {}", encoding="utf-8")
        assert observations.source_business_rule_evidence(source, digest) == []
        assert len(calls) == 2
    finally:
        observations._cached_parsed_business_observations.cache_clear()


def test_python_return_decisions_are_source_bound(tmp_path):
    from local_ai_hub.source_business_guards import source_business_rule_evidence

    source = tmp_path / "eligibility.py"
    source.write_text("def can_refund(total, days):\n    return total > 0 and days <= 30\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    decisions = [item for item in source_business_rule_evidence(source, digest)
                 if item.get("source_kind") == "python_return_decision"]
    assert len(decisions) == 1
    assert decisions[0]["quote"] == "return total > 0 and days <= 30"
    assert "can_refund" in decisions[0]["value"]
    source.write_text("def can_refund(total, days):\n    return True\n", encoding="utf-8")
    assert source_business_rule_evidence(source, digest) == []


def test_python_inline_test_functions_and_classes_are_excluded_from_business_rules(tmp_path):
    from local_ai_hub.source_business_guards import source_business_rule_evidence

    content = '''\
def refund_allowed(amount):
    if amount <= 0:
        raise ValueError("positive amount required")
    return amount < 100

def advance_status(order):
    if order.status == "new":
        order.status = "ready"

def test_inline_refund_fixture(amount):
    if amount <= 0:
        raise ValueError("test fixture")
    return amount < 100

def test_inline_transition(order):
    if order.status == "new":
        order.status = "fixture"

class TestRefundRules:
    def eligible(self, amount):
        if amount <= 0:
            raise ValueError("test class")
        return amount < 100

    def transition(self, order):
        if order.status == "new":
            order.status = "fixture-class"

class RefundTests:
    def eligibility_fixture(self, amount):
        if amount <= 0:
            raise ValueError("fixture-suffix")

class LegacyCase(unittest.TestCase):
    def status_fixture(self, order):
        if order.status == "new":
            order.status = "fixture-base"
'''
    source = tmp_path / "refunds.py"
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    evidence = source_business_rule_evidence(source, digest)

    assert evidence
    assert any("refund_allowed" in item["value"] for item in evidence)
    assert any("advance_status" in item["value"] for item in evidence)
    assert all("test_inline_refund_fixture" not in item["value"] for item in evidence)
    assert all('"test fixture"' not in item["quote"] for item in evidence)
    assert all('"test class"' not in item["quote"] for item in evidence)
    assert all("fixture-class" not in item["quote"] for item in evidence)
    assert all("fixture-suffix" not in item["quote"] for item in evidence)
    assert all("fixture-base" not in item["quote"] for item in evidence)


@pytest.mark.parametrize(("suffix", "language", "content"), [
    (".js", "javascript", 'function eligible(n) { return n >= 18; }'),
    (".ts", "typescript", 'function eligible(n: number) { return n >= 18; }'),
    (".tsx", "tsx", 'const eligible = (n: number) => n >= 18;'),
    (".cs", "csharp", 'class Rules { bool Eligible(int n) { return n >= 18; } }'),
    (".java", "java", 'class Rules { boolean eligible(int n) { return n >= 18; } }'),
    (".go", "go", 'package rules\nfunc eligible(n int) bool { return n >= 18 }'),
    (".rs", "rust", 'fn eligible(n: i32) -> bool { n >= 18 }'),
    (".cpp", "cpp", 'bool eligible(int n) { return n >= 18; }'),
    (".php", "php", '<?php function eligible($n) { return $n >= 18; }'),
])
def test_return_decisions_are_source_bound_in_supported_languages(tmp_path, suffix, language, content):
    from local_ai_hub.source_business_guards import source_business_rule_evidence
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available(language):
        pytest.skip("optional tree-sitter grammar unavailable")
    source = tmp_path / ("rules" + suffix)
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    decisions = [item for item in source_business_rule_evidence(source, digest)
                 if item.get("source_kind") == "parsed_return_decision"]
    assert len(decisions) == 1
    assert "n >= 18" in decisions[0]["quote"]
    source.write_text(content.replace("18", "21"), encoding="utf-8")
    assert source_business_rule_evidence(source, digest) == []


@pytest.mark.parametrize(("suffix", "language", "content"), [
    (".py", None, 'def eligible(n):\n    if n >= 18:\n        return True\n    return False\n'),
    (".js", "javascript", 'function eligible(n) { if (n >= 18) { return true; } return false; }'),
    (".ts", "typescript", 'function eligible(n: number) { if (n >= 18) return true; return false; }'),
    (".cs", "csharp", 'class Rules { bool Eligible(int n) { if (n >= 18) return true; return false; } }'),
    (".java", "java", 'class Rules { boolean eligible(int n) { if (n >= 18) return true; return false; } }'),
    (".go", "go", 'package rules\nfunc eligible(n int) bool { if n >= 18 { return true }; return false }'),
    (".rs", "rust", 'fn eligible(n: i32) -> bool { if n >= 18 { return true; } false }'),
    (".cpp", "cpp", 'bool eligible(int n) { if (n >= 18) return true; return false; }'),
    (".c", "cpp", 'bool eligible(int n) { if (n >= 18) return true; return false; }'),
    (".php", "php", '<?php function eligible($n) { if ($n >= 18) return true; return false; }'),
])
def test_conditional_boolean_returns_are_reviewable(tmp_path, suffix, language, content):
    from local_ai_hub.source_business_guards import source_business_rule_evidence
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if language and not is_treesitter_available(language):
        pytest.skip("optional tree-sitter grammar unavailable")
    source = tmp_path / ("rules" + suffix)
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    evidence = source_business_rule_evidence(source, digest)
    assert any("18" in item["quote"] and "true" in item["quote"].lower() for item in evidence)
    source.write_text(content.replace("18", "21"), encoding="utf-8")
    assert source_business_rule_evidence(source, digest) == []


def test_python_match_return_branches_publish_source_bound_process(tmp_path):
    from local_ai_hub.repo_knowledge import RepoKnowledgeStore
    from local_ai_hub.repo_knowledge_discovery import publish_source_business_candidates
    from local_ai_hub.source_business_guards import source_business_rule_evidence, source_state_transition_processes

    root = tmp_path / "project"
    metadata = root / ".local-ai-hub"
    metadata.mkdir(parents=True)
    (metadata / "project.json").write_text(json.dumps({
        "schema_version": 1,
        "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb",
        "mode": "shared",
    }), encoding="utf-8")
    source = root / "orders.py"
    content = (
        "def next_status(status):\n"
        "    match status:\n"
        "        case 'created':\n"
        "            return 'paid'\n"
        "        case 'paid' if is_captured(status):\n"
        "            return 'shipped'\n"
        "        case _:\n"
        "            return 'rejected'\n"
    )
    source.write_text(content, encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()

    processes = source_state_transition_processes(source, digest)

    assert len(processes) == 1
    process = processes[0]
    flow = process["process_flow"]
    assert flow["steps"][0]["title"] == "Match status"
    assert [step["title"] for step in flow["steps"][1:]] == [
        "Return 'paid'", "Return 'shipped'", "Return 'rejected'",
    ]
    assert [transition["condition"] for transition in flow["transitions"]] == [
        "'created'", "'paid' when is_captured(status)", "_",
    ]
    assert process["evidence"][0]["quote"] in source.read_bytes().decode("utf-8")
    assert process["evidence"][0]["line_start"] == 2
    rule_evidence = source_business_rule_evidence(source, digest)
    assert not any(item.get("source_kind") == "python_state_transition" or "condition" in item
                   for item in rule_evidence)

    config = {"security": {"allowed_roots": [str(root)]}}
    assert publish_source_business_candidates(config, str(root), source.name, digest) == "published"
    records = [item["record"] for item in RepoKnowledgeStore(root).catalog()["records"]
               if item["record"]["kind"] == "process"]
    assert len(records) == 1
    assert records[0]["provenance"]["origin_kind"] == "deterministic"
    assert records[0]["payload"]["flow"] == flow
    assert records[0]["evidence"][0]["path"] == source.name
    assert records[0]["evidence"][0]["content_digest"] == digest
    assert records[0]["evidence"][0]["start_line"] == process["evidence"][0]["line_start"]
