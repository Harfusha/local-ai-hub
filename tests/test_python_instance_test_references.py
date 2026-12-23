from local_ai_hub.source_test_references import find_test_source_references


def test_direct_constructed_instances_link_only_unambiguous_calls(tmp_path):
    source = tmp_path / "orders.py"
    source.write_text("class Order:\n    def pay(self):\n        return True\n", encoding="utf-8")
    test = tmp_path / "test_orders.py"
    test.write_text('''from orders import Order as Purchase
import orders as domain

def test_named():
    order = Purchase()
    assert order.pay()

def test_module():
    order: domain.Order = domain.Order()
    assert order.pay()

def test_reassigned():
    order = Purchase()
    order = other()
    assert order.pay()

def test_modified():
    order = Purchase()
    order.pay = other
    assert order.pay()

def test_fixture(order):
    assert order.pay()

def test_before():
    assert order.pay()
    order = Purchase()
''', encoding="utf-8")
    refs = find_test_source_references(
        str(tmp_path), test.name, [{"path": source.name, "name": "Order.pay"}],
    )
    assert {item["test_symbol"] for item in refs} == {"test_named", "test_module"}
    assert all(item["source_symbol"] == "Order.pay" for item in refs)
    assert all(item["runtime_verified"] is False for item in refs)
    assert all(item["assertion_line"] == item["line"] for item in refs)


def test_shadowed_constructor_and_setattr_are_not_inferred(tmp_path):
    (tmp_path / "orders.py").write_text("class Order: pass\n", encoding="utf-8")
    (tmp_path / "test_orders.py").write_text('''from orders import Order

def test_shadowed(Order):
    order = Order()
    assert order.pay()

def test_mutated():
    order = Order()
    setattr(order, "pay", other)
    assert order.pay()

def test_local_import_shadows():
    from elsewhere import Order
    order = Order()
    assert order.pay()

def test_global_binding():
    global order
    order = Order()
    assert order.pay()
''', encoding="utf-8")
    assert find_test_source_references(
        str(tmp_path), "test_orders.py", [{"path": "orders.py", "name": "Order.pay"}],
    ) == []
