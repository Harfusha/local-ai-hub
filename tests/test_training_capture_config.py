from __future__ import annotations

import pytest

from local_ai_hub.config import ConfigError, load_config


def _load_training_capture(tmp_path, body: str):
    config_file = tmp_path / "training-capture.toml"
    config_file.write_text(
        '[local_ai_hub]\nconfig_schema_version = 1\n' + body,
        encoding="utf-8",
    )
    return load_config(
        config_file,
        probe_hardware=False,
        include_capability_evidence=False,
        include_runtime_overrides=False,
    )


def test_per_task_teacher_routes_accept_supported_roles_and_keep_global_route(tmp_path):
    config = _load_training_capture(
        tmp_path,
        '[training_capture]\n'
        'enabled = false\n'
        '[training_capture.teacher]\n'
        'enabled = true\n'
        'model = "legacy-teacher"\n'
        'revision = "legacy-r1"\n'
        '[training_capture.teacher.by_task.decision]\n'
        'model = "decision-teacher"\n'
        'revision = "decision-r2"\n'
        '[training_capture.teacher.by_task.embedding]\n'
        'model = "embedding-teacher"\n'
        'revision = "embedding-r3"\n'
        '[training_capture.teacher.by_task.preprocessing]\n'
        'model = "preprocess-teacher"\n'
        'revision = "preprocess-r4"\n',
    )

    teacher = config["training_capture"]["teacher"]
    assert teacher["model"] == "legacy-teacher"
    assert teacher["revision"] == "legacy-r1"
    assert teacher["by_task"] == {
        "decision": {"model": "decision-teacher", "revision": "decision-r2"},
        "embedding": {"model": "embedding-teacher", "revision": "embedding-r3"},
        "preprocessing": {"model": "preprocess-teacher", "revision": "preprocess-r4"},
    }


def test_legacy_global_teacher_route_remains_valid_without_by_task(tmp_path):
    config = _load_training_capture(
        tmp_path,
        '[training_capture.teacher]\n'
        'enabled = true\n'
        'model = "legacy-teacher"\n'
        'revision = "legacy-r1"\n',
    )

    assert config["training_capture"]["teacher"] == {
        "enabled": True,
        "model": "legacy-teacher",
        "revision": "legacy-r1",
    }


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ('[training_capture.teacher]\nenabled = true\n', "requires a pinned global or per-task route"),
        ('[training_capture.teacher]\nenabled = "yes"\nmodel = "m"\nrevision = "r"\n',
         "teacher.enabled must be a boolean"),
        ('[training_capture]\nteacher = "not-a-table"\n', "teacher must be a TOML table"),
        ('[training_capture.teacher.by_task]\n', "by_task must be a non-empty TOML table"),
        ('[training_capture.teacher]\nby_task = "decision"\n', "by_task must be a non-empty TOML table"),
        (
            '[training_capture.teacher.by_task.unknown]\nmodel = "m"\nrevision = "r"\n',
            "supports only decision, embedding, and preprocessing",
        ),
        (
            '[training_capture.teacher.by_task.decision]\nmodel = "m"\nrevision = "r"\nextra = true\n',
            "contain exactly model and revision",
        ),
        (
            '[training_capture.teacher.by_task.decision]\nmodel = "m"\n',
            "contain exactly model and revision",
        ),
        (
            '[training_capture.teacher.by_task.decision]\nmodel = " "\nrevision = "r"\n',
            "must be nonblank strings",
        ),
        (
            '[training_capture.teacher.by_task.decision]\nmodel = 7\nrevision = "r"\n',
            "must be nonblank strings",
        ),
        (
            '[training_capture.teacher.by_task.decision]\nmodel = "m"\nrevision = ""\n',
            "must be nonblank strings",
        ),
        (
            '[training_capture.teacher.by_task]\ndecision = "m"\n',
            "must contain exactly model and revision",
        ),
    ],
)
def test_malformed_per_task_teacher_routes_are_rejected(tmp_path, body, message):
    with pytest.raises(ConfigError, match=message):
        _load_training_capture(tmp_path, body)


def test_training_capture_default_remains_disabled_without_teacher_routes():
    config = load_config(
        probe_hardware=False,
        include_capability_evidence=False,
        include_runtime_overrides=False,
    )

    assert config["training_capture"]["enabled"] is False
    assert "teacher" not in config["training_capture"]
