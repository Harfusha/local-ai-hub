from pathlib import Path
from types import SimpleNamespace

from local_ai_hub.basalt_identity import observe_basalt_identity, prepare_basalt_identity_receipt
from local_ai_hub.basalt_runtime import BasaltConfig
from test_basalt_identity import pack, ready


def test_switching_roles_reuses_file_receipts_until_weight_changes(tmp_path, monkeypatch):
    engine = tmp_path / "engine.exe"
    engine.write_bytes(b"fixture engine")
    routes = []
    for name in ("first", "second"):
        weights = pack(tmp_path / (name + ".basalt"))
        proof = prepare_basalt_identity_receipt(weights, engine, runtime_version="0.11.0")
        cfg = BasaltConfig(engine, Path("python"), weights, name)
        route = SimpleNamespace(logical_model="basalt:" + name, native=cfg)
        routes.append((route, ready(cfg, "gemma4"), proof))

    def forbidden(*args, **kwargs):
        raise AssertionError("switch rehashed or reopened an artifact")

    monkeypatch.setattr("local_ai_hub.basalt_identity.verify_basalt_file", forbidden)
    monkeypatch.setattr("local_ai_hub.basalt_identity.read_basalt_pack_metadata", forbidden)
    monkeypatch.setattr(Path, "open", forbidden)
    for _ in range(3):
        for route, runtime, proof in routes:
            identity = observe_basalt_identity(route, runtime, proof)
            assert identity["model_digest"] == proof["pack"]["sha256"]
    monkeypatch.undo()
    routes[0][0].native.pack.write_bytes(b"replacement")
    assert observe_basalt_identity(*routes[0]) is None
    assert observe_basalt_identity(*routes[1]) is not None
