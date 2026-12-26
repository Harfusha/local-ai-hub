from contextlib import contextmanager
from types import SimpleNamespace

from local_ai_hub import business_inventory_pages as pages
from local_ai_hub.monotonic_deadline import MonotonicDeadline, deadline_scope
from local_ai_hub.repo_knowledge import _DIR


def test_large_inventory_is_not_rejected_by_entry_count(tmp_path, monkeypatch):
    (tmp_path / _DIR / "rules").mkdir(parents=True)

    class Entry:
        def __init__(self, index):
            self.name = f"rule-{index}.json"

        def stat(self, **kwargs):
            return SimpleNamespace(st_size=1, st_mtime_ns=1, st_ctime_ns=1)

        def is_file(self, **kwargs):
            return True

    @contextmanager
    def scan(_):
        yield (Entry(i) for i in range(4100))

    monkeypatch.setattr(pages, "os", SimpleNamespace(scandir=scan))
    result = pages._inventory(SimpleNamespace(root=tmp_path))
    assert result is not None
    assert len(result[0]) == 4100


def test_inventory_respects_expired_request_budget(tmp_path):
    (tmp_path / _DIR / "rules").mkdir(parents=True)
    (tmp_path / _DIR / "rules" / "rule-1.json").write_text("{}")
    with deadline_scope(MonotonicDeadline(0)):
        assert pages._inventory(SimpleNamespace(root=tmp_path)) is None
