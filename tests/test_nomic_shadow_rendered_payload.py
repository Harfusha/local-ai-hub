from contextlib import closing
import sqlite3

import pytest

from local_ai_hub.rag_workspaces import _write_original_document_source
from tools.nomic_shadow_coverage import _require_original_payloads


def _render(raw, title, metadata):
    parts = [f"Title: {title}"]
    if metadata:
        parts.append(f"Metadata: {metadata}")
    parts.append(f"Content:\n{raw.strip()}")
    return "\n".join(parts)


@pytest.mark.parametrize("damage", ["none", "title", "metadata", "raw"])
def test_original_payload_binds_exact_rendered_input(damage):
    key = ("synthetic", "manual:note")
    raw = "  synthetic body\n "
    title = "Synthetic title"
    metadata = '{"tag":"fixture"}'
    indexed = _render(raw, title, metadata)
    if damage == "title":
        title = "Changed title"
    elif damage == "metadata":
        metadata = '{"tag":"changed"}'
    elif damage == "raw":
        raw = "  changed body\n "

    with closing(sqlite3.connect(":memory:")) as old, closing(sqlite3.connect(":memory:")) as new:
        for con in (old, new):
            con.execute("CREATE TABLE rag_documents(workspace TEXT,path TEXT)")
            _write_original_document_source(
                con, root_path_sha256="f" * 64, workspace=key[0], path=key[1],
                raw_content=raw, indexed_input=indexed, title=title, metadata_json=metadata,
            )
            con.execute("UPDATE rag_original_sources SET updated_at_ns=123456789")
            con.commit()
        args = (old, new, {key: raw}, {key: indexed}, {}, {})
        if damage == "none":
            _require_original_payloads(*args)
        else:
            with pytest.raises(ValueError):
                _require_original_payloads(*args)
