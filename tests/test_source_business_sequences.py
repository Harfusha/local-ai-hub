import hashlib
import json

import pytest

from local_ai_hub.repo_knowledge import RepoKnowledgeStore
from local_ai_hub.repo_knowledge_discovery import (
    process_candidate_from_file_card,
    publish_source_business_candidates,
)
from local_ai_hub.repo_knowledge_graph import process_flow_findings, validate_process_flow
from local_ai_hub.source_business_sequences import source_call_sequence_processes


@pytest.mark.parametrize(("suffix", "language", "text"), [
    (".js", "javascript", "function f(o,p) { o.validate(); p.capture(); return o.ship(); }"),
    (".ts", "typescript", "function f(o: O,p: P) { o.validate(); p.capture(); return o.ship(); }"),
    (".java", "java", "class C { void f(O o, P p) { o.validate(); p.capture(); } }"),
    (".cs", "csharp", "class C { void F(O o, P p) { o.Validate(); p.Capture(); } }"),
    (".go", "go", "package p\nfunc f(o O, p P) { o.Validate(); p.Capture() }"),
    (".rs", "rust", "fn f(o: O, p: P) { o.validate(); p.capture(); }"),
    (".cpp", "cpp", "void f(O o, P p) { o.validate(); p.capture(); }"),
    (".php", "php", "<?php function f($o,$p) { $o->validate(); $p->capture(); }"),
])
def test_parsed_member_call_sequences_are_cited(tmp_path, suffix, language, text):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available(language):
        pytest.skip("optional parser unavailable")
    path = tmp_path / ("flow" + suffix)
    data = text.encode()
    path.write_bytes(data)
    cards = source_call_sequence_processes(path, hashlib.sha256(data).hexdigest())
    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    assert len(flow["steps"]) >= 3
    assert cards[0]["evidence"][0]["quote"] in text


@pytest.mark.parametrize(("suffix", "language", "text", "calls"), [
    (".js", "javascript", "function f(o,p) { validateOrder(o); capturePayment(p); }",
     ("validateOrder(o)", "capturePayment(p)")),
    (".ts", "typescript", "function f(o: O,p: P) { validateOrder(o); capturePayment(p); }",
     ("validateOrder(o)", "capturePayment(p)")),
    (".java", "java", "class C { void f(O o, P p) { validateOrder(o); capturePayment(p); } }",
     ("validateOrder(o)", "capturePayment(p)")),
    (".cs", "csharp", "class C { void F(O o, P p) { ValidateOrder(o); CapturePayment(p); } }",
     ("ValidateOrder(o)", "CapturePayment(p)")),
    (".go", "go", "package p\nfunc f(o O, p P) { validateOrder(o); capturePayment(p) }",
     ("validateOrder(o)", "capturePayment(p)")),
    (".rs", "rust", "fn f(o: O, p: P) { validate_order(o); capture_payment(p); }",
     ("validate_order(o)", "capture_payment(p)")),
    (".cpp", "cpp", "void f(O o, P p) { validate_order(o); capture_payment(p); }",
     ("validate_order(o)", "capture_payment(p)")),
    (".c", "cpp", "void fulfill(int order, int payment) { validate_order(order); capture_payment(payment); }",
     ("validate_order(order)", "capture_payment(payment)")),
    (".h", "cpp", "inline void fulfill(int order, int payment) { validate_order(order); capture_payment(payment); }",
     ("validate_order(order)", "capture_payment(payment)")),
    (".php", "php", "<?php function f($o,$p) { validate_order($o); capture_payment($p); }",
     ("validate_order($o)", "capture_payment($p)")),
])
def test_parsed_named_call_sequences_are_cited(tmp_path, suffix, language, text, calls):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available(language):
        pytest.skip("optional parser unavailable")
    path = tmp_path / ("named_flow" + suffix)
    data = text.encode()
    path.write_bytes(data)

    cards = source_call_sequence_processes(path, hashlib.sha256(data).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    actions = [step["title"] for step in flow["steps"] if step["kind"] == "action"]
    positions = [next(index for index, title in enumerate(actions) if call in title) for call in calls]
    assert positions == sorted(positions)
    assert cards[0]["evidence"][0]["quote"] in text


@pytest.mark.parametrize(("suffix", "language", "text"), [
    (".js", "javascript", "function f(x) { parseInt(x); validateOrder(x); }"),
    (".go", "go", "package p\nfunc f(x []int) { len(x); validateOrder(x) }"),
    (".rs", "rust", "fn f(x: String) { drop(x); validate_order(1); }"),
    (".cpp", "cpp", "void f(char *x) { printf(\"%s\", x); validate_order(x); }"),
    (".php", "php", "<?php function f($x) { strlen($x); validate_order($x); }"),
])
def test_builtin_calls_do_not_create_named_process_candidates(tmp_path, suffix, language, text):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available(language):
        pytest.skip("optional parser unavailable")
    path = tmp_path / ("builtin_flow" + suffix)
    data = text.encode()
    path.write_bytes(data)

    assert source_call_sequence_processes(path, hashlib.sha256(data).hexdigest()) == []


def test_direct_sequences_preserve_order_source_and_boundaries(tmp_path):
    source = (
        "async def fulfill(order, payment):\n"
        "    order.validate()\n"
        "    await payment.capture()\n"
        "    return order.ship()\n"
        "\n"
        "def conditional(order):\n"
        "    order.validate()\n"
        "    if order.ready:\n"
        "        order.ship()\n"
        "\n"
        "def repeated(queue):\n"
        "    queue.pop()\n"
        "    queue.pop()\n"
    ).encode()
    path = tmp_path / "flow.py"
    path.write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    cards = source_call_sequence_processes(path, digest)
    assert len(cards) == 2
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    assert [step["title"] for step in flow["steps"][:-1]] == [
        "order.validate()", "await payment.capture()", "return order.ship()",
    ]
    assert cards[0]["evidence"][0]["quote"] in source.decode()

    conditional_flow = cards[1]["process_flow"]
    validate_process_flow(conditional_flow)
    assert conditional_flow["entry"] == "prefix0"
    assert any(
        step["kind"] == "decision" and step["title"] == "order.ready"
        for step in conditional_flow["steps"]
    )
    assert {transition["condition"] for transition in conditional_flow["transitions"] if transition["from"] == "decision0"} == {
        "order.ready", "not (order.ready)",
    }
    assert "if order.ready:" in cards[1]["evidence"][0]["quote"]
    path.write_bytes(source + b"\n")
    assert source_call_sequence_processes(path, digest) == []


def test_named_function_sequences_are_cited_and_builtin_calls_are_ignored(tmp_path):
    source = (
        "def fulfill(order, payment):\n"
        "    validate_order(order)\n"
        "    capture_payment(payment)\n"
        "    ship_order(order)\n"
        "\n"
        "def utility(order):\n"
        "    len(order)\n"
        "    serialize_order(order)\n"
    ).encode()
    path = tmp_path / "named_calls.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    assert [step["title"] for step in flow["steps"] if step["kind"] == "action"] == [
        "validate_order(order)", "capture_payment(payment)", "ship_order(order)",
    ]
    assert cards[0]["evidence"][0]["quote"] == (
        "validate_order(order)\n"
        "    capture_payment(payment)\n"
        "    ship_order(order)"
    )


def test_simple_python_if_else_preserves_guarded_branches(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    if order.ready:\n"
        "        order.ship()\n"
        "    else:\n"
        "        order.reject()\n"
    ).encode()
    path = tmp_path / "conditional.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    assert [step["title"] for step in flow["steps"] if step["kind"] == "action"] == [
        "order.ship()", "order.reject()",
    ]
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == "decision0"} == {
        "order.ready", "not (order.ready)",
    }
    assert cards[0]["evidence"][0]["quote"] == (
        "if order.ready:\n"
        "        order.ship()\n"
        "    else:\n"
        "        order.reject()"
    )


def test_nested_python_if_flow_preserves_outer_and_inner_guards(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    if order.ready:\n"
        "        if order.stock:\n"
        "            order.ship()\n"
        "        else:\n"
        "            order.backorder()\n"
        "    else:\n"
        "        order.reject()\n"
    ).encode()
    path = tmp_path / "nested_conditional.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    assert flow["entry"] == "decision0"
    assert [step["title"] for step in flow["steps"] if step["kind"] == "decision"] == [
        "order.ready", "order.stock",
    ]
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == "decision0"} == {
        "order.ready", "not (order.ready)",
    }
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == "decision1"} == {
        "order.stock", "not (order.stock)",
    }
    assert [step["title"] for step in flow["steps"] if step["kind"] == "action"] == [
        "order.ship()", "order.backorder()", "order.reject()",
    ]
    assert cards[0]["evidence"][0]["quote"] in source.decode()


def test_nested_python_if_without_else_preserves_false_paths(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    if order.ready:\n"
        "        if order.stock:\n"
        "            order.ship()\n"
    ).encode()
    path = tmp_path / "nested_without_else.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    end = next(step["id"] for step in flow["steps"] if step["kind"] == "terminal")
    assert {transition["condition"] for transition in flow["transitions"]
            if transition["from"] == "decision0" and transition["to"] == end} == {"not (order.ready)"}
    assert {transition["condition"] for transition in flow["transitions"]
            if transition["from"] == "decision1" and transition["to"] == end} == {"not (order.stock)"}


def test_nested_python_if_followed_by_statement_fails_closed(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    if order.ready:\n"
        "        if order.stock:\n"
        "            order.ship()\n"
        "        order.record_check()\n"
    ).encode()
    path = tmp_path / "nested_with_suffix.py"
    path.write_bytes(source)

    assert source_call_sequence_processes(path, hashlib.sha256(source).hexdigest()) == []


def test_python_nested_decision_bound_fails_closed(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    if order.one:\n"
        "        if order.two:\n"
        "            if order.three:\n"
        "                if order.four:\n"
        "                    if order.five:\n"
        "                        order.ship()\n"
    ).encode()
    path = tmp_path / "too_many_decisions.py"
    path.write_bytes(source)

    assert source_call_sequence_processes(path, hashlib.sha256(source).hexdigest()) == []


def test_python_if_after_return_is_not_published_as_reachable_flow(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    return order.validate()\n"
        "    if order.ready:\n"
        "        order.ship()\n"
    ).encode()
    path = tmp_path / "unreachable_conditional.py"
    path.write_bytes(source)

    assert source_call_sequence_processes(path, hashlib.sha256(source).hexdigest()) == []


def test_python_elif_chain_preserves_ordered_guard_paths(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    if order.vip:\n"
        "        order.expedite()\n"
        "    elif order.ready:\n"
        "        order.ship()\n"
        "    else:\n"
        "        order.reject()\n"
    ).encode()
    path = tmp_path / "ordered_guards.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    assert [step["title"] for step in flow["steps"] if step["kind"] == "decision"] == [
        "order.vip", "order.ready",
    ]
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == "decision0"} == {
        "order.vip", "not (order.vip)",
    }
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == "decision1"} == {
        "order.ready", "not (order.ready)",
    }
    assert [step["title"] for step in flow["steps"] if step["kind"] == "action"] == [
        "order.expedite()", "order.ship()", "order.reject()",
    ]


def test_python_while_process_preserves_loop_back_edge_and_exit(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    while order.has_pending():\n"
        "        order.process_next()\n"
        "        order.record_step()\n"
    ).encode()
    path = tmp_path / "loop.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    decision = next(step for step in flow["steps"] if step["kind"] == "decision")
    actions = [step for step in flow["steps"] if step["kind"] == "action"]
    terminal = next(step for step in flow["steps"] if step["kind"] == "terminal")
    assert decision["title"] == "order.has_pending()"
    assert [step["title"] for step in actions] == ["order.process_next()", "order.record_step()"]
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == decision["id"]} == {
        "order.has_pending()", "not (order.has_pending())",
    }
    assert any(transition["from"] == actions[-1]["id"] and transition["to"] == decision["id"]
               for transition in flow["transitions"])
    assert any(transition["from"] == decision["id"] and transition["to"] == terminal["id"]
               and transition["condition"] == "not (order.has_pending())"
               for transition in flow["transitions"])
    assert cards[0]["evidence"][0]["quote"] in source.decode()


def test_python_unsupported_while_forms_fail_closed(tmp_path):
    for name, body in [
        ("infinite", "while True:\n        order.process_next()\n"),
        ("break", "while order.has_pending():\n        order.process_next()\n        break\n"),
        ("else", "while order.has_pending():\n        order.process_next()\n    else:\n        order.finish()\n"),
    ]:
        source = ("def fulfill(order):\n    " + body).encode()
        path = tmp_path / (name + ".py")
        path.write_bytes(source)
        assert source_call_sequence_processes(path, hashlib.sha256(source).hexdigest()) == []


def test_python_for_process_preserves_iteration_and_exhaustion_paths(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    for item in order.pending_items():\n"
        "        order.validate_item(item)\n"
        "        order.apply_item(item)\n"
    ).encode()
    path = tmp_path / "for_loop.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    decision = next(step for step in flow["steps"] if step["kind"] == "decision")
    actions = [step for step in flow["steps"] if step["kind"] == "action"]
    assert decision["title"] == "for item in order.pending_items()"
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == decision["id"]} == {
        "item available", "no more items",
    }
    assert [step["title"] for step in actions] == [
        "order.validate_item(item)", "order.apply_item(item)",
    ]
    assert any(transition["from"] == actions[-1]["id"] and transition["to"] == decision["id"]
               for transition in flow["transitions"])
    assert cards[0]["evidence"][0]["quote"] in source.decode()


def test_python_unsupported_for_forms_fail_closed(tmp_path):
    for name, loop in [
        ("empty", "for item in []:\n        order.apply_item(item)\n"),
        ("break", "for item in order.pending_items():\n        order.apply_item(item)\n        break\n"),
        ("else", "for item in order.pending_items():\n        order.apply_item(item)\n    else:\n        order.finish()\n"),
    ]:
        source = ("def fulfill(order):\n    " + loop).encode()
        path = tmp_path / (name + ".py")
        path.write_bytes(source)
        assert source_call_sequence_processes(path, hashlib.sha256(source).hexdigest()) == []


def test_python_match_process_preserves_literal_cases_and_default(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    match order.status:\n"
        "        case 'paid':\n"
        "            order.ship()\n"
        "        case 'pending':\n"
        "            order.wait()\n"
        "        case _:\n"
        "            order.reject()\n"
    ).encode()
    path = tmp_path / "match_flow.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    decisions = [step for step in flow["steps"] if step["kind"] == "decision"]
    assert [step["title"] for step in decisions] == [
        "order.status matches 'paid'", "order.status matches 'pending'",
    ]
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == decisions[0]["id"]} == {
        "order.status matches 'paid'", "not (order.status matches 'paid')",
    }
    assert {transition["condition"] for transition in flow["transitions"] if transition["from"] == decisions[1]["id"]} == {
        "order.status matches 'pending'", "not (order.status matches 'pending')",
    }
    assert [step["title"] for step in flow["steps"] if step["kind"] == "action"] == [
        "order.ship()", "order.wait()", "order.reject()",
    ]
    assert cards[0]["evidence"][0]["quote"] in source.decode()


def test_python_match_structural_pattern_or_duplicate_fails_closed(tmp_path):
    for name, branch in [
        ("structure", "case [item]:\n            order.ship()\n"),
        ("duplicate", "case 'paid':\n            order.ship()\n        case 'paid':\n            order.retry()\n"),
    ]:
        source = (
            "def fulfill(order):\n"
            "    match order.status:\n"
            f"        {branch}"
            "        case _:\n"
            "            order.reject()\n"
        ).encode()
        path = tmp_path / (name + ".py")
        path.write_bytes(source)
        assert source_call_sequence_processes(path, hashlib.sha256(source).hexdigest()) == []


def test_rust_inline_test_sequences_are_excluded_without_suppressing_adjacent_production(tmp_path):
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("rust"):
        pytest.skip("optional parser unavailable")
    source = (
        "fn production_flow(order: &Order, payment: &Payment) {\n"
        "    order.validate();\n"
        "    payment.capture();\n"
        "}\n"
        "#[test]\n"
        "fn test_inventory_refresh() {\n"
        "    std::fs::write(&path, b\"first\").unwrap();\n"
        "    std::fs::OpenOptions::new().write(true).open(&path).unwrap();\n"
        "}\n"
    ).encode()
    path = tmp_path / "inventory_prefetch.rs"
    path.write_bytes(source)
    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())
    assert len(cards) == 1
    assert cards[0]["evidence"][0]["quote"] == "order.validate();\n    payment.capture();"


def test_python_inline_test_sequences_are_excluded_without_suppressing_production(tmp_path):
    source = (
        "def fulfill(order, payment):\n"
        "    order.validate()\n"
        "    payment.capture()\n"
        "\n"
        "def test_inline_fixture(order, payment):\n"
        "    order.validate()\n"
        "    payment.capture()\n"
        "\n"
        "class TestOrders:\n"
        "    def fixture(self, order, payment):\n"
        "        order.validate()\n"
        "        payment.capture()\n"
    ).encode()
    path = tmp_path / "checkout.py"
    path.write_bytes(source)

    cards = source_call_sequence_processes(path, hashlib.sha256(source).hexdigest())

    assert len(cards) == 1
    assert cards[0]["evidence"][0]["quote"] == "order.validate()\n    payment.capture()"


@pytest.mark.parametrize(("filename", "source", "kind", "language"), [
    ("flow.py", b"def fulfill(order, payment):\n    payment.capture()\n    order.ship()\n", "python_call_sequence", None),
    ("flow.py", b"def fulfill(order):\n    if order.ready:\n        order.ship()\n    else:\n        order.reject()\n", "python_call_sequence", None),
    ("flow.py", b"def fulfill(order):\n    if order.ready:\n        if order.stock:\n            order.ship()\n        else:\n            order.backorder()\n    else:\n        order.reject()\n", "python_call_sequence", None),
    ("flow.py", b"def fulfill(order):\n    while order.has_pending():\n        order.process_next()\n        order.record_step()\n", "python_call_sequence", None),
    ("flow.py", b"def fulfill(order):\n    for item in order.pending_items():\n        order.validate_item(item)\n        order.apply_item(item)\n", "python_call_sequence", None),
    ("flow.py", b"async def fulfill(order):\n    async for item in order.pending_items():\n        await item.validate()\n        await item.ship()\n", "python_call_sequence", None),
    ("flow.py", b"def fulfill(order):\n    match order.status:\n        case 'paid':\n            order.ship()\n        case _:\n            order.reject()\n", "python_call_sequence", None),
    ("flow.py", b"def fulfill(order):\n    match order.status:\n        case 'paid' if order.approved:\n            return order.ship()\n        case _ if order.retryable:\n            return order.retry()\n        case _:\n            return order.reject()\n", "python_call_sequence", None),
    ("flow.ts", b"function fulfill(order: O, payment: P) { payment.capture(); order.ship(); }",
     "parsed_call_sequence", "typescript"),
    ("flow.ts", b"function fulfill(order: O, payment: P) { validatePayment(payment); shipOrder(order); }",
     "parsed_call_sequence", "typescript"),
])
def test_sequence_only_publishes_and_projects_with_verified_source(tmp_path, filename, source, kind, language):
    from local_ai_hub.preprocess_cards import _project_business_logic_evidence, _source_business_logic_candidates

    if language:
        from local_ai_hub.treesitter_parser import is_treesitter_available

        if not is_treesitter_available(language):
            pytest.skip("optional parser unavailable")
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    path = root / filename
    path.write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    config = {"security": {"allowed_roots": [str(root)]}}
    cards = source_call_sequence_processes(path, digest)
    assert publish_source_business_candidates(config, str(root), filename, digest) == "published"
    store = RepoKnowledgeStore(root)
    records = [item["record"] for item in store.catalog()["records"] if item["record"]["kind"] == "process"]
    assert len(records) == 1
    assert process_flow_findings(store.catalog()) == []
    assert records[0]["provenance"]["origin_kind"] == "deterministic"
    assert records[0]["payload"]["flow"] == cards[0]["process_flow"]
    forged = json.loads(json.dumps(cards[0]))
    forged["process_flow"]["steps"][0]["title"] = "invented"
    assert process_candidate_from_file_card(store, filename, digest, forged, "source-ast-sequence") is None
    rows = [{"path": filename, "content_hash": digest, "card_key": None, "card_json": "{}", "model": ""}]
    projection = _project_business_logic_evidence(str(root), rows, total_files=1)
    assert any(item.get("source_kind") == kind for item in projection["evidence"])
    assert _source_business_logic_candidates(projection)["processes"]


def test_python_match_guards_fall_through_to_later_cases_and_default(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    match order.status:\n"
        "        case 'paid' if order.approved:\n"
        "            return order.ship()\n"
        "        case _ if order.retryable:\n"
        "            return order.retry()\n"
        "        case _:\n"
        "            return order.reject()\n"
    )
    path = tmp_path / "guarded_match.py"
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    cards = source_call_sequence_processes(path, digest)

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    validate_process_flow(flow)
    steps = {step["id"]: step for step in flow["steps"]}
    transitions = flow["transitions"]
    assert "order.status matches 'paid' and guard (order.approved)" in steps["decision0"]["title"]
    assert "order.status matches _ and guard (order.retryable)" in steps["decision1"]["title"]
    assert any(edge["from"] == "decision0" and edge["to"] == "decision1" and "not (" in edge["condition"] for edge in transitions)
    assert any(edge["from"] == "decision1" and steps[edge["to"]]["title"] == "return order.reject()" for edge in transitions)


def test_python_sequence_dedup_preserves_distinct_transition_in_same_file(tmp_path):
    source = (
        "def fulfill(order):\n"
        "    match order.status:\n"
        "        case 'paid' if order.approved:\n"
        "            return order.ship()\n"
        "        case _:\n"
        "            return order.reject()\n"
        "\n"
        "def update(order):\n"
        "    if order.status == 'ready':\n"
        "        order.status = 'shipped'\n"
    )
    root = tmp_path / "project"
    (root / ".local-ai-hub").mkdir(parents=True)
    (root / ".local-ai-hub" / "project.json").write_text(json.dumps({
        "schema_version": 1, "project_id": "41a9ce2a-d6b9-4ff0-ae6a-87e6c884f7bb", "mode": "shared",
    }), encoding="utf-8")
    path = root / "flow.py"
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    assert publish_source_business_candidates(
        {"security": {"allowed_roots": [str(root)]}}, str(root), "flow.py", digest,
    ) == "published"
    records = [item["record"] for item in RepoKnowledgeStore(root).catalog()["records"]
               if item["record"]["kind"] == "process"]

    assert len(records) == 2
    spans = {(item["evidence"][0]["start_line"], item["evidence"][0]["end_line"]) for item in records}
    assert spans == {(2, 6), (9, 10)}


def test_python_async_for_process_preserves_iteration_and_exhaustion_paths(tmp_path):
    source = (
        "async def fulfill(order):\n"
        "    async for item in order.pending_items():\n"
        "        await item.validate()\n"
        "        await item.ship()\n"
    )
    path = tmp_path / "async_for_loop.py"
    path.write_text(source, encoding="utf-8")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()

    cards = source_call_sequence_processes(path, digest)

    assert len(cards) == 1
    flow = cards[0]["process_flow"]
    assert flow["steps"][0]["title"] == "async for item in order.pending_items()"
    assert {edge["condition"] for edge in flow["transitions"]} >= {"item available", "no more items"}
    assert any(edge["to"] == "decision0" and edge["from"] == "loop_step1" for edge in flow["transitions"])

