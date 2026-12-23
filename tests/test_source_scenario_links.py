import hashlib

from local_ai_hub.source_scenario_links import scenario_step_links


def test_literal_pytest_bdd_steps_link_without_running_code(tmp_path):
    source = (b"from pytest_bdd import given as setup, when, then\n"
              b"@setup('an order')\ndef order(): raise RuntimeError('never run')\n"
              b"@when('shipping starts')\ndef ship(): pass\n"
              b"@then('a label is issued')\ndef label(): pass\n"
              b"@then(dynamic)\ndef dynamic_step(): pass\n"
              b"@other('a label is issued')\ndef unrelated(): pass\n")
    (tmp_path / "steps.py").write_bytes(source)
    digest = hashlib.sha256(source).hexdigest()
    evidence = [{"id": "e1", "source_kind": "scenario_expectation", "source": {
        "path": "shipping.feature", "start_line": 2,
        "quote": "Scenario: shipping\n Given an order\n When shipping starts\n Then a label is issued",
    }}]
    result = scenario_step_links(str(tmp_path), evidence, [("steps.py", digest)])
    assert [link["definition"]["symbol"] for link in result["links"]] == ["order", "ship", "label"]
    assert all(link["runtime_verified"] is False for link in result["links"])
    assert [link["scenario_step"]["line"] for link in result["links"]] == [3, 4, 5]
    (tmp_path / "steps.py").write_bytes(source + b"# changed\n")
    stale = scenario_step_links(str(tmp_path), evidence, [("steps.py", digest)])
    assert stale["links"] == [] and stale["unavailable_files"] == 1


def test_step_links_page_duplicates_and_skip_outline_placeholders(tmp_path):
    source = b"from pytest_bdd import then\n@then('done')\ndef check(): pass\n"
    (tmp_path / "steps.py").write_bytes(source)
    files = [("steps.py", hashlib.sha256(source).hexdigest())]
    evidence = [{"id": str(i), "source_kind": "scenario_expectation", "source": {
        "path": "example.feature", "start_line": i * 2 + 1,
        "quote": "Scenario: example\n Then done\n And done\n And <dynamic>",
    }} for i in range(40)]
    first = scenario_step_links(str(tmp_path), evidence, files)
    pages = [first]
    while pages[-1]["next_offset"] is not None:
        pages.append(scenario_step_links(str(tmp_path), evidence, files, pages[-1]["next_offset"]))
    assert [len(page["links"]) for page in pages] == [16, 16, 16, 16, 16]


def test_rebound_decorator_and_private_arguments_are_not_linked(tmp_path):
    source = (b"from pytest_bdd import given, then\n"
              b"given = other\n@ given('an order')\ndef fake(): pass\n"
              b"@then('done', target_fixture='token=privatevalue')\ndef private(): pass\n")
    (tmp_path / "steps.py").write_bytes(source)
    evidence = [{"id": "e", "source_kind": "scenario_expectation", "source": {
        "path": "test.feature", "start_line": 1, "quote": "Scenario: example\n Given an order\n Then done",
    }}]
    result = scenario_step_links(str(tmp_path), evidence, [("steps.py", hashlib.sha256(source).hexdigest())])
    assert result["links"] == []


def test_simple_parse_steps_link_without_executing_parser(tmp_path):
    source = (b"from pytest_bdd import given, then, parsers as p\n"
              b"from pytest_bdd.parsers import parse as parse_step\n"
              b"@given(p.parse('an order with {count:d} items'))\ndef order(): pass\n"
              b"@then(parse_step('total is {amount:f}'))\ndef total(): pass\n"
              b"@then(p.parse('code {value!r}'))\ndef unsupported(): pass\n")
    (tmp_path / "steps.py").write_bytes(source)
    evidence = [{"id": "e", "source_kind": "scenario_expectation", "source": {
        "path": "test.feature", "start_line": 1,
        "quote": "Scenario: example\n Given an order with 12 items\n Then total is 12.50\n And code abc",
    }}]
    files = [("steps.py", hashlib.sha256(source).hexdigest())]
    links = scenario_step_links(str(tmp_path), evidence, files)["links"]
    assert [link["definition"]["symbol"] for link in links] == ["order", "total"]
    assert all(link["authority"] == "static_simple_parse_match" and not link["runtime_verified"] for link in links)
    evidence[0]["source"]["quote"] = "Scenario: example\n Given an order with many items\n Then total is unknown"
    assert scenario_step_links(str(tmp_path), evidence, files)["links"] == []
