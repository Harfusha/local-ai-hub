from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pyzipper
import pytest

from local_ai_hub import diagnostics_export
from local_ai_hub.diagnostics_export import _sanitize_laya_snapshot, create_diagnostics_archive


def test_inventory_skips_windows_reparse_points(tmp_path, monkeypatch):
    root = tmp_path / "hub"
    (root / "src" / "local_ai_hub").mkdir(parents=True)
    visible = root / "docs" / "visible.md"
    visible.parent.mkdir()
    visible.write_text("public", encoding="utf-8")
    linked = root / "docs" / "junction"
    linked.mkdir()
    (linked / "private.md").write_text("private", encoding="utf-8")
    state = tmp_path / "state"
    state.mkdir()
    state_link = state / "junction"
    state_link.mkdir()
    (state_link / "private.log").write_text("private", encoding="utf-8")
    original_lstat = Path.lstat

    def lstat(path, *args, **kwargs):
        result = original_lstat(path, *args, **kwargs)
        if path in {linked, state_link}:
            return SimpleNamespace(st_mode=result.st_mode, st_file_attributes=0x400)
        return result

    monkeypatch.setattr(Path, "lstat", lstat)
    _, sources = diagnostics_export._source_files(root)
    assert [name for _, name in sources] == ["hub/docs/visible.md"]
    assert diagnostics_export._state_inventory(state) == ([], [])


def test_candidate_aggregate_does_not_export_arbitrary_labels(tmp_path):
    database = tmp_path / "candidates.sqlite"
    with closing(sqlite3.connect(database)) as con:
        con.execute("CREATE TABLE laya_candidates(status TEXT, candidate_json TEXT)")
        con.executemany("INSERT INTO laya_candidates VALUES (?, ?)", [
            ("private status text", json.dumps({"category": "private category text", "language": "private language text"})),
            ("verified", json.dumps({"category": "model_route", "language": "cs"})),
            ("pending", "[]"),
        ])
        con.commit()
    report = diagnostics_export._laya_candidate_metadata(database)
    assert report["candidate_status_counts"] == {"unknown": 1, "verified": 1, "pending": 1}
    assert report["category_counts"] == {"unknown": 1, "model_route": 1}
    assert report["language_counts"] == {"unknown": 1, "cs": 1}
    assert "private" not in json.dumps(report)


def _database(path, rows: list[tuple[str, str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute("CREATE TABLE diagnostics (project_root TEXT, payload TEXT)")
        connection.executemany("INSERT INTO diagnostics VALUES (?, ?)", rows)
        connection.commit()
    finally:
        connection.close()


def test_source_export_excludes_private_keys_and_local_credentials(tmp_path):
    root = tmp_path / "hub"
    _source_tree(root)
    state = tmp_path / "state"
    state.mkdir()
    (root / "docs" / "credentials.json").write_text('{"token":"private"}', encoding="utf-8")
    (root / "docs" / ".env.json").write_text("TOKEN=private", encoding="utf-8")
    header = b"-----BEGIN " + b"OPENSSH PRIVATE KEY-----\n"
    (root / "docs" / "notes.txt").write_bytes(b"x" * (diagnostics_export._COPY_CHUNK_SIZE - 8) + header + b"key data")
    with create_diagnostics_archive(state, source_root=root, temp_dir=tmp_path) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            names = set(archive.namelist())
            assert "hub/src/local_ai_hub/app.py" in names
            assert not names.intersection({"hub/docs/credentials.json", "hub/docs/.env.json", "hub/docs/notes.txt"})
            assert json.loads(archive.read("manifest.json"))["private_source_files_excluded"] == 3


def test_source_export_excludes_runtime_configuration(tmp_path):
    root = tmp_path / "hub"
    _source_tree(root)
    state = tmp_path / "state"
    state.mkdir()
    (root / "config.runtime.toml").write_text('api_key = "private-runtime"', encoding="utf-8")
    (root / "docs" / "config.local.toml").write_text('password = "private-local"', encoding="utf-8")
    with create_diagnostics_archive(state, source_root=root, temp_dir=tmp_path) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            names = set(archive.namelist())
            assert "hub/src/local_ai_hub/app.py" in names
            assert not names.intersection({"hub/config.runtime.toml", "hub/docs/config.local.toml"})
            assert json.loads(archive.read("manifest.json"))["private_source_files_excluded"] == 2


@pytest.mark.parametrize("outside", [False, True])
def test_opened_source_rejects_replaced_path(tmp_path, monkeypatch, outside):
    root = tmp_path / "hub"
    root.mkdir()
    expected = root / "app.py"
    expected.write_bytes(b"public")
    replacement = (tmp_path if outside else root) / "private.txt"
    replacement.write_bytes(b"private")
    original_open = Path.open
    opened = []

    def swapped_open(path, *args, **kwargs):
        handle = original_open(replacement if path == expected else path, *args, **kwargs)
        opened.append(handle)
        return handle

    monkeypatch.setattr(Path, "open", swapped_open)
    with pytest.raises(ValueError, match="opened diagnostics source escapes approved root"):
        diagnostics_export._open_approved_source(expected, root)
    assert opened and all(handle.closed for handle in opened)


def test_source_export_rechecks_private_keys_during_copy(tmp_path, monkeypatch):
    root = tmp_path / "hub"
    _source_tree(root)
    state = tmp_path / "state"
    state.mkdir()
    header = b"-----BEGIN " + b"PRIVATE KEY-----\n"

    def changed_after_check(path, **kwargs):
        if path.name == "app.py":
            path.write_bytes(header + b"private material")
        return False

    monkeypatch.setattr(diagnostics_export, "_source_contains_private_key", changed_after_check)
    with pytest.raises(ValueError, match="private key appeared"):
        create_diagnostics_archive(state, source_root=root, temp_dir=tmp_path)
    assert not list(tmp_path.glob("*.zip"))


def _source_tree(root):
    (root / "src" / "local_ai_hub").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "docs").mkdir()
    (root / "src" / "local_ai_hub" / "app.py").write_text("hub source", encoding="utf-8")
    (root / "tests" / "test_app.py").write_text("hub test", encoding="utf-8")
    (root / "docs" / "INSTALL_PROMPT.md").write_text("hub prompt", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\nname='local-ai-hub'", encoding="utf-8")
    (root / "other-project").mkdir()
    (root / "other-project" / "private.py").write_text("other project", encoding="utf-8")
    (root / "models").mkdir()
    (root / "models" / "weights.gguf").write_bytes(b"model weights")
    (root / ".env").write_text("API_TOKEN=do-not-copy", encoding="utf-8")


def test_diagnostics_snapshot_removes_new_laya_candidate_receipt_tables(tmp_path):
    database = tmp_path / "agent_state.sqlite"
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE TABLE laya_candidate_consent_receipts (candidate_id TEXT, receipt_id TEXT)"
    )
    connection.execute(
        "INSERT INTO laya_candidate_consent_receipts VALUES ('candidate-1', 'private-receipt')"
    )
    connection.commit()
    connection.close()

    result = _sanitize_laya_snapshot(database, redact_candidates=True, redact_traces=False)

    assert result["candidate_tables"] == 1
    connection = sqlite3.connect(database)
    try:
        assert connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='laya_candidate_consent_receipts'"
        ).fetchone() is None
    finally:
        connection.close()


def test_support_archive_streams_global_state_source_and_redacted_config(tmp_path):
    state_dir = tmp_path / "state"
    _database(state_dir / "telemetry.sqlite3", [("project-a", "event-a"), ("project-b", "event-b")])
    _database(state_dir / "agent_state.sqlite3", [("project-a", "task and memory state")])
    _database(state_dir / "projects" / "project-b" / "rag.sqlite3", [("project-b", "retrieval state")])
    (state_dir / "logs" / "service").mkdir(parents=True)
    (state_dir / "logs" / "service" / "hub.log").write_text("hub diagnostic", encoding="utf-8")
    (state_dir / "logs" / "service" / "hub.log.1").write_text("rotated diagnostic", encoding="utf-8")
    source_root = tmp_path / "hub"
    _source_tree(source_root)

    with create_diagnostics_archive(
        state_dir,
        config={
            "server": {
                "bind": "127.0.0.1",
                "api_key": "secret-value",
                "PRIVATEKEY": "synthetic-private",
                "oauth": "https://hub.invalid/?sessionkey=synthetic&accesskey=synthetic&safe=retained",
                "provider_url": (
                    "https://synthetic-user:synthetic%40password@hub.invalid/status"
                    "?refresh_token=secret-value&safe=retained"
                ),
            },
            "models": {"default": "qwen"},
        },
        source_root=source_root,
        temp_dir=tmp_path,
    ) as export:
        assert export.path.is_file()
        assert export.size == export.path.stat().st_size
        assert export.size > 0
        with pyzipper.AESZipFile(export.path) as archive:
            with pytest.raises(RuntimeError, match="requires a password"):
                archive.read("manifest.json")
            archive.setpassword(b"synthetic-wrong-password")
            with pytest.raises(RuntimeError, match="Bad password"):
                archive.read("manifest.json")
            archive.setpassword(export.password.encode("ascii"))
            assert all(member.wz_aes_strength == 3 for member in archive.infolist())
            names = set(archive.namelist())
            assert {
                "state/telemetry.sqlite3",
                "state/agent_state.sqlite3",
                "state/projects/project-b/rag.sqlite3",
                "state/logs/service/hub.log",
                "state/logs/service/hub.log.1",
                "hub/src/local_ai_hub/app.py",
                "hub/tests/test_app.py",
                "hub/docs/INSTALL_PROMPT.md",
                "hub/pyproject.toml",
                "config/effective_config.redacted.json",
                "manifest.json",
                "README.txt",
            } <= names
            assert "hub/other-project/private.py" not in names
            assert "hub/models/weights.gguf" not in names
            assert "hub/.env" not in names
            assert archive.getinfo("state/telemetry.sqlite3").wz_aes_strength == 3
            assert archive.getinfo("state/telemetry.sqlite3").compress_type == pyzipper.ZIP_BZIP2
            assert archive.getinfo("state/telemetry.sqlite3").extract_version >= 45
            config = json.loads(archive.read("config/effective_config.redacted.json"))
            assert config["server"]["bind"] == "127.0.0.1"
            assert config["server"]["api_key"] == "[REDACTED]"
            assert config["server"]["PRIVATEKEY"] == "[REDACTED]"
            assert config["server"]["oauth"] == (
                "https://hub.invalid/?sessionkey=[REDACTED]&accesskey=[REDACTED]&safe=retained"
            )
            assert config["server"]["provider_url"] == (
                "https://[REDACTED]@hub.invalid/status?refresh_token=[REDACTED]&safe=retained"
            )
            assert config["models"]["default"] == "qwen"
            exported_manifest = json.loads(archive.read("manifest.json"))
            assert exported_manifest["scope"] == "installation_all_projects"
            assert exported_manifest["redacted_config"] is True
            assert exported_manifest["source_files"] >= 4
            assert exported_manifest["excluded_categories"] == ["environment secrets", "model weights", "other project source"]
            db = sqlite3.connect(":memory:")
            db.deserialize(archive.read("state/telemetry.sqlite3"))
            assert db.execute("SELECT project_root, payload FROM diagnostics ORDER BY project_root").fetchall() == [
                ("project-a", "event-a"),
                ("project-b", "event-b"),
            ]
            db.close()
        archive_path = export.path
        assert len(export.password) >= 40

    assert not archive_path.exists()


@pytest.mark.parametrize(
    ("config_value", "expected"),
    [
        (
            "https://hub.invalid/status?refresh_token=secret-value&safe=retained",
            "https://hub.invalid/status?refresh_token=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?client_secret=secret-value&safe=retained",
            "https://hub.invalid/status?client_secret=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?session_key=secret-value&safe=retained",
            "https://hub.invalid/status?session_key=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?refreshToken=secret-value&safe=retained",
            "https://hub.invalid/status?refreshToken=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?refresh%5Ftoken=secret-value&safe=retained",
            "https://hub.invalid/status?refresh%5Ftoken=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?apikey=secret-value&safe=retained",
            "https://hub.invalid/status?apikey=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?APIKEY=secret-value&safe=retained",
            "https://hub.invalid/status?APIKEY=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?accesstoken=secret-value&safe=retained",
            "https://hub.invalid/status?accesstoken=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?ACCESSTOKEN=secret-value&safe=retained",
            "https://hub.invalid/status?ACCESSTOKEN=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?safe=retained?token=secret-value",
            "https://hub.invalid/status?safe=retained?token=[REDACTED]",
        ),
        (
            "https://hub.invalid/status?token=secret?second-fragment&safe=retained",
            "https://hub.invalid/status?token=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?refresh_token=secret?second-fragment&safe=retained",
            "https://hub.invalid/status?refresh_token=[REDACTED]&safe=retained",
        ),
        (
            "https://hub.invalid/status?token=outer?token=inner&safe=retained",
            "https://hub.invalid/status?token=[REDACTED]&safe=retained",
        ),
        (
            "postgresql://synthetic-userinfo%40example@db.invalid/diagnostics",
            "postgresql://[REDACTED]@db.invalid/diagnostics",
        ),
        (
            "https://hub.invalid/diagnostics/synthetic-user@example.invalid",
            "https://hub.invalid/diagnostics/synthetic-user@example.invalid",
        ),
    ],
)
def test_effective_config_redacts_secret_shaped_url_query_parameters(config_value, expected):
    assert diagnostics_export._redact_config({"provider_url": config_value})["provider_url"] == expected


@pytest.mark.parametrize(("url", "expected"), [
    ("https://example.invalid/cb#access_token=secret-value&state=ok",
     "https://example.invalid/cb#access_token=[REDACTED]&state=ok"),
    ("https://example.invalid/file?X-Amz-Signature=secret-value&part=1",
     "https://example.invalid/file?X-Amz-Signature=[REDACTED]&part=1"),
    ("https://example.invalid/file?sig=secret-value#section",
     "https://example.invalid/file?sig=[REDACTED]#section"),
    ("https://example.invalid/cb?token=secret-value#access_token=other-secret",
     "https://example.invalid/cb?token=[REDACTED]#access_token=[REDACTED]"),
])
def test_effective_config_redacts_url_fragments_and_signatures(url, expected):
    assert diagnostics_export._redact_config(url) == expected


def test_support_archive_includes_installed_package_without_checkout(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    package = tmp_path / "site-packages" / "local_ai_hub"
    package.mkdir(parents=True)
    module = package / "diagnostics_export.py"
    module.write_bytes(b"# installed Hub source\n")
    (package.parent / "unrelated.py").write_bytes(b"# unrelated package\n")
    monkeypatch.setattr(diagnostics_export, "__file__", str(module))

    with create_diagnostics_archive(state_dir, temp_dir=tmp_path) as export:
        assert export.manifest["source_files"] == 1
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            assert archive.read("hub/package/diagnostics_export.py") == module.read_bytes()
            assert not any(name.endswith("unrelated.py") for name in archive.namelist())

    with create_diagnostics_archive(state_dir, source_root=package, temp_dir=tmp_path) as export:
        assert export.manifest["source_files"] == 1

    unrelated_root = tmp_path / "unrelated-source"
    unrelated_root.mkdir()
    with pytest.raises(ValueError, match="escapes approved root"):
        create_diagnostics_archive(state_dir, source_root=unrelated_root, temp_dir=tmp_path)


def test_support_archive_exports_laya_decision_metadata_and_manifest(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    laya_telemetry = {
        "generated_at": 1_700_000_000.0,
        "window_days": 7,
        "decisions": {
            "available": True,
            "counts_by_mode": {"advisory": 3},
            "counts_by_category": {"context_source": 3},
            "counts_by_status": {"success": 2, "abstain": 1},
        },
        "runtime": {"status": "NOT_VERIFIED"},
    }

    with create_diagnostics_archive(
        state_dir,
        laya_telemetry=laya_telemetry,
        source_root=tmp_path / "no-source",
        temp_dir=tmp_path,
    ) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            names = set(archive.namelist())
            assert "laya/report.json" in names
            assert "laya/candidates.train.jsonl" not in names
            report = json.loads(archive.read("laya/report.json"))
            manifest = json.loads(archive.read("manifest.json"))

    assert report["schema_version"] == 1
    assert report["period"] == {
        "scope": "window",
        "generated_at": laya_telemetry["generated_at"],
        "window_days": 7,
    }
    assert report["decision_telemetry"] == laya_telemetry
    assert report["runtime"] == {"status": "NOT_VERIFIED"}
    assert report["missing_data"]["decision_telemetry"] == 0
    assert report["missing_data"]["evaluation_report"] == 1
    assert report["candidate_text_export"]["status"] == "omitted"
    assert report["candidate_text_export"]["included_rows"] == 0
    assert manifest["laya"]["candidate_text"]["status"] == "omitted"
    assert manifest["laya"]["missing_data"] == report["missing_data"]
    assert any(
        item["name"] == "laya/report.json"
        and item["category"] == "laya_metadata_report"
        and item["status"] == "included"
        for item in manifest["files"]
    )


def test_support_archive_uses_fresh_password_and_enforces_configured_limits(tmp_path):
    state_dir = tmp_path / "state"
    (state_dir / "logs").mkdir(parents=True)
    (state_dir / "logs" / "hub.log").write_bytes(os.urandom(8192))

    no_source = tmp_path / "no-source"
    with create_diagnostics_archive(state_dir, source_root=no_source, temp_dir=tmp_path) as first:
        first_password = first.password
    with create_diagnostics_archive(state_dir, source_root=no_source, temp_dir=tmp_path) as second:
        assert second.password != first_password

    with pytest.raises(ValueError, match="source data exceeds configured source limit"):
        create_diagnostics_archive(state_dir, source_root=no_source, max_source_bytes=1024, temp_dir=tmp_path)

    with pytest.raises(ValueError, match="archive exceeds configured limit"):
        create_diagnostics_archive(state_dir, source_root=no_source, max_archive_bytes=1024, temp_dir=tmp_path)
    assert list(tmp_path.glob("local-ai-hub-export-*")) == []


def test_support_archive_cancellation_removes_temporary_files(tmp_path):
    state_dir = tmp_path / "state"
    (state_dir / "logs").mkdir(parents=True)
    (state_dir / "logs" / "hub.log").write_bytes(b"diagnostic" * 2048)

    with pytest.raises(RuntimeError, match="export cancelled"):
        create_diagnostics_archive(
            state_dir,
            source_root=tmp_path / "no-source",
            temp_dir=tmp_path,
            cancelled=lambda: True,
        )

    assert list(tmp_path.glob("local-ai-hub-export-*")) == []


def test_support_archive_insufficient_disk_space_removes_temporary_directory(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    source_db = state_dir / "telemetry.sqlite3"
    _database(source_db, [("synthetic-project", "synthetic payload")])
    monkeypatch.setattr(diagnostics_export.shutil, "disk_usage", lambda _path: SimpleNamespace(free=0))

    with pytest.raises(OSError, match="insufficient temporary disk space"):
        create_diagnostics_archive(
            state_dir,
            source_root=tmp_path / "no-source",
            temp_dir=tmp_path,
        )

    assert list(tmp_path.glob("local-ai-hub-export-*")) == []
    assert source_db.is_file()


def test_archive_close_retries_cleanup_after_permission_error(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    with create_diagnostics_archive(state_dir, source_root=tmp_path / "no-source", temp_dir=tmp_path) as export:
        # A Windows file lock can reject deletion until the reader closes.
        with monkeypatch.context() as transient_failure:
            def cleanup_locked_archive():
                raise PermissionError("synthetic temporary file lock")

            transient_failure.setattr(export._temp, "cleanup", cleanup_locked_archive)
            with pytest.raises(PermissionError, match="synthetic temporary file lock"):
                export.close()

        try:
            assert export.path.is_file()
            export.close()
            assert not export.path.parent.exists()
        finally:
            export._temp.cleanup()


def test_support_archive_enforces_source_limit_when_a_log_grows(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    log = state_dir / "hub.log"
    state_dir.mkdir()
    log.write_bytes(b"diagnostic\n")
    original_open = Path.open

    def open_growing_log(path, mode="r", *args, **kwargs):
        if path == log and mode == "rb":
            with original_open(log, "ab") as stream:
                stream.write(b"diagnostic\n" * 1024)
        return original_open(path, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_growing_log)
    with pytest.raises(ValueError, match="source data exceeds configured source limit"):
        with create_diagnostics_archive(
            state_dir,
            source_root=tmp_path / "no-source",
            max_source_bytes=8192,
            temp_dir=tmp_path,
        ):
            pass

    assert log.stat().st_size > 8192
    assert list(tmp_path.glob("local-ai-hub-export-*")) == []


def test_support_archive_interruption_removes_its_sqlite_snapshot(tmp_path):
    state_dir = tmp_path / "state"
    source_db = state_dir / "telemetry.sqlite3"
    _database(source_db, [("synthetic-project", "synthetic payload")])
    unrelated = tmp_path / "local-ai-hub-export-unrelated"
    unrelated.mkdir()

    def interrupt_snapshot():
        if list(tmp_path.glob("local-ai-hub-export-*/snapshot-*.sqlite3")):
            raise KeyboardInterrupt("synthetic interruption")
        return False

    with pytest.raises(KeyboardInterrupt, match="synthetic interruption") as interruption:
        create_diagnostics_archive(
            state_dir,
            source_root=tmp_path / "no-source",
            temp_dir=tmp_path,
            cancelled=interrupt_snapshot,
        )

    assert interruption.value.__traceback__ is not None
    assert sorted(tmp_path.glob("local-ai-hub-export-*")) == [unrelated]
    assert source_db.is_file()


def test_support_archive_redacts_laya_candidates_from_database_and_debug_traces(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    sentinel = "PRIVATE_LAYA_CANDIDATE_TEXT_7f9263"
    receipt_sentinel = "PRIVATE_LAYA_CONSENT_RECEIPT_53ab"

    agent_state = sqlite3.connect(state_dir / "agent_state.sqlite")
    agent_state.execute("CREATE TABLE laya_candidates (candidate_id TEXT, candidate_json TEXT, content_hash TEXT)")
    agent_state.execute("INSERT INTO laya_candidates VALUES ('candidate-1', ?, 'private-hash')", (json.dumps({"state": sentinel}),))
    agent_state.execute("CREATE TABLE laya_candidate_events (metadata_json TEXT)")
    agent_state.execute("INSERT INTO laya_candidate_events VALUES ('{}')")
    agent_state.execute("CREATE TABLE laya_candidate_consent_receipts (candidate_id TEXT, receipt_id TEXT)")
    agent_state.execute(
        "INSERT INTO laya_candidate_consent_receipts VALUES ('candidate-1', ?)", (receipt_sentinel,)
    )
    agent_state.commit()
    agent_state.close()

    trace_db = sqlite3.connect(state_dir / "debug_traces.sqlite3")
    trace_db.execute("CREATE TABLE traces (trace_id TEXT PRIMARY KEY, request_json TEXT, effective_payload_json TEXT, output_text TEXT, response_json TEXT)")
    trace_db.execute("CREATE TABLE trace_events (trace_id TEXT, seq INTEGER, created_at REAL, event_type TEXT, payload_json TEXT)")
    trace_db.execute("CREATE TABLE trace_content_meta (trace_id TEXT, content_field TEXT, event_seq INTEGER, encoding TEXT, total_chars INTEGER, total_bytes INTEGER, storage_truncated INTEGER)")
    trace_db.execute("CREATE TABLE trace_content_chunks (trace_id TEXT, content_field TEXT, event_seq INTEGER, chunk_index INTEGER, chunk_text TEXT)")
    request = json.dumps({"laya_operation": {"action": "capture", "candidate": {"state": sentinel}}})
    trace_db.execute("INSERT INTO traces VALUES ('trace-1', ?, '', '', '')", (request,))
    trace_db.execute("INSERT INTO trace_events VALUES ('trace-1', 1, 0, 'request', ?)", (request,))
    trace_db.execute("INSERT INTO trace_content_meta VALUES ('trace-1', 'request', 0, 'json', ?, ?, 0)", (len(request), len(request)))
    trace_db.execute("INSERT INTO trace_content_chunks VALUES ('trace-1', 'request', 0, 0, ?)", (sentinel,))
    event_only_sentinel = "PRIVATE_LAYA_EVENT_ONLY_61c22a"
    event_only = json.dumps({"laya_operation": {"action": "capture", "candidate": {"state": event_only_sentinel}}})
    trace_db.execute("INSERT INTO traces VALUES ('trace-event-only', '', '', '', '')")
    trace_db.execute("INSERT INTO trace_events VALUES ('trace-event-only', 1, 0, 'custom', '')")
    trace_db.execute("INSERT INTO trace_content_meta VALUES ('trace-event-only', 'event', 1, 'json', ?, ?, 0)", (len(event_only), len(event_only)))
    split_at = event_only.index(event_only_sentinel) + 7
    trace_db.execute("INSERT INTO trace_content_chunks VALUES ('trace-event-only', 'event', 1, 0, ?)", (event_only[:split_at],))
    trace_db.execute("INSERT INTO trace_content_chunks VALUES ('trace-event-only', 'event', 1, 1, ?)", (event_only[split_at:],))
    trace_db.commit()
    trace_db.close()

    with create_diagnostics_archive(state_dir, source_root=tmp_path / "no-source", temp_dir=tmp_path) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            state_copy = archive.read("state/agent_state.sqlite")
            trace_copy = archive.read("state/debug_traces.sqlite3")
            assert sentinel.encode() not in state_copy
            assert receipt_sentinel.encode() not in state_copy
            assert b"private-hash" not in state_copy
            assert sentinel.encode() not in trace_copy
            assert event_only_sentinel.encode() not in trace_copy

            sanitized_state_path = tmp_path / "sanitized-agent-state.sqlite"
            sanitized_state_path.write_bytes(state_copy)
            sanitized_state = sqlite3.connect(sanitized_state_path)
            try:
                assert sanitized_state.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='laya_candidates'"
                ).fetchone() is None
                assert sanitized_state.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='laya_candidate_consent_receipts'"
                ).fetchone() is None
            finally:
                sanitized_state.close()

            sanitized_trace_path = tmp_path / "sanitized-debug-traces.sqlite"
            sanitized_trace_path.write_bytes(trace_copy)
            sanitized_traces = sqlite3.connect(sanitized_trace_path)
            try:
                assert sanitized_traces.execute("SELECT COUNT(*) FROM traces").fetchone()[0] == 0
                assert sanitized_traces.execute("SELECT COUNT(*) FROM trace_events").fetchone()[0] == 0
                assert sanitized_traces.execute("SELECT COUNT(*) FROM trace_content_chunks").fetchone()[0] == 0
            finally:
                sanitized_traces.close()


def test_support_archive_writes_laya_metadata_and_only_explicit_candidate_member(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    with create_diagnostics_archive(
        state_dir, source_root=tmp_path / "no-source", temp_dir=tmp_path,
    ) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            names = set(archive.namelist())
            assert "laya/report.json" in names
            assert "laya/candidates.train.jsonl" not in names
            report = json.loads(archive.read("laya/report.json"))
            assert report["candidate_text_export"] == {
                "status": "omitted",
                "included_rows": 0,
                "skipped_rows": 0,
                "skipped_by_status": {"pending": 0, "rejected": 0, "ambiguous": 0},
                "reason": "explicit_opt_in_required",
            }
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["laya"]["candidate_text"]["status"] == "omitted"
            assert manifest["laya"]["candidate_text"]["included_rows"] == 0

    candidate_payload = b'{"state":"approved minimal state","questions":{},"expected":{}}\n'
    with create_diagnostics_archive(
        state_dir, source_root=tmp_path / "no-source", temp_dir=tmp_path,
        laya_candidate_payload=candidate_payload,
    ) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            assert archive.read("laya/candidates.train.jsonl") == candidate_payload
            report = json.loads(archive.read("laya/report.json"))
            assert report["candidate_text_export"]["status"] == "included"
            assert report["candidate_text_export"]["included_rows"] == 1
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["laya"]["candidate_text"]["status"] == "included"
            assert manifest["laya"]["candidate_text"]["included_rows"] == 1


def test_support_archive_reports_missing_laya_state_without_candidate_text(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    with create_diagnostics_archive(state_dir, source_root=tmp_path / "no-source", temp_dir=tmp_path) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            names = set(archive.namelist())
            assert "laya/report.json" in names
            assert "laya/candidates.train.jsonl" not in names
            report = json.loads(archive.read("laya/report.json"))
            assert report["schema_version"] == 1
            assert report["candidate_data_status"] == "unavailable"
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["laya"]["candidate_text"]["status"] == "omitted"
            assert manifest["laya"]["missing_data"]["candidate_database"] == 1
            assert manifest["laya"]["missing_data"]["decision_telemetry"] == 1
            assert manifest["laya"]["missing_data"]["evaluation_report"] == 1
            assert manifest["laya"]["missing_data"]["backend_provenance"] == 1


def test_support_archive_reports_laya_runtime_metadata_without_hardware_claim(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    decisions = {
        "available": True,
        "counts_by_mode": {"advisory": 3},
        "by_mode": {
            "advisory": {
                "records": 3,
                    "counts_by_category": {"context_source": 2},
                    "counts_by_status": {"abstain": 1, "success": 1},
                    "counts_by_reason_code": {"INSUFFICIENT_EVIDENCE": 1},
                "abstentions": 1,
                "errors": 0,
                "skips": 0,
                "coverage": {"available": False, "reason": "eligible_decision_count_not_recorded"},
            },
        },
    }
    runtime = {
        "available": False,
        "provider_close_configured": False,
        "runtime_verification": "NOT_VERIFIED",
    }

    with create_diagnostics_archive(
        state_dir,
        source_root=tmp_path / "no-source",
        temp_dir=tmp_path,
        laya_telemetry={"decisions": decisions, "runtime": runtime},
    ) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            report = json.loads(archive.read("laya/report.json"))

    assert report["runtime"] == runtime
    assert report["decision_telemetry"]["decisions"] == decisions


def test_support_archive_drops_unrecognized_laya_telemetry_text(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    secret = "private captured prompt"
    telemetry = {
        "generated_at": secret,
        "decisions": {"available": True, "counts_by_category": {"context_source": 2, secret: 3},
                      "by_mode": {"advisory": {"records": 2, "suggestion": secret}}},
        "runtime": {"available": False, "last_close_error": secret, "model_configuration": secret},
        "raw": secret,
    }
    with create_diagnostics_archive(state, source_root=tmp_path / "no-source", temp_dir=tmp_path,
                                    laya_telemetry=telemetry) as export:
        with pyzipper.AESZipFile(export.path) as archive:
            archive.setpassword(export.password.encode("ascii"))
            report = archive.read("laya/report.json").decode("utf-8")
            assert secret not in report
            assert json.loads(report)["decision_telemetry"]["decisions"]["counts_by_category"] == {"context_source": 2}


def test_support_telemetry_preserves_aware_generated_timestamp():
    from local_ai_hub.diagnostics_export import _support_laya_telemetry

    timestamp = "2026-12-17T12:34:56.123456+00:00"
    assert _support_laya_telemetry({"generated_at": timestamp})["generated_at"] == timestamp
    assert _support_laya_telemetry({"generated_at": "2026-12-17T12:34:56"})["generated_at"] is None


def test_support_archive_rejects_empty_laya_candidate_payload_and_cleans_up(tmp_path):
    state_dir = tmp_path / "state"
    state_dir.mkdir()

    with pytest.raises(ValueError, match="explicit Laya training export is empty or exceeds byte limit"):
        create_diagnostics_archive(
            state_dir,
            source_root=tmp_path / "no-source",
            temp_dir=tmp_path,
            laya_candidate_payload=b"",
        )

    assert list(tmp_path.glob("local-ai-hub-export-*")) == []


def test_diagnostics_archive_excludes_pending_and_reviewed_retrieval_training_content(tmp_path):
    root = tmp_path / 'hub'
    _source_tree(root)
    state = tmp_path / 'state'
    state.mkdir()
    marker = 'private-training-synthetic-quotation-938'
    scope = 'private-approved-repository-path-938'
    db_path = state / 'agent_state.sqlite'
    with closing(sqlite3.connect(db_path)) as con:
        con.execute('PRAGMA journal_mode=WAL')
        con.execute('CREATE TABLE retrieval_candidates(candidate_id, repository_scope, observation_json, labels_json)')
        con.execute('CREATE TABLE retrieval_candidate_exports(export_id, repository_scope, candidate_ids_json)')
        con.execute('INSERT INTO retrieval_candidates VALUES (?, ?, ?, ?)', ('candidate', scope, marker, marker))
        con.execute('INSERT INTO retrieval_candidate_exports VALUES (?, ?, ?)', ('export', scope, marker))
        con.commit()
        for path in (state / 'experiments/model-training/data/retrieval-reviewed-abc.jsonl',
                     state / 'retrieval_triplets.jsonl', state / 'dpo_training_inbox.jsonl',
                     root / 'experiments/model-training/data/private.jsonl'):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(marker, encoding='utf-8')
        config = {'training_capture': {'enabled': True, 'mode': 'personal',
                  'personal_roots': [scope], 'personal_code_roots': [scope + '/src']}}
        with create_diagnostics_archive(state, source_root=root, config=config, temp_dir=tmp_path) as export:
            with pyzipper.AESZipFile(export.path) as archive:
                archive.setpassword(export.password.encode('ascii'))
                names = archive.namelist()
                assert not any('retrieval-reviewed' in name or 'retrieval_triplets' in name or 'training_inbox' in name or name.endswith(('-wal','-shm','-journal')) or 'model-training/data' in name for name in names)
                for name in names:
                    payload = archive.read(name)
                    assert marker.encode() not in payload and scope.encode() not in payload, name
                manifest = json.loads(archive.read('manifest.json'))
                assert manifest['retrieval_training']['candidate_rows_excluded'] == 1
                public_config = json.loads(archive.read('config/effective_config.redacted.json'))
                assert public_config['training_capture']['personal_roots'] == {'count': 1}
                snapshot = sqlite3.connect(':memory:')
                try:
                    snapshot.deserialize(archive.read('state/agent_state.sqlite'))
                    assert not snapshot.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'retrieval_candidate%'").fetchall()
                finally:
                    snapshot.close()
        # Original local candidate and training data were not touched.
        assert con.execute('SELECT observation_json FROM retrieval_candidates').fetchone()[0] == marker
        assert (state / 'retrieval_triplets.jsonl').read_text() == marker
