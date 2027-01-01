import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from local_ai_hub.nomic_shadow_finalizer import build_final_nomic_candidate_index_set
from local_ai_hub.nomic_shadow_producer import _shadow_identity_from_startup
from tests import test_nomic_project_only_stage as stage
from tests.test_nomic_shadow_producer import Owner


@pytest.mark.parametrize("fault", ["owned", "replace", "journal"])
def test_failed_build_cleans_only_owned_stage(tmp_path, fault):
    config, store, root, _ = stage._empty_standalone_store(tmp_path)
    legacy = store.db_path.read_bytes()
    identity = _shadow_identity_from_startup(Owner("cpu")._receipt)
    paths = []
    original = tmp_path / "retained-original.sqlite3"
    foreign_bytes = []

    def failing_factory(projected, **kwargs):
        path = Path(projected["nomic_candidate_shadow"]["staging_db_path"])
        paths.append(path)
        # Write to the reserved file without replacing its identity.
        with closing(sqlite3.connect(path)) as con, con:
            con.execute("CREATE TABLE fixture(value TEXT)")
            con.execute("INSERT INTO fixture VALUES('owned')")
        if fault == "journal":
            Path(str(path) + "-journal").write_bytes(b"unresolved journal")
        elif fault == "replace":
            os.replace(path, original)
            with closing(sqlite3.connect(path)) as con, con:
                con.execute("CREATE TABLE fixture(value TEXT)")
                con.execute("INSERT INTO fixture VALUES('foreign')")
            assert not os.path.samefile(original, path)
            foreign_bytes.append(path.read_bytes())
        raise RuntimeError("synthetic build failure")

    result = build_final_nomic_candidate_index_set(
        config=config, workspace_entries=[{
            "workspace": "project-only", "root": str(root), "source_store": store,
            "source_snapshots": [],
        }],
        owner_identity=identity, services=lambda identity: SimpleNamespace(identity=identity),
        store_factory=failing_factory,
    )
    assert len(paths) == 1
    assert result["success"] is False
    assert result.get("owner_receipt_verified") is not True
    assert result["activation_allowed"] is False
    assert result["staging_retained"] is (fault != "owned")
    if fault == "journal":
        assert paths[0].is_file()
        assert Path(str(paths[0]) + "-journal").read_bytes() == b"unresolved journal"
    elif fault == "replace":
        assert original.is_file()
        assert paths[0].is_file()
        assert paths[0].read_bytes() == foreign_bytes[0]
    else:
        assert not paths[0].exists()
    assert store.db_path.read_bytes() == legacy
