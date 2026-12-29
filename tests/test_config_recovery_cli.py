from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _startup(config: Path) -> subprocess.CompletedProcess:
    # Exercise the real startup configuration loader without starting services.
    return subprocess.run(
        [sys.executable, "-c", "import sys; from local_ai_hub.config import load_config; "
         "load_config(sys.argv[1], probe_hardware=False, include_capability_evidence=False)", str(config)],
        cwd=ROOT, capture_output=True, text=True, timeout=15,
    )


def _recover(config: Path, *args: str) -> tuple[int, dict]:
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "recover_config.py"), "--config", str(config), *args],
        cwd=ROOT, capture_output=True, text=True, timeout=15,
    )
    return result.returncode, json.loads(result.stdout)


@pytest.mark.parametrize("broken", [b"[hardware\n", b"\xff\xfe\x00", b"[local_ai_hub]\nconfig_schema_version=999\n"])
def test_offline_recovery_requires_exact_revision_and_valid_base(tmp_path: Path, broken: bytes):
    config = tmp_path / "config.toml"
    base = b'[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="balanced"\n'
    config.write_bytes(base)
    override = tmp_path / "config.runtime.toml"
    override.write_bytes(broken)
    assert _startup(config).returncode != 0

    code, state = _recover(config, "inspect")
    assert code == 0 and state["recovery_required"] is True
    assert state["revision"] == hashlib.sha256(broken).hexdigest()
    code, rejected = _recover(config, "reset", "--expected-revision", "0" * 64)
    assert code == 2 and rejected["error_type"] == "RuntimeOverrideConflict"
    assert override.read_bytes() == broken and not list(tmp_path.glob("*.bak"))

    code, reset = _recover(config, "reset", "--expected-revision", state["revision"])
    assert code == 0 and reset["reset"] is True
    assert Path(reset["backup"]).read_bytes() == broken
    assert not override.exists() and config.read_bytes() == base
    assert _startup(config).returncode == 0


def test_recovery_refuses_valid_override_and_invalid_base(tmp_path: Path):
    config = tmp_path / "config.toml"
    config.write_text('[local_ai_hub]\nconfig_schema_version=1\n', encoding="utf-8")
    override = tmp_path / "config.runtime.toml"
    valid = b'[local_ai_hub]\nconfig_schema_version=1\n[hardware]\nprofile="low"\n'
    override.write_bytes(valid)
    revision = hashlib.sha256(valid).hexdigest()
    code, state = _recover(config, "inspect")
    assert code == 0 and state["recovery_required"] is False
    assert _recover(config, "reset", "--expected-revision", revision)[0] == 2
    assert override.read_bytes() == valid
    config.write_bytes(b"[bad\n")
    assert _recover(config, "reset", "--expected-revision", revision)[0] == 2
    assert override.read_bytes() == valid and not list(tmp_path.glob("*.bak"))
