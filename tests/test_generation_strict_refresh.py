from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import threading
from types import SimpleNamespace

import pytest

from local_ai_hub import generated_assets as assets
from local_ai_hub.install_identity import INSTALL_MANIFEST_NAME

A = "generated/agent-policy.md"
B = "skills/local-ai-orchestrator/SKILL.md"
R = "skills/local-ai-orchestrator/references/tools.md"
P = "plugins/codex/local-ai-hub/capability-generation.json"
FILES = {A: b"old-a", B: b"old-b", R: b"old-r", P: b"{}"}
INSTALL_ID = "synthetic-install"


def install(root):
    root.mkdir(exist_ok=True)
    (root / INSTALL_MANIFEST_NAME).write_text(json.dumps({
        "schema_version": 1, "product": "local-ai-hub",
        "install_root": str(root.resolve()), "install_id": INSTALL_ID,
        "managed_paths": ["generated", "skills", "plugins"],
    }))
    return assets.publish_generation(root, FILES, capability_generation="one")["generation_id"]


def refresh(root, generation, files, **kwargs):
    return assets.publish_generation(
        root, files, capability_generation=kwargs.pop("capability_generation", "two"),
        expected_install_id=kwargs.pop("expected_install_id", INSTALL_ID),
        expected_generation_id=generation, **kwargs,
    )


def snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in root.rglob("*") if p.is_file() and not p.is_symlink()}


def refusal(code):
    return pytest.raises(assets.GenerationRefreshError, match=f"^{code}$")


def test_read_only_preflight_and_noop_refresh(tmp_path, monkeypatch):
    first = install(tmp_path)
    before = snapshot(tmp_path)
    calls = []
    real_replace = assets._replace_bytes
    monkeypatch.setattr(assets, "_replace_bytes", lambda p, b: (calls.append(p), real_replace(p, b)))
    assert assets.preflight_generation_refresh(tmp_path, expected_install_id=INSTALL_ID,
                                              expected_generation_id=first) == {
        "status": "owned_generation_verified", "generation_id": first, "capability_generation": "one",
    }
    assert snapshot(tmp_path) == before
    result = refresh(tmp_path, first, FILES, capability_generation="one")
    assert result["generation_id"] == first and not calls
    assert snapshot(tmp_path) == before


def test_strict_success_manifest_last_and_retirement(tmp_path, monkeypatch):
    first = install(tmp_path)
    custom = tmp_path / "skills/custom/SKILL.md"
    custom.parent.mkdir()
    custom.write_bytes(b"human")
    changed = {A: b"new-a", B: b"new-b", P: b'{"new":1}', "generated/new.md": b"new"}
    calls = []
    replace = assets._replace_bytes
    def track(path, content):
        calls.append(path.relative_to(tmp_path).as_posix())
        if path.name == "capability-generation.json" and path.parent.name == "generated":
            assert not (tmp_path / R).exists()
            assert all((tmp_path / name).read_bytes() == value for name, value in changed.items())
        replace(path, content)
    monkeypatch.setattr(assets, "_replace_bytes", track)
    result = refresh(tmp_path, first, changed)
    assert calls[-2:] == [P, assets.GENERATION_MANIFEST]
    assert result["activation"] == "published_pending_provider_reload"
    assert custom.read_bytes() == b"human" and not (tmp_path / R).exists()
    assert assets.generation_matches(tmp_path, result["generation_id"])


@pytest.mark.parametrize("name", ["skills/new/SKILL.md", "plugins/codex/local-ai-hub/references/custom.md",
                                   "generated/new.md"])
@pytest.mark.parametrize("equal", [False, True])
def test_unowned_destination_never_adopted(tmp_path, name, equal):
    first = install(tmp_path)
    target = tmp_path / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"candidate" if equal else b"human")
    before = snapshot(tmp_path)
    with refusal("generation_unowned_target"):
        refresh(tmp_path, first, {**FILES, A: b"new", name: b"candidate"})
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("kind", ["edited", "missing", "same_as_new", "hardlink"])
@pytest.mark.parametrize("retire", [False, True])
def test_every_prior_owned_byte_is_required(tmp_path, kind, retire):
    first = install(tmp_path)
    target = tmp_path / B
    if kind == "edited":
        target.write_bytes(b"human edit")
    elif kind == "missing":
        target.unlink()
    elif kind == "same_as_new":
        target.write_bytes(b"new")
    else:
        import os
        os.link(target, tmp_path / "external-hardlink")
    before = snapshot(tmp_path)
    new = {**FILES, B: b"new"}
    if retire:
        new.pop(B)
    with refusal("generation_invalid_target" if kind == "hardlink" else "generation_owned_bytes_changed"):
        refresh(tmp_path, first, new)
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("kind", ["root_parent", "target_parent", "manifest", "generated_parent"])
def test_linked_path_rejected_before_publication(tmp_path, kind):
    inside = tmp_path / "inside"
    first = install(inside)
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "sentinel").write_bytes(b"human")
    target = inside
    if kind == "root_parent":
        alias = tmp_path / "alias"
        alias.symlink_to(tmp_path, target_is_directory=True)
        target = alias / "inside"
    elif kind == "target_parent":
        (inside / "skills" / "new").symlink_to(outside, target_is_directory=True)
    elif kind == "manifest":
        p = inside / assets.GENERATION_MANIFEST
        p.rename(outside / "generation.json")
        p.symlink_to(outside / "generation.json")
    else:
        p = inside / "generated"
        p.rename(outside / "generated")
        p.symlink_to(outside / "generated", target_is_directory=True)
    before_out = snapshot(outside)
    error = "generation_install_unverified" if kind == "root_parent" else "generation_linked_target"
    with refusal(error):
        refresh(target, first, {**FILES, "skills/new/SKILL.md": b"generated"})
    assert snapshot(outside) == before_out


@pytest.mark.parametrize("kind", ["identity", "duplicate", "bool_version", "bad_hash", "bad_activation"])
def test_invalid_manifest_is_not_a_blank_ownership_list(tmp_path, kind):
    first = install(tmp_path)
    p = tmp_path / assets.GENERATION_MANIFEST
    doc = json.loads(p.read_bytes())
    if kind == "identity":
        doc["generation_id"] = "0"*64
    elif kind == "bool_version":
        doc["schema_version"] = True
    elif kind == "bad_hash":
        doc["files"][A] = "not-a-digest"
    elif kind == "bad_activation":
        doc["activation"] = "already_active"
    raw = json.dumps(doc).encode()
    if kind == "duplicate":
        raw = raw[:-1] + b', "schema_version": 1}'
    p.write_bytes(raw)
    before = snapshot(tmp_path)
    with refusal("generation_manifest_invalid"):
        refresh(tmp_path, first, {**FILES, A:b"new"})
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("name", ["config.toml", "generated//new.md", "generated/../outside",
                                   "generated/Capability-Generation.lock", "generated/Recovery/file",
                                   "skills/CON.md", "skills/x:stream.md", "generated/a/../b",
                                   "generated/agent-policy.MD"])
def test_noncanonical_or_conflicting_paths_refused(tmp_path, name):
    first = install(tmp_path)
    before = snapshot(tmp_path)
    with refusal("generation_refresh_invalid"):
        refresh(tmp_path, first, {**FILES, name:b"new"})
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("name", [B, P, assets.GENERATION_MANIFEST])
def test_failure_restores_exact_prior_manifest_and_bytes(tmp_path, monkeypatch, name):
    first = install(tmp_path)
    before = snapshot(tmp_path)
    replace = assets._replace_bytes
    failed = False
    def fail_once(path, content):
        nonlocal failed
        if not failed and path.relative_to(tmp_path).as_posix() == name:
            failed = True
            raise OSError("synthetic I/O failure")
        replace(path,content)
    monkeypatch.setattr(assets, "_replace_bytes", fail_once)
    with pytest.raises(OSError, match="synthetic I/O failure"):
        refresh(tmp_path, first, {A:b"new-a", B:b"new-b", P:b'{"new":1}', "generated/new.md":b"new"})
    assert failed and snapshot(tmp_path) == before
    assert assets.generation_matches(tmp_path,first)


def test_late_foreign_edit_is_not_overwritten_or_rolled_back(tmp_path, monkeypatch):
    first = install(tmp_path)
    replace = assets._replace_bytes
    changed = False
    def mutate_after_first(path, content):
        nonlocal changed
        replace(path, content)
        if path == tmp_path / A and not changed:
            changed = True
            (tmp_path / B).write_bytes(b"human late edit")
    monkeypatch.setattr(assets, "_replace_bytes", mutate_after_first)
    with refusal("generation_changed"):
        refresh(tmp_path, first, {**FILES,A:b"new-a",B:b"new-b"})
    assert (tmp_path / A).read_bytes() == FILES[A]
    assert (tmp_path / B).read_bytes() == b"human late edit"
    assert assets.read_generation(tmp_path)["generation_id"] == first


@pytest.mark.parametrize("foreign", [b"human late create", b"candidate"])
def test_new_path_race_is_atomic_no_clobber_even_for_equal_bytes(tmp_path, monkeypatch, foreign):
    first = install(tmp_path)
    name = "generated/new.md"
    prior = snapshot(tmp_path)
    link = assets.os.link
    raced = False
    def race(source, target, *args, **kwargs):
        nonlocal raced
        assert target == tmp_path / name
        assert not target.exists()
        target.write_bytes(foreign)
        raced = True
        return link(source, target, *args, **kwargs)
    monkeypatch.setattr(assets.os, "link", race)
    with pytest.raises(FileExistsError):
        refresh(tmp_path, first, {**FILES, A:b"new-a", name:b"candidate"})
    assert raced and snapshot(tmp_path) == {**prior, name:foreign}
    assert assets.generation_matches(tmp_path, first)


def test_no_clobber_unavailable_never_falls_back_to_replace(tmp_path, monkeypatch):
    first = install(tmp_path)
    prior = snapshot(tmp_path)
    def unavailable(*_args, **_kwargs):
        raise OSError("no hardlink support")
    monkeypatch.setattr(assets.os, "link", unavailable)
    with pytest.raises(OSError, match="no hardlink support"):
        refresh(tmp_path, first, {**FILES, A:b"new-a", "generated/new.md":b"new"})
    assert snapshot(tmp_path) == prior


def test_two_cooperating_writers_can_publish_only_one_expected_generation(tmp_path):
    first = install(tmp_path)
    barrier = threading.Barrier(2)
    def attempt(marker):
        barrier.wait()
        try:
            return refresh(tmp_path, first, {**FILES, A:marker})
        except assets.GenerationRefreshError as exc:
            return exc.code
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(attempt,(b"candidate-a",b"candidate-b")))
    assert result.count("generation_changed") == 1
    winner = next(x for x in result if isinstance(x,dict))
    assert assets.generation_matches(tmp_path,winner["generation_id"])


def test_unverified_install_and_prospective_generation_mismatch(tmp_path):
    first = install(tmp_path)
    before = snapshot(tmp_path)
    with refusal("generation_install_changed"):
        refresh(tmp_path, first, FILES, expected_install_id="different")
    with refusal("generation_changed"):
        refresh(tmp_path, "1"*64, FILES)
    with refusal("generation_refresh_invalid"):
        refresh(tmp_path, first, FILES, portable_assets={})
    assert snapshot(tmp_path) == before


def test_config_receipts_are_bound_to_actual_saved_revision_not_live_render(tmp_path, monkeypatch):
    from local_ai_hub import http_server
    from local_ai_hub.http_admin import HTTPAdminMixin
    # Actual persistence under the runtime override lock, no running server.
    app = SimpleNamespace(config={"_config_path":str(tmp_path/"config.toml"),
                                  "local_ai_hub":{"config_schema_version":1},"features":{"tasks":True}},
                          telemetry=SimpleNamespace(mode="minimal"),
                          debug_traces=SimpleNamespace(enabled=False))
    monkeypatch.setattr(http_server,"APP",app)
    responses = []
    handler = HTTPAdminMixin()
    handler._send = lambda code,payload:responses.append((code,payload))
    revision = hashlib.sha256(b"").hexdigest()
    def dispatch(payload, expected_status, receipt_status=None):
        handler._handle_post_config_update(payload)
        code, result = responses[-1]
        assert code == expected_status
        if receipt_status is None:
            assert "agent_assets" not in result
        else:
            assert result["agent_assets"] == {
                "status":receipt_status, "settings_revision":result["revision"], "published":False}
            assert result["revision"] == http_server.runtime_override_revision(app.config["_config_path"])
        return result
    one = dispatch({"settings":{"features.tasks":False},"expected_revision":revision},200,
                   "pending_restart_and_refresh")
    assert one["restart_required"] is True and app.config["features"]["tasks"] is True
    two = dispatch({"settings":{"telemetry.mode":"minimal"},"expected_revision":one["revision"]},200,
                   "not_required_for_this_update")
    assert two["applied_live"] is True and not two["restart_required"]
    dispatch({"action":"reset","expected_revision":one["revision"]},409)
    reset = dispatch({"action":"reset","expected_revision":two["revision"]},200,"pending_restart_and_refresh")
    assert reset["restart_required"] is True and reset["revision"] == revision
