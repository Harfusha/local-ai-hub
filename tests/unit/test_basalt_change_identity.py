import hashlib
import os
import time

import pytest

from local_ai_hub import basalt_provision
from local_ai_hub.basalt_identity import valid_basalt_file_receipt, verify_basalt_file


def test_qualification_reuses_unchanged_renderer_and_rehashes_only_replacement(tmp_path, monkeypatch):
    from pathlib import Path

    from local_ai_hub import basalt_identity as identity
    from test_basalt_identity import pack

    weights = pack(tmp_path / "model.basalt", protocol="qwen4", template=False)
    engine = tmp_path / "bin" / "basalt.exe"
    engine.parent.mkdir()
    engine.write_bytes(b"engine")
    for name in identity._QWEN4_ENCODER_FILES:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    first = identity.prepare_basalt_identity_receipt(weights, engine, runtime_version="0.11.0")
    calls = []
    original = identity.verify_basalt_file

    def observed(path, **kwargs):
        calls.append(Path(path))
        return original(path, **kwargs)

    monkeypatch.setattr(identity, "verify_basalt_file", observed)
    kwargs = {"runtime_version": "0.11.0", "pack_receipt": first["pack"],
              "engine_receipt": first["engine"], "renderer_receipts": first["renderer"]}
    second = identity.prepare_basalt_identity_receipt(weights, engine, **kwargs)
    assert second == first and not calls
    changed = tmp_path / identity._QWEN4_ENCODER_FILES[0]
    changed.write_bytes(b"replacement encoder")
    third = identity.prepare_basalt_identity_receipt(weights, engine, **kwargs)
    assert calls == [changed]
    assert third["template_digest"] != first["template_digest"]


def test_same_size_rewrite_with_restored_mtime_invalidates_receipt(tmp_path):
    pack = tmp_path / "pack.bin"
    pack.write_bytes(b"first-data")
    stat = pack.stat()
    receipt = verify_basalt_file(pack, expected_sha256=hashlib.sha256(b"first-data").hexdigest())
    assert valid_basalt_file_receipt(pack, receipt)
    time.sleep(0.02)
    pack.write_bytes(b"other-data")
    os.utime(pack, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    assert pack.stat().st_size == stat.st_size
    assert pack.stat().st_mtime_ns == stat.st_mtime_ns
    assert not valid_basalt_file_receipt(pack, receipt)


def test_provision_reuses_exact_receipt_and_rehashes_replaced_artifact_once(tmp_path, monkeypatch):
    pack = tmp_path / "pack.bin"
    pack.write_bytes(b"first-data")
    asset = {"size_bytes": 10, "sha256": hashlib.sha256(b"first-data").hexdigest()}
    calls = []

    def observed(*args, **kwargs):
        calls.append(True)
        return verify_basalt_file(*args, **kwargs)

    monkeypatch.setattr(basalt_provision, "verify_basalt_file", observed)

    def provision(receipt):
        return basalt_provision._verified_artifact(pack, asset, receipt, allow_download=False, reserve=0)

    receipt = provision(None)
    legacy = {**receipt, "file_identity": {
        key: value for key, value in receipt["file_identity"].items() if key != "change_ns"
    }}
    receipt = provision(legacy)
    assert "change_ns" in receipt["file_identity"]
    for _ in range(5):
        assert provision(receipt) == receipt
    assert len(calls) == 2  # initial verification plus explicit legacy requalification
    time.sleep(0.02)
    pack.write_bytes(b"other-data")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        provision(receipt)
    assert len(calls) == 3
