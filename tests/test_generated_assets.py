from __future__ import annotations

import json

import pytest

from local_ai_hub import generated_assets as assets


def test_generation_hashes_actual_bytes_and_retires_only_owned_files(tmp_path):
    unrelated = tmp_path / "settings.json"
    unrelated.write_text('{"user":true}')
    first = assets.publish_generation(tmp_path, {"generated/a.json": b'{"ready":true}',
                                                 "rules/old.md": b"old"}, capability_generation="one")
    assert assets.generation_matches(tmp_path, first["generation_id"])
    second = assets.publish_generation(tmp_path, {"generated/a.json": b'{"ready":false}'},
                                       capability_generation="two")
    assert second["generation_id"] != first["generation_id"]
    assert second["activation"] == "published_pending_provider_reload"
    assert not (tmp_path / "rules/old.md").exists()
    assert unrelated.read_text() == '{"user":true}'
    assert assets.generation_matches(tmp_path, second["generation_id"])
    (tmp_path / "generated/a.json").write_text("{}")
    assert not assets.generation_matches(tmp_path, second["generation_id"])


@pytest.mark.parametrize("fail_name", ["rules/b.md", assets.GENERATION_MANIFEST])
def test_publish_failure_restores_entire_old_generation(tmp_path, monkeypatch, fail_name):
    first = assets.publish_generation(tmp_path, {"rules/a.md": b"old-a", "rules/b.md": b"old-b"},
                                      capability_generation="one")
    replace = assets._replace_bytes
    failed = False

    def fail_once(path, content):
        nonlocal failed
        if not failed and path.relative_to(tmp_path).as_posix() == fail_name:
            failed = True
            raise OSError("injected publication failure")
        replace(path, content)

    monkeypatch.setattr(assets, "_replace_bytes", fail_once)
    with pytest.raises(OSError, match="injected"):
        assets.publish_generation(tmp_path, {"rules/a.md": b"new-a", "rules/b.md": b"new-b"},
                                  capability_generation="two")
    assert assets.generation_matches(tmp_path, first["generation_id"])
    assert (tmp_path / "rules/a.md").read_bytes() == b"old-a"


@pytest.mark.parametrize("retire", [False, True])
def test_user_modified_managed_file_is_preserved_as_conflict(tmp_path, retire):
    first = assets.publish_generation(tmp_path, {"rules/a.md": b"managed"}, capability_generation="one")
    (tmp_path / "rules/a.md").write_text("operator change")
    with pytest.raises(ValueError, match="conflict"):
        assets.publish_generation(tmp_path, {} if retire else {"rules/a.md": b"new"},
                                  capability_generation="two")
    assert (tmp_path / "rules/a.md").read_text() == "operator change"
    assert assets.read_generation(tmp_path)["generation_id"] == first["generation_id"]


def test_invalid_json_and_path_are_validated_before_any_mutation(tmp_path):
    for data in ({"rules/a.md": b"new", "bad.json": b"{"}, {"../outside.md": b"bad"}):
        with pytest.raises((ValueError, json.JSONDecodeError)):
            assets.publish_generation(tmp_path, data, capability_generation="one")
        assert not (tmp_path / "rules/a.md").exists()


def test_symlink_cannot_replace_external_file(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "installation"
    root.mkdir()
    try:
        (root / "rules").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symlink creation unavailable")
    with pytest.raises(ValueError, match="symbolic link"):
        assets.publish_generation(root, {"rules/a.md": b"bad"}, capability_generation="one")
    assert list(outside.iterdir()) == []
