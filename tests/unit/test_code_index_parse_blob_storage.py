from contextlib import closing
import json

import pytest

from local_ai_hub.code_index import CodeIndex
from local_ai_hub.code_index_constants import _PARSER_ANALYZER_VERSION
from local_ai_hub.code_index_parse_blobs import decode_parse_blob, encode_parse_blob
from local_ai_hub.repo_tools import RepositoryTools


def test_compressed_parse_blobs_round_trip_and_reject_corruption():
    payload = json.dumps({"symbols": [{"name": "žluťoučký"}], "refs": [], "edges": []}, ensure_ascii=False)
    assert decode_parse_blob(encode_parse_blob(payload)) == json.loads(payload)
    assert decode_parse_blob(payload) == json.loads(payload)
    with pytest.raises(ValueError):
        decode_parse_blob(b"LAH1broken")
    with pytest.raises(ValueError):
        decode_parse_blob(b"unknown")


def test_text_migration_is_bounded_and_keeps_parser_results(tmp_path):
    index = CodeIndex({"server": {"state_dir": str(tmp_path / "state")}}, RepositoryTools({}))
    payload = json.dumps({"symbols": [{"name": "hello", "line": 1}], "refs": [], "edges": [],
                          "parse_outcome": {"status": "ok"}})
    try:
        with closing(index._connect()) as con:
            con.executemany(
                "INSERT INTO parse_blobs(content_hash,analyzer_version,language,payload_json,updated_at) VALUES(?,?,?,?,?)",
                [(key, _PARSER_ANALYZER_VERSION, "python", payload, 1.0) for key in ("a", "b")],
            )
            con.commit()
        assert index._migrate_parse_blob_batch(1) == {"success": True, "converted": 1}
        with closing(index._connect()) as con:
            rows = con.execute("SELECT payload_json FROM parse_blobs").fetchall()
        assert sum(isinstance(row[0], bytes) for row in rows) == 1
        assert all(decode_parse_blob(row[0]) == json.loads(payload) for row in rows)
        assert index._migrate_parse_blob_batch(1)["converted"] == 1
        assert index._migrate_parse_blob_batch(1)["converted"] == 0
        assert index._parse_blob_get_with_report("a", "python")[0][0][0]["name"] == "hello"
        index._parse_blob_put("new", "python", [], [], [], {"status": "ok"})
        with closing(index._connect()) as con:
            assert con.execute("SELECT typeof(payload_json) FROM parse_blobs WHERE content_hash='new'").fetchone()[0] == "blob"
    finally:
        index.close()
