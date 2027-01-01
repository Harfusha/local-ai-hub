import contextlib
from pathlib import Path
import time

import pytest

from local_ai_hub.nomic_shadow_producer import produce_nomic_shadow_index
from tests.test_nomic_shadow_producer import FakeStore, Owner, SourceStore, _snapshot


@pytest.mark.parametrize("interference", ["replace_stage", "foreign_source", "replace_source"])
def test_direct_stage_cleanup_preserves_foreign_files(tmp_path, interference):
    receipt, snapshot = _snapshot("synthetic original")
    source = SourceStore(receipt, snapshot)
    observed = {}

    class ClosingOwner(Owner):
        @contextlib.contextmanager
        def candidate_shadow_session(self, deadline, should_stop):
            with super().candidate_shadow_session(deadline, should_stop):
                yield self
            if interference == "replace_stage":
                stage = observed["stage"]
                data = stage.read_bytes()
                replacement = stage.with_suffix(".replacement")
                replacement.write_bytes(data)
                replacement.replace(stage)
                observed["replacement_bytes"] = data

    class InterferedStore(FakeStore):
        def index(self, root, *, workspace):
            observed["source_dir"] = Path(root)
            result = super().index(root, workspace=workspace)
            if interference in ("foreign_source", "replace_source"):
                marker = Path(root) / "another-owner.txt"
                marker.write_bytes(b"foreign fixture")
                if interference == "replace_source":
                    marker = marker.replace(Path(root) / "source-00000.txt")
                observed["marker"] = marker
            return result

    def factory(config, *, services):
        observed["stage"] = Path(config["nomic_candidate_shadow"]["staging_db_path"])
        return InterferedStore(config, services=services)

    result = produce_nomic_shadow_index(
        {"server": {"state_dir": str(tmp_path)}, "models": {}, "rag": {}},
        source, [receipt], owner=ClosingOwner(), deadline=time.monotonic() + 30,
        store_factory=factory,
    )
    if interference == "replace_stage":
        assert result["success"] is False
        assert observed["stage"].read_bytes() == observed["replacement_bytes"]
        assert not list(observed["stage"].parent.parent.glob("*.sqlite3"))
    else:
        assert result["success"] is False
        assert result["source_cleanup_unconfirmed"] is True
        assert observed["marker"].read_bytes() == b"foreign fixture"
        assert list(observed["source_dir"].iterdir()) == [observed["marker"]]
        assert not list(observed["stage"].parent.parent.glob("*.sqlite3"))
