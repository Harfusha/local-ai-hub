from contextlib import closing
from types import SimpleNamespace

import pytest

from test_preprocess_rag_projection_loop import _build, _row


@pytest.mark.parametrize("change", ["none", "registration", "needs_hash"])
@pytest.mark.parametrize("kind", ["deterministic", "deterministic-barrel", "deterministic-stub", "deterministic-unreadable"])
def test_deterministic_card_store_rechecks_source_and_registration(tmp_path, monkeypatch, change, kind):
    with _build(tmp_path, monkeypatch) as (root, prep, _rag, _embed):
        root_text = str(root)
        with closing(prep._connect()) as con, con:
            con.execute("UPDATE projects SET phase='files',status='queued' WHERE root=?", (root_text,))
            con.execute("UPDATE file_refs SET card_key=NULL WHERE root=?", (root_text,))
        snapshot = _row(prep, root)
        with closing(prep._connect()) as con:
            original = con.execute(
                "SELECT content_hash FROM file_refs WHERE root=? AND path='package.json'", (root_text,),
            ).fetchone()[0]
            initial_cards = [tuple(row) for row in con.execute("SELECT * FROM content_cards ORDER BY card_key")]

        monkeypatch.setattr(prep, "deterministic", SimpleNamespace(
            file_card=lambda *_args, **_kwargs: {"success": kind == "deterministic", "card": {"purpose": "fixture fact"}},
        ))
        monkeypatch.setattr(prep.repo_tools, "file_slice", lambda *_args: {
            "success": kind != "deterministic-unreadable", "text": "fixture", "file_sha256": original,
        })
        monkeypatch.setattr("local_ai_hub.preprocess.is_trivial_barrel_module",
                            lambda *_args: kind == "deterministic-barrel")
        captures, stores = [], []
        monkeypatch.setattr(prep, "_capture_preprocessing_training_example", lambda *args: captures.append(args))
        store = prep._store_file_card

        def late_store(*args, **kwargs):
            stores.append(args[4])
            if change != "none":
                with closing(prep._connect()) as con, con:
                    if change == "registration":
                        con.execute(
                            "UPDATE projects SET workspace='replacement',registered_at=registered_at+1,"
                            "generation=generation+1 WHERE root=?", (root_text,),
                        )
                    else:
                        con.execute("UPDATE file_refs SET needs_hash=1 WHERE root=? AND path='package.json'",
                                    (root_text,))
                    assert con.execute(
                        "SELECT content_hash FROM file_refs WHERE root=? AND path='package.json'", (root_text,),
                    ).fetchone()[0] == original
            return store(*args, **kwargs)

        monkeypatch.setattr(prep, "_store_file_card", late_store)
        progressed = prep._step_file_card(snapshot)
        assert stores == [kind]
        with closing(prep._connect()) as con:
            ref = con.execute("SELECT card_key,needs_hash FROM file_refs WHERE root=? AND path='package.json'",
                              (root_text,)).fetchone()
            cards = [tuple(row) for row in con.execute("SELECT * FROM content_cards ORDER BY card_key")]
        if change == "none":
            assert progressed is True and ref["card_key"]
            assert len(captures) == 1
            assert cards != initial_cards
        else:
            assert progressed is False
            assert ref["card_key"] is None
            assert cards == initial_cards
            assert not captures
