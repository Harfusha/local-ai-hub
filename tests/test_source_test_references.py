from __future__ import annotations

import hashlib

import pytest

from local_ai_hub.source_test_references import (
    find_test_source_references,
    rule_test_reference_candidates,
)


def _write(path, text: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.encode("utf-8")
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def _require_typescript_parser() -> None:
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("typescript"):
        pytest.skip("optional TypeScript grammar unavailable")


def _require_go_parser() -> None:
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("go"):
        pytest.skip("optional Go grammar unavailable")


def _require_csharp_parser() -> None:
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("csharp"):
        pytest.skip("optional C# grammar unavailable")


def _require_java_parser() -> None:
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("java"):
        pytest.skip("optional Java grammar unavailable")


def _require_rust_parser() -> None:
    from local_ai_hub.treesitter_parser import is_treesitter_available

    if not is_treesitter_available("rust"):
        pytest.skip("optional Rust grammar unavailable")


def test_typescript_test_maps_aliased_import_to_exact_source_symbol(tmp_path):
    _require_typescript_parser()
    root = tmp_path
    source_digest = _write(
        root / "src" / "checkout.ts",
        "export function charge(order: Order) {\n"
        "  if (!order.ready) throw new Error('not ready');\n"
        "  return order.total;\n"
        "}\n",
    )
    test_digest = _write(
        root / "tests" / "checkout.test.ts",
        'import { charge as chargeOrder } from "../src/checkout";\n'
        'test("charges a ready order", () => {\n'
        "  expect(chargeOrder({ ready: true, total: 3 })).toBe(3);\n"
        "});\n",
    )

    result = find_test_source_references(
        str(root), "tests/checkout.test.ts",
        [{"path": "src/checkout.ts", "name": "charge"}],
    )

    assert len(result) == 1
    assert result[0]["source_path"] == "src/checkout.ts"
    assert result[0]["source_symbol"] == "charge"
    assert result[0]["line"] == 3
    assert result[0]["test_digest"] == test_digest
    assert result[0]["authority"] == "static_imported_call"
    assert result[0]["runtime_verified"] is False
    assert source_digest


def test_typescript_business_rule_links_to_matching_test_candidate(tmp_path):
    _require_typescript_parser()
    root = tmp_path
    source_digest = _write(
        root / "src" / "checkout.ts",
        "export function charge(order: Order) {\n"
        "  if (!order.ready) throw new Error('not ready');\n"
        "  return order.total;\n"
        "}\n",
    )
    _write(
        root / "tests" / "checkout.test.ts",
        'import { charge } from "../src/checkout";\n'
        'test("charges a ready order", () => {\n'
        "  expect(charge({ ready: true, total: 3 })).toBe(3);\n"
        "});\n",
    )

    class Index:
        def impact(self, project_root, paths, *, max_symbols, max_dependents):
            assert project_root == str(root)
            assert paths == ["src/checkout.ts"]
            return {"success": True, "root": str(root), "suggested_tests": [
                {"path": "tests/checkout.test.ts"},
            ]}

    record = {
        "id": "rule_checkout_ready",
        "kind": "business_rule",
        "evidence": [{
            "path": "src/checkout.ts",
            "content_digest": source_digest,
            "start_line": 2,
        }],
    }

    result = rule_test_reference_candidates(str(root), [record], Index())

    assert len(result["rule_checkout_ready"]) == 1
    candidate = result["rule_checkout_ready"][0]
    assert candidate["test_path"] == "tests/checkout.test.ts"
    assert candidate["source_path"] == "src/checkout.ts"
    assert candidate["source_symbol"] == "charge"
    assert candidate["runtime_verified"] is False


def test_typescript_test_maps_namespace_import_to_exact_source_symbol(tmp_path):
    _require_typescript_parser()
    root = tmp_path
    _write(
        root / "src" / "checkout.ts",
        "export function charge(order: Order) {\n"
        "  if (!order.ready) throw new Error('not ready');\n"
        "  return order.total;\n"
        "}\n",
    )
    _write(
        root / "tests" / "checkout.test.ts",
        'import * as checkout from "../src/checkout";\n'
        'test("charges a ready order", () => {\n'
        "  expect(checkout.charge({ ready: true, total: 3 })).toBe(3);\n"
        "});\n",
    )

    result = find_test_source_references(
        str(root), "tests/checkout.test.ts",
        [{"path": "src/checkout.ts", "name": "charge"}],
    )

    assert len(result) == 1
    assert result[0]["source_path"] == "src/checkout.ts"
    assert result[0]["source_symbol"] == "charge"
    assert result[0]["authority"] == "static_imported_call"
    assert result[0]["runtime_verified"] is False


def test_namespace_comment_cannot_create_imported_call_reference(tmp_path):
    _require_typescript_parser()
    root = tmp_path
    _write(
        root / "src" / "checkout.ts",
        "export function charge(order: Order) {\n"
        "  if (!order.ready) throw new Error('not ready');\n"
        "  return order.total;\n"
        "}\n",
    )
    _write(
        root / "tests" / "checkout.test.ts",
        'import * as checkout from "../src/checkout";\n'
        'test("charges a ready order", () => {\n'
        '  charge({ ready: true, total: 3 }); const sample = "checkout.charge(...)"; // checkout.charge(...)\n'
        "});\n",
    )

    result = find_test_source_references(
        str(root), "tests/checkout.test.ts",
        [{"path": "src/checkout.ts", "name": "charge"}],
    )

    assert result == []


def test_go_test_maps_same_package_call_to_unique_source_symbol(tmp_path):
    _require_go_parser()
    root = tmp_path
    source_digest = _write(
        root / "checkout.go",
        "package checkout\n\nfunc Charge() int { return 3 }\n",
    )
    test_digest = _write(
        root / "checkout_test.go",
        "package checkout\n\n"
        "import \"testing\"\n\n"
        "func TestCharge(t *testing.T) {\n"
        "  if Charge() != 3 { t.Fatal(\"wrong total\") }\n"
        "}\n",
    )

    result = find_test_source_references(
        str(root), "checkout_test.go",
        [{"path": "checkout.go", "name": "checkout/Charge", "container": "checkout", "kind": "function"}],
    )

    assert len(result) == 1
    assert result[0]["source_path"] == "checkout.go"
    assert result[0]["source_symbol"] == "checkout/Charge"
    assert result[0]["test_symbol"] == "TestCharge"
    assert result[0]["test_digest"] == test_digest
    assert result[0]["authority"] == "static_same_package_call"
    assert result[0]["runtime_verified"] is False
    assert source_digest


def test_go_test_rejects_ambiguous_same_package_targets(tmp_path):
    _require_go_parser()
    root = tmp_path
    _write(
        root / "checkout_test.go",
        "package checkout\n\n"
        "import \"testing\"\n\n"
        "func TestCharge(t *testing.T) { _ = Charge() }\n",
    )

    result = find_test_source_references(
        str(root), "checkout_test.go",
        [
            {"path": "checkout.go", "name": "checkout/Charge", "container": "checkout", "kind": "function"},
            {"path": "other.go", "name": "checkout/Charge", "container": "checkout", "kind": "function"},
        ],
    )

    assert result == []


def test_go_business_rule_links_to_matching_test_candidate(tmp_path):
    _require_go_parser()
    root = tmp_path
    source_digest = _write(
        root / "checkout.go",
        "package checkout\n\nfunc Charge() int {\n  return 3\n}\n",
    )
    _write(
        root / "checkout_test.go",
        "package checkout\n\n"
        "import \"testing\"\n\n"
        "func TestCharge(t *testing.T) {\n"
        "  if Charge() != 3 { t.Fatal(\"wrong total\") }\n"
        "}\n",
    )

    class Index:
        def impact(self, project_root, paths, *, max_symbols, max_dependents):
            assert project_root == str(root)
            assert paths == ["checkout.go"]
            return {"success": True, "root": str(root), "suggested_tests": [
                {"path": "checkout_test.go"},
            ]}

    record = {
        "id": "rule_checkout_charge",
        "kind": "business_rule",
        "evidence": [{"path": "checkout.go", "content_digest": source_digest, "start_line": 4}],
    }

    result = rule_test_reference_candidates(str(root), [record], Index())

    assert len(result["rule_checkout_charge"]) == 1
    candidate = result["rule_checkout_charge"][0]
    assert candidate["test_path"] == "checkout_test.go"
    assert candidate["source_path"] == "checkout.go"
    assert candidate["source_symbol"] == "checkout/Charge"
    assert candidate["runtime_verified"] is False


def test_csharp_test_maps_qualified_call_through_namespace_import(tmp_path):
    _require_csharp_parser()
    root = tmp_path
    source_digest = _write(
        root / "src" / "CheckoutRules.cs",
        "namespace Checkout {\n"
        "  public static class CheckoutRules {\n"
        "    public static int Charge() => 3;\n"
        "  }\n"
        "}\n",
    )
    test_digest = _write(
        root / "tests" / "CheckoutRulesTests.cs",
        "using Checkout;\n"
        "namespace Checkout.Tests {\n"
        "  public class CheckoutRulesTests {\n"
        "    [Fact] public void ChargeTest() { var result = CheckoutRules.Charge(); }\n"
        "  }\n"
        "}\n",
    )
    result = find_test_source_references(
        str(root), "tests/CheckoutRulesTests.cs",
        [{"path": "src/CheckoutRules.cs", "name": "Checkout/CheckoutRules/Charge",
          "container": "Checkout/CheckoutRules", "kind": "method"}],
    )

    assert len(result) == 1
    assert result[0]["source_path"] == "src/CheckoutRules.cs"
    assert result[0]["source_symbol"] == "Checkout/CheckoutRules/Charge"
    assert result[0]["test_symbol"].endswith("/ChargeTest")
    assert result[0]["test_digest"] == test_digest
    assert result[0]["authority"] == "static_imported_qualified_call"
    assert result[0]["runtime_verified"] is False
    assert source_digest


def test_csharp_test_rejects_unqualified_same_name_call(tmp_path):
    _require_csharp_parser()
    root = tmp_path
    _write(
        root / "src" / "CheckoutRules.cs",
        "namespace Checkout { public static class CheckoutRules { public static int Charge() => 3; } }\n",
    )
    _write(
        root / "tests" / "CheckoutRulesTests.cs",
        "using Checkout;\n"
        "namespace Checkout.Tests {\n"
        "  public class CheckoutRulesTests {\n"
        "    [Fact] public void ChargeTest() { Charge(); }\n"
        "  }\n"
        "}\n",
    )

    result = find_test_source_references(
        str(root), "tests/CheckoutRulesTests.cs",
        [{"path": "src/CheckoutRules.cs", "name": "Checkout/CheckoutRules/Charge",
          "container": "Checkout/CheckoutRules", "kind": "method"}],
    )

    assert result == []


def test_csharp_business_rule_links_to_matching_test_candidate(tmp_path):
    _require_csharp_parser()
    root = tmp_path
    source_digest = _write(
        root / "src" / "CheckoutRules.cs",
        "namespace Checkout {\n"
        "  public static class CheckoutRules {\n"
        "    public static int Charge() {\n"
        "      return 3;\n"
        "    }\n"
        "  }\n"
        "}\n",
    )
    _write(
        root / "tests" / "CheckoutRulesTests.cs",
        "using Checkout;\n"
        "namespace Checkout.Tests {\n"
        "  public class CheckoutRulesTests {\n"
        "    [Fact] public void ChargeTest() { var result = CheckoutRules.Charge(); }\n"
        "  }\n"
        "}\n",
    )

    class Index:
        def impact(self, project_root, paths, *, max_symbols, max_dependents):
            assert project_root == str(root)
            assert paths == ["src/CheckoutRules.cs"]
            return {"success": True, "root": str(root), "suggested_tests": [
                {"path": "tests/CheckoutRulesTests.cs"},
            ]}

    record = {
        "id": "rule_checkout_charge",
        "kind": "business_rule",
        "evidence": [{"path": "src/CheckoutRules.cs", "content_digest": source_digest, "start_line": 4}],
    }

    result = rule_test_reference_candidates(str(root), [record], Index())

    assert len(result["rule_checkout_charge"]) == 1
    candidate = result["rule_checkout_charge"][0]
    assert candidate["test_path"] == "tests/CheckoutRulesTests.cs"
    assert candidate["source_path"] == "src/CheckoutRules.cs"
    assert candidate["source_symbol"] == "Checkout/CheckoutRules/Charge"
    assert candidate["runtime_verified"] is False


def test_java_test_maps_qualified_call_through_exact_import(tmp_path):
    _require_java_parser()
    root = tmp_path
    source_digest = _write(
        root / "src" / "CheckoutRules.java",
        "package com.example;\n"
        "public class CheckoutRules {\n"
        "  public static int charge() { return 3; }\n"
        "}\n",
    )
    test_digest = _write(
        root / "tests" / "CheckoutRulesTest.java",
        "package com.example.tests;\n"
        "import com.example.CheckoutRules;\n"
        "class CheckoutRulesTest {\n"
        "  @Test void chargeTest() { int result = CheckoutRules.charge(); }\n"
        "}\n",
    )

    result = find_test_source_references(
        str(root), "tests/CheckoutRulesTest.java",
        [{"path": "src/CheckoutRules.java", "name": "CheckoutRules/charge",
          "container": "CheckoutRules", "package": "com.example", "kind": "method"}],
    )

    assert len(result) == 1
    assert result[0]["source_path"] == "src/CheckoutRules.java"
    assert result[0]["source_symbol"] == "CheckoutRules/charge"
    assert result[0]["test_symbol"].endswith("/chargeTest")
    assert result[0]["test_digest"] == test_digest
    assert result[0]["authority"] == "static_imported_qualified_call"
    assert result[0]["runtime_verified"] is False
    assert source_digest


def test_java_test_rejects_unqualified_same_name_call(tmp_path):
    _require_java_parser()
    root = tmp_path
    _write(
        root / "src" / "CheckoutRules.java",
        "package com.example; public class CheckoutRules { public static int charge() { return 3; } }\n",
    )
    _write(
        root / "tests" / "CheckoutRulesTest.java",
        "package com.example.tests;\n"
        "import com.example.CheckoutRules;\n"
        "class CheckoutRulesTest { @Test void chargeTest() { charge(); } }\n",
    )

    result = find_test_source_references(
        str(root), "tests/CheckoutRulesTest.java",
        [{"path": "src/CheckoutRules.java", "name": "CheckoutRules/charge",
          "container": "CheckoutRules", "package": "com.example", "kind": "method"}],
    )

    assert result == []


def test_java_business_rule_links_to_matching_test_candidate(tmp_path):
    _require_java_parser()
    root = tmp_path
    source_digest = _write(
        root / "src" / "CheckoutRules.java",
        "package com.example;\n"
        "public class CheckoutRules {\n"
        "  public static int charge() {\n"
        "    return 3;\n"
        "  }\n"
        "}\n",
    )
    _write(
        root / "tests" / "CheckoutRulesTest.java",
        "package com.example.tests;\n"
        "import com.example.CheckoutRules;\n"
        "class CheckoutRulesTest { @Test void chargeTest() { int result = CheckoutRules.charge(); } }\n",
    )

    class Index:
        def impact(self, project_root, paths, *, max_symbols, max_dependents):
            assert project_root == str(root)
            assert paths == ["src/CheckoutRules.java"]
            return {"success": True, "root": str(root), "suggested_tests": [
                {"path": "tests/CheckoutRulesTest.java"},
            ]}

    record = {
        "id": "rule_checkout_charge",
        "kind": "business_rule",
        "evidence": [{"path": "src/CheckoutRules.java", "content_digest": source_digest, "start_line": 4}],
    }

    result = rule_test_reference_candidates(str(root), [record], Index())

    assert len(result["rule_checkout_charge"]) == 1
    candidate = result["rule_checkout_charge"][0]
    assert candidate["test_path"] == "tests/CheckoutRulesTest.java"
    assert candidate["source_path"] == "src/CheckoutRules.java"
    assert candidate["source_symbol"] == "CheckoutRules/charge"
    assert candidate["runtime_verified"] is False


def test_rust_inline_test_maps_explicit_super_call_to_source_function(tmp_path):
    _require_rust_parser()
    root = tmp_path
    source_digest = _write(
        root / "src" / "checkout.rs",
        "fn charge() -> i32 { 3 }\n\n"
        "#[cfg(test)]\n"
        "mod tests {\n"
        "  use super::*;\n"
        "  #[test]\n"
        "  fn charge_returns_value() {\n"
        "    let result = super::charge();\n"
        "    assert_eq!(result, 3);\n"
        "  }\n"
        "}\n",
    )
    result = find_test_source_references(
        str(root), "src/checkout.rs",
        [{"path": "src/checkout.rs", "name": "charge", "module_path": "", "kind": "function"}],
    )

    assert len(result) == 1
    assert result[0]["source_path"] == "src/checkout.rs"
    assert result[0]["source_symbol"] == "charge"
    assert result[0]["test_symbol"] == "charge_returns_value"
    assert result[0]["authority"] == "static_same_file_rust_test_call"
    assert result[0]["runtime_verified"] is False
    assert source_digest


def test_rust_business_rule_links_to_inline_test_candidate(tmp_path):
    _require_rust_parser()
    root = tmp_path
    source_digest = _write(
        root / "src" / "checkout.rs",
        "fn charge() -> i32 {\n"
        "  3\n"
        "}\n\n"
        "#[cfg(test)]\n"
        "mod tests {\n"
        "  #[test]\n"
        "  fn charge_returns_value() {\n"
        "    let result = super::charge();\n"
        "    assert_eq!(result, 3);\n"
        "  }\n"
        "}\n",
    )

    class Index:
        def impact(self, project_root, paths, *, max_symbols, max_dependents):
            assert project_root == str(root)
            assert paths == ["src/checkout.rs"]
            return {"success": True, "root": str(root), "suggested_tests": [
                {"path": "src/checkout.rs"},
            ]}

    record = {
        "id": "rule_checkout_charge",
        "kind": "business_rule",
        "evidence": [{"path": "src/checkout.rs", "content_digest": source_digest, "start_line": 2}],
    }

    result = rule_test_reference_candidates(str(root), [record], Index())

    assert len(result["rule_checkout_charge"]) == 1
    candidate = result["rule_checkout_charge"][0]
    assert candidate["test_path"] == "src/checkout.rs"
    assert candidate["source_path"] == "src/checkout.rs"
    assert candidate["source_symbol"] == "charge"
    assert candidate["runtime_verified"] is False


def test_rust_helper_function_without_test_attribute_is_not_a_test_candidate(tmp_path):
    _require_rust_parser()
    root = tmp_path
    _write(
        root / "src" / "checkout.rs",
        "fn charge() -> i32 { 3 }\n"
        "mod tests {\n"
        "  fn helper() { let _ = super::charge(); }\n"
        "}\n",
    )

    result = find_test_source_references(
        str(root), "src/checkout.rs",
        [{"path": "src/checkout.rs", "name": "charge", "module_path": "", "kind": "function"}],
    )

    assert result == []
