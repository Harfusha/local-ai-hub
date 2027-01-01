import time
from pathlib import Path
from threading import Event

import pytest

from local_ai_hub.nomic_shadow_producer import (
    produce_nomic_shadow_final_index,
    produce_nomic_shadow_final_index_set,
    produce_nomic_shadow_index,
)
from tests.test_nomic_shadow_finalizer import _snapshot
from tests.test_nomic_shadow_projection import _config


class _Source:
    def __init__(self, rows, stop, stop_when):
        self.rows = {row["receipt"]["source_id"]: row for row in rows}
        self.stop = stop
        self.stop_when = stop_when
        self.reads = []

    def _read_original_document_source(self, receipt):
        self.reads.append(receipt["source_id"])
        row = self.rows[receipt["source_id"]]
        if self.stop_when == "after_first" and len(self.reads) == 1:
            self.stop.set()
        return {key: row[key] for key in ("receipt", "raw_content", "title", "metadata_json", "indexed_input")}


class _Owner:
    def __init__(self):
        self.sessions = 0

    def candidate_shadow_session(self, *args, **kwargs):
        self.sessions += 1
        raise AssertionError("owner must not start after cancellation")


@pytest.mark.parametrize("entrypoint", ["direct", "single", "set"])
@pytest.mark.parametrize("stop_when", ["entry", "after_first"])
def test_source_reads_stop_before_next_read_or_owner(tmp_path, entrypoint, stop_when):
    root = Path("synthetic-root")
    workspace = "synthetic-workspace"
    rows = [_snapshot(root, workspace=workspace, path="doc:" + name, raw="body " + name)
            for name in ("first", "second")]
    receipts = [row["receipt"] for row in rows]
    stop = Event()
    if stop_when == "entry":
        stop.set()
    source = _Source(rows, stop, stop_when)
    owner = _Owner()
    factory_calls = []

    def factory(*args, **kwargs):
        factory_calls.append(True)
        raise AssertionError("stage must not be created after cancellation")

    config = _config("cpu")
    config["server"] = {"state_dir": str(tmp_path / "state")}
    common = dict(owner=owner, deadline=time.monotonic() + 30,
                  should_stop=stop.is_set, store_factory=factory)
    if entrypoint == "direct":
        result = produce_nomic_shadow_index(config, source, receipts, **common)
    elif entrypoint == "single":
        result = produce_nomic_shadow_final_index(
            config, source, receipts, root=str(root), workspace=workspace, **common)
    else:
        result = produce_nomic_shadow_final_index_set(
            config, [{"workspace": workspace, "root": str(root), "source_store": source,
                      "source_receipts": receipts}], **common)
    assert source.reads == ([] if stop_when == "entry" else [receipts[0]["source_id"]])
    assert owner.sessions == 0
    assert factory_calls == []
    assert result["success"] is False
    assert result["candidate_only"] is True
    assert result["production_authorized"] is False
    assert result["activation_allowed"] is False
    assert "index_path" not in result
    assert result["cancelled"] is True
    assert result["error_code"] == "nomic_shadow_cancelled"
    assert not (tmp_path / "state").exists()


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
def test_direct_candidate_cancelled_inside_locked_source_recheck_never_publishes(tmp_path, device):
    from tests.test_nomic_shadow_producer import FakeStore, Owner, SourceStore, _snapshot as original

    receipt, snapshot = original("synthetic original")
    stop = Event()
    source = SourceStore(receipt, snapshot)
    source.on_final_read = stop.set
    owner = Owner(device)

    class Store(FakeStore):
        def index(self, root, *, workspace, should_yield):
            assert not should_yield()
            return super().index(root, workspace=workspace)

    result = produce_nomic_shadow_index(
        {"server": {"state_dir": str(tmp_path)}, "models": {}, "rag": {}},
        source, [receipt], owner=owner, deadline=time.monotonic() + 30,
        should_stop=stop.is_set, store_factory=Store)
    assert source.final_read_locked and stop.is_set()
    assert owner._receipt is None and not owner.active and owner.terminal["cleanup_confirmed"]
    assert result["success"] is False
    assert result["cancelled"] is True and result["activation_allowed"] is False
    assert "index_path" not in result
    assert not list(tmp_path.rglob("*.sqlite3*"))
