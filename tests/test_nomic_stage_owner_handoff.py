import hashlib
import os
import shutil
import time
from pathlib import Path

import pytest

from local_ai_hub.nomic_shadow_producer import (
    produce_nomic_shadow_final_index,
    produce_nomic_shadow_final_index_set,
)
from tests import test_nomic_project_only_stage as stage
from tests.test_nomic_shadow_producer import Owner


@pytest.mark.parametrize("device", ["cpu", "cuda:0"])
@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("single", [False, True])
def test_terminal_handoff_requires_original_stage_file(tmp_path, device, replace, single):
    config, store, root, inventory = stage._empty_standalone_store(tmp_path)
    retained_hash = hashlib.sha256(store.db_path.read_bytes()).hexdigest()
    paths = []
    original = tmp_path / "retained-stage.sqlite3"
    copied_bytes = []

    def factory(config, **kwargs):
        candidate = stage._LazyCandidate(config, source=store)
        paths.append(Path(candidate.db_path))
        return candidate

    class HandoffOwner(Owner):
        def candidate_shadow_terminal_receipt(self):
            if replace:
                assert len(paths) == 1
                path = paths[0]
                copied_bytes.append(path.read_bytes())
                os.replace(path, original)
                shutil.copyfile(original, path)
                assert not os.path.samefile(original, path)
                assert path.read_bytes() == copied_bytes[0]
            return super().candidate_shadow_terminal_receipt()

    entry = {
        "workspace": "project-only", "root": str(root), "source_store": store,
        "source_receipts": inventory["receipts"],
    }
    options = dict(owner=HandoffOwner(device), deadline=time.monotonic() + 30, store_factory=factory)
    if single:
        result = produce_nomic_shadow_final_index(config, **entry, **options)
    else:
        result = produce_nomic_shadow_final_index_set(config, workspace_entries=[entry], **options)
    assert len(paths) == 1
    if replace:
        assert result["success"] is False
        assert result.get("owner_receipt_verified") is not True
        assert original.read_bytes() == copied_bytes[0]
        assert paths[0].is_file()
        assert paths[0].read_bytes() == copied_bytes[0]
    else:
        assert result["success"] is True, result
        assert result["owner_receipt_verified"] is True
        assert result["activation_allowed"] is False
        assert paths[0].is_file()
    assert hashlib.sha256(store.db_path.read_bytes()).hexdigest() == retained_hash
