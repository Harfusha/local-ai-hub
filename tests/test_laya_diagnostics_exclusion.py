"""A prior opt-in applies only to the archive that requested it."""
import json

import pyzipper
import pytest

from local_ai_hub import diagnostics_export


@pytest.mark.parametrize("installed", [False, True], ids=["checkout", "installed"])
def test_ordinary_export_excludes_staged_laya_member(tmp_path, monkeypatch, installed):
    state = tmp_path / "state"
    state.mkdir()
    hub = tmp_path / "hub"
    package = hub / ("package" if installed else "src/local_ai_hub")
    package.mkdir(parents=True)
    if installed:
        monkeypatch.setattr(diagnostics_export, "__file__", str(package / "diagnostics_export.py"))

    marker = b"PRIVATE_SYNTHETIC_LAYA_STAGED_4121"
    payload = b'{"state":"' + marker + b'","questions":{},"expected":{}}\n'
    member = "laya/candidates.train.jsonl"
    with diagnostics_export.create_diagnostics_archive(
        state, source_root=hub, temp_dir=tmp_path, laya_candidate_payload=payload,
    ) as explicit:
        with pyzipper.AESZipFile(explicit.path) as archive:
            archive.setpassword(explicit.password.encode("ascii"))
            staged = archive.read(member)
            assert staged == payload

    for root in (state, package):
        private = root / "staging" / member
        private.parent.mkdir(parents=True)
        private.write_bytes(staged)
        private.with_name("activity.jsonl").write_bytes(b'{"public":true}\n')
        unrelated = root / "other" / "candidates.train.jsonl"
        unrelated.parent.mkdir()
        unrelated.write_bytes(b'{"public":true}\n')

    with diagnostics_export.create_diagnostics_archive(
        state, source_root=hub, temp_dir=tmp_path,
    ) as ordinary:
        with pyzipper.AESZipFile(ordinary.path) as archive:
            archive.setpassword(ordinary.password.encode("ascii"))
            names = archive.namelist()
            report = json.loads(archive.read("laya/report.json"))
            assert report["candidate_text_export"]["status"] == "omitted"
            assert member not in names
            assert [name for name in names if marker in archive.read(name)] == []
            for prefix in ("state", "hub/package" if installed else "hub/src/local_ai_hub"):
                assert f"{prefix}/staging/{member}" not in names
                assert f"{prefix}/staging/laya/activity.jsonl" in names
                assert f"{prefix}/other/candidates.train.jsonl" in names
