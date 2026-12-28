import hashlib

import pytest

from local_ai_hub.deterministic import DeterministicEngine
from local_ai_hub.repo_tools import RepositoryTools


def test_file_card_batch_matches_individual_snapshots_and_rejects_stale_hashes(tmp_path, monkeypatch):
    root = tmp_path / "project"
    root.mkdir()
    config = {"server": {"state_dir": str(tmp_path / "state")}}
    tools = RepositoryTools(config)
    engine = DeterministicEngine(config, tools)
    hashes = {}
    try:
        for name in ("a.py", "b.py"):
            source = f"def {name[0]}():\n    return 1\n".encode()
            (root / name).write_bytes(source)
            hashes[name] = hashlib.sha256(source).hexdigest()
            assert engine.update_file(str(root), name, content_hash=hashes[name])["success"]
        expected = {name: engine.file_card(str(root), name, expected_hash=digest)
                    for name, digest in hashes.items()}
        connects = []
        connect = engine._connect

        def counted_connect(*args, **kwargs):
            connects.append(True)
            return connect(*args, **kwargs)

        monkeypatch.setattr(engine, "_connect", counted_connect)
        assert engine.file_card_batch(str(root), hashes) == expected
        assert len(connects) == 1
        rejected = engine.file_card_batch(str(root), {"a.py": "wrong", "missing.py": "hash"})
        assert all(not card["success"] for card in rejected.values())
        with pytest.raises(ValueError, match="32"):
            engine.file_card_batch(str(root), {f"{i}.py": "hash" for i in range(33)})
        source = b"def changed():\n    return 2\n"
        (root / "a.py").write_bytes(source)
        new_hash = hashlib.sha256(source).hexdigest()
        assert engine.update_file(str(root), "a.py", content_hash=new_hash)["success"]
        assert not engine.file_card_batch(str(root), {"a.py": hashes["a.py"]})["a.py"]["success"]
        assert engine.file_card_batch(str(root), {"a.py": new_hash})["a.py"] == engine.file_card(
            str(root), "a.py", expected_hash=new_hash)
    finally:
        engine.close()
