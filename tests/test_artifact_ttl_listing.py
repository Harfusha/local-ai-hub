import time
from contextlib import closing

from local_ai_hub.artifacts import ArtifactStore


def test_artifact_listing_excludes_expired_artifacts(tmp_path):
    store = ArtifactStore(tmp_path)
    current_text = "cūr"
    current = store.put(current_text, kind="text")
    expired = store.put("expired", kind="text")

    with closing(store._connect()) as con:
        con.execute(
            "UPDATE artifacts SET created_at=? WHERE artifact_id=?",
            (time.time() - store.ttl_seconds - 1, expired),
        )
        con.commit()

    listed = store.list(limit=20)
    assert [item["artifact_id"] for item in listed] == [current]
    assert listed[0]["size_bytes"] == len(current_text.encode("utf-8"))
    assert store.get(expired)["error"] == "artifact not found or expired"
