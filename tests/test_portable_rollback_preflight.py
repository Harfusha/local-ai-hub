from pathlib import Path

import pytest

from local_ai_hub import selected_pack_installer as install
from test_selected_pack_installer import _actual, _fake_profile, _pack


def staged(tmp_path, monkeypatch):
    pack = _pack(monkeypatch)
    _, files = _fake_profile()
    sources = {}
    for name, blob in files.items():
        path = tmp_path / "source" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
        kind = "runtime" if name == "llama-server.exe" else "model"
        sources[f"{kind}:{name}"] = str(path)
    models, runtime = tmp_path / "models", tmp_path / "runtime"
    receipt = install.stage_portable_stock_pack(
        pack.manifest_bytes, expected_sha256=pack.manifest_sha256, profile_id=pack.profile_id,
        actual_capability=_actual(), source_locations=sources,
        model_root=str(models), runtime_root=str(runtime),
    )
    return receipt, dict(model_root=str(models), runtime_root=str(runtime))


def test_changed_later_member_preserves_all_earlier_links(tmp_path, monkeypatch):
    receipt, roots = staged(tmp_path, monkeypatch)
    last = Path(receipt.members[-1].destination)
    last.unlink()
    last.write_bytes(b"changed")
    with pytest.raises(install.PortablePackError, match="portable_rollback_member_changed"):
        install.rollback_portable_stage(receipt, **roots, owner_idle=lambda: True)
    assert all(Path(row.destination).exists() for row in receipt.members)
    assert last.read_bytes() == b"changed"


def test_owner_becoming_busy_during_preflight_preserves_links(tmp_path, monkeypatch):
    receipt, roots = staged(tmp_path, monkeypatch)
    states = iter([True, False])
    with pytest.raises(install.PortablePackError, match="portable_rollback_owner_not_idle"):
        install.rollback_portable_stage(receipt, **roots, owner_idle=lambda: next(states))
    assert all(Path(row.destination).exists() for row in receipt.members)
