from __future__ import annotations

import hashlib

from local_ai_hub import host_identity


def test_host_fingerprint_is_namespaced_hash_not_machine_id(monkeypatch):
    monkeypatch.setattr(host_identity, "_read_machine_id", lambda: "a" * 32)

    fingerprint = host_identity.host_fingerprint()

    assert fingerprint == hashlib.sha256(b"local-ai-hub:host-identity:v1\0" + b"a" * 32).hexdigest()
    assert "a" * 32 not in fingerprint


def test_host_fingerprint_fails_closed_without_os_identity(monkeypatch):
    monkeypatch.setattr(host_identity, "_read_machine_id", lambda: "")

    assert host_identity.host_fingerprint() == ""


def test_linux_machine_id_requires_complete_nonzero_value(monkeypatch, tmp_path):
    machine_id = tmp_path / "machine-id"
    monkeypatch.setattr(host_identity.platform, "system", lambda: "Linux")
    monkeypatch.setattr(host_identity, "Path", lambda _path: machine_id)

    machine_id.write_text("A" * 32, encoding="ascii")
    assert host_identity._read_machine_id() == "a" * 32
    machine_id.write_text("a" * 31, encoding="ascii")
    assert host_identity._read_machine_id() == ""
    machine_id.write_text("0" * 32, encoding="ascii")
    assert host_identity._read_machine_id() == ""


def test_uuid_normalization_rejects_incomplete_values():
    assert host_identity._normalize_uuid("{00112233-4455-6677-8899-aabbccddeeff}") == "00112233445566778899aabbccddeeff"
    assert host_identity._normalize_uuid("not-a-machine-id") == ""
    assert host_identity._normalize_uuid("00000000-0000-0000-0000-000000000000") == ""


def test_darwin_identity_rejects_truncated_ioreg_output(monkeypatch):
    from types import SimpleNamespace

    calls = []

    def truncated_ioreg(argv, **kwargs):
        calls.append((argv, kwargs["max_output_bytes"], kwargs["timeout"]))
        return SimpleNamespace(
            returncode=0,
            stdout='"IOPlatformUUID" = "00112233-4455-6677-8899-aabbccddeeff"',
            stderr="",
            stdout_truncated=True,
            stderr_truncated=False,
        )

    monkeypatch.setattr(host_identity.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(host_identity, "run_hidden", truncated_ioreg)

    assert host_identity._read_machine_id() == ""
    assert calls == [(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], 8_000, 2)]
