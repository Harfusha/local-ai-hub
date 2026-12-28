from types import SimpleNamespace

import pytest

from tests import conftest


class _Hook:
    def __init__(self):
        self.deselected = []

    def pytest_deselected(self, *, items):
        self.deselected.extend(items)


class _Item:
    def __init__(self, nodeid, markers):
        self.nodeid = nodeid
        self._markers = [SimpleNamespace(name=name) for name in markers]

    def iter_markers(self):
        return iter(self._markers)

    def add_marker(self, marker):
        self._markers.append(SimpleNamespace(name=marker.name))


@pytest.mark.unit
def test_cache_skips_only_pure_unit_items(monkeypatch):
    items = [
        _Item("tests/unit/test_pure.py::test_case", {"unit"}),
        _Item("tests/unit/test_storage.py::test_case", {"unit", "storage"}),
        _Item("tests/integration/test_api.py::test_case", {"unit", "integration"}),
        _Item("tests/acceptance/test_flow.py::test_case", {"unit", "acceptance", "slow"}),
        _Item("tests/unit/test_critical.py::test_case", {"unit", "critical"}),
        _Item("tests/unit/test_preprocess.py::test_case", {"unit", "preprocess"}),
        _Item("tests/unit/test_repo.py::test_case", {"unit", "repo"}),
        _Item("tests/unit/test_tokens.py::test_case", {"unit", "token_economy"}),
        _Item("tests/unit/test_unknown.py::test_case", {"unit", "new_domain"}),
        _Item("tests/test_unmarked.py::test_case", {"fast"}),
    ]
    signatures = {item.nodeid: f"sig-{index}" for index, item in enumerate(items)}
    monkeypatch.setattr(conftest, "_result_cache_enabled", lambda _config: True)
    monkeypatch.setattr(conftest, "_test_item_signature", lambda item: signatures[item.nodeid])
    hook = _Hook()
    config = SimpleNamespace(
        cache=SimpleNamespace(get=lambda *_args: signatures),
        hook=hook,
    )

    conftest.pytest_collection_modifyitems(config, items)

    assert [item.nodeid for item in hook.deselected] == ["tests/unit/test_pure.py::test_case"]
    assert [item.nodeid for item in items] == [
        "tests/unit/test_storage.py::test_case",
        "tests/integration/test_api.py::test_case",
        "tests/acceptance/test_flow.py::test_case",
        "tests/unit/test_critical.py::test_case",
        "tests/unit/test_preprocess.py::test_case",
        "tests/unit/test_repo.py::test_case",
        "tests/unit/test_tokens.py::test_case",
        "tests/unit/test_unknown.py::test_case",
        "tests/test_unmarked.py::test_case",
    ]
