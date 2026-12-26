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


@pytest.mark.parametrize("existing_generation", [False, True])
def test_new_generated_target_never_overwrites_unowned_file(tmp_path, existing_generation):
    if existing_generation:
        assets.publish_generation(tmp_path, {"generated/old.md": b"old"}, capability_generation="one")
    target = tmp_path / "generated/new.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"operator content")
    with pytest.raises(ValueError, match="managed generation conflict: generated/new.md"):
        assets.publish_generation(tmp_path, {"generated/new.md": b"generated"}, capability_generation="two")
    assert target.read_bytes() == b"operator content"
    if existing_generation:
        assert (tmp_path / "generated/old.md").read_bytes() == b"old"


@pytest.mark.parametrize("retire", [False, True])
def test_exact_portable_snapshot_can_cross_generation_swap(tmp_path, retire):
    root = tmp_path / "install"
    portable = tmp_path / "portable"
    name = "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/references/tools.md"
    target = root / name
    shipped = portable / name
    shipped.parent.mkdir(parents=True)
    shipped.write_bytes(b"shipped portable snapshot")
    retained = "generated/keep.json"
    first = assets.publish_generation(
        root, {name: b"previous generated content", retained: b'{"keep":true}'}, capability_generation="one",
    )

    # A payload swap replaces the shipped plugin tree, while generated/ remains
    # in place with ownership hashes from the previous release.
    target.write_bytes(shipped.read_bytes())
    if retire:
        second = assets.publish_generation(
            root, {retained: b'{"keep":true}'}, capability_generation="two", portable_root=portable,
        )
        assert not target.exists()
    else:
        second = assets.publish_generation(
            root, {name: b"new generated content"}, capability_generation="two", portable_root=portable,
        )
        assert target.read_bytes() == b"new generated content"
    assert second["generation_id"] != first["generation_id"]
    assert assets.generation_matches(root, second["generation_id"])


def test_portable_baseline_never_blesses_a_user_edit(tmp_path):
    root = tmp_path / "install"
    portable = tmp_path / "portable"
    name = "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/references/tools.md"
    target = root / name
    shipped = portable / name
    shipped.parent.mkdir(parents=True)
    shipped.write_bytes(b"shipped portable snapshot")
    first = assets.publish_generation(root, {name: b"previous generated content"}, capability_generation="one")
    target.write_bytes(b"operator edit")

    with pytest.raises(ValueError, match="managed generation conflict"):
        assets.publish_generation(
            root, {name: b"new generated content"}, capability_generation="two", portable_root=portable,
        )

    assert target.read_bytes() == b"operator edit"
    assert assets.read_generation(root)["generation_id"] == first["generation_id"]


def test_payload_swap_ownership_guard_accepts_only_previous_or_exact_shipped_bytes(tmp_path):
    root = tmp_path / "install"
    incoming = tmp_path / "incoming"
    name = "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/references/tools.md"
    target = root / name
    shipped = incoming / name
    shipped.parent.mkdir(parents=True)
    shipped.write_bytes(b"portable update")
    assets.publish_generation(root, {name: b"generated previous"}, capability_generation="one")

    assets.validate_payload_replacement(root, incoming, {"plugins"}, incoming_verified=True)
    target.write_bytes(shipped.read_bytes())
    assets.validate_payload_replacement(root, incoming, {"plugins"}, incoming_verified=True)
    target.write_bytes(b"operator edit")
    with pytest.raises(ValueError, match="managed generation conflict"):
        assets.validate_payload_replacement(root, incoming, {"plugins"})


def test_payload_swap_requires_verified_source_for_portable_replacement(tmp_path):
    root = tmp_path / "install"
    incoming = tmp_path / "incoming"
    name = "plugins/codex/local-ai-hub/skills/local-ai-orchestrator/references/tools.md"
    target = root / name
    shipped = incoming / name
    shipped.parent.mkdir(parents=True)
    shipped.write_bytes(b"portable snapshot")
    target.parent.mkdir(parents=True)
    target.write_bytes(b"managed generation")
    assets.publish_generation(root, {name: b"managed generation"}, capability_generation="one")

    with pytest.raises(ValueError, match="managed generation conflict"):
        assets.validate_payload_replacement(root, incoming, {"plugins"})

    assert target.read_bytes() == b"managed generation"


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
