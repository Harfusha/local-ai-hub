from contextlib import closing
import hashlib
from pathlib import Path
import sqlite3

import pytest

from tests import test_nomic_staged_shadow_coverage as coverage_fixtures
from tools.nomic_staged_shadow_coverage import verify_staged_nomic_shadow_coverage

staged = coverage_fixtures.staged


@pytest.mark.parametrize("mutation", ["raw_content", "title", "metadata_json", "generation", "updated_at_ns", "foreign"])
def test_staged_rejects_changed_original_source_payload_or_roster(staged, mutation):
    config, result, roots, sources = staged
    stage = Path(result["index_path"])
    with closing(sqlite3.connect(stage)) as con:
        if mutation == "foreign":
            con.execute("""INSERT INTO rag_original_sources
                SELECT 'foreign-workspace',path,root_path_sha256,source_id,generation,
                raw_content_sha256,indexed_input_sha256,raw_content,title,metadata_json,
                content_bytes,updated_at_ns FROM rag_original_sources WHERE workspace=?""", ("workspace-a",))
        else:
            value = {"raw_content": "tampered", "title": "tampered", "metadata_json": '{\"x\":1}',
                     "generation": 99, "updated_at_ns": 999999999999999999}[mutation]
            con.execute(f"UPDATE rag_original_sources SET {mutation}=? WHERE workspace=?", (value, "workspace-a"))
        con.commit()
    result = {**result, "artifact_binding": {**result["artifact_binding"],
              "artifact_sha256": hashlib.sha256(stage.read_bytes()).hexdigest()}}
    with pytest.raises(ValueError):
        verify_staged_nomic_shadow_coverage(config, staged_result=result,
                                            workspace_roots=roots, source_snapshot=sources)
