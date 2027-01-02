"""Inert owner transaction fixtures; never touch a real runtime or run gh."""
from contextlib import contextmanager, ExitStack
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from local_ai_hub import nomic_cpu_runtime_canonical_publication as sut
from local_ai_hub.nomic_cpu_runtime_publisher import NomicCpuPublisherVerification
from local_ai_hub import nomic_cpu_runtime_maintenance as maintenance


def _raw(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")


class _Path(PurePosixPath):
    def stat(self):
        return SimpleNamespace(st_dev=1)

    def is_file(self):
        return self.name == ".local-ai-hub-install-ownership.json"


class TransactionTests(unittest.TestCase):
    def _case(self, kind):
        install, state = _Path("/install"), _Path("/state")
        runtime = state / "runtime"
        candidate, canonical = runtime / ("nomic-cpu-candidate-" + "c" * 64), runtime / "llama.cpp-nomic-cpu"
        owner = SimpleNamespace(install_id="fixture-owner", install_root=install)
        gh, archive, bundle, scratch = map(_Path, ("/gh.exe", "/archive", "/bundle", "/scratch"))
        manifest = "a" * 64
        stage_raw = _raw({"runtime_manifest_sha256": manifest})
        review_raw = _raw({"runtime_manifest_sha256": manifest})
        stage_sha, review_sha = sut._sha(stage_raw), sut._sha(review_raw)
        plan = {"schema": maintenance._PLAN_SCHEMA, "status": "publication_plan_pending_separate_authorization",
                "install_root": str(install), "state_dir": str(state), "candidate_dir": str(candidate),
                "publication_authorized": False, "publication_performed": False, "runtime_active": False,
                "activation_allowed": False, "qualification_receipt_issued": False,
                "stage_receipt_sha256": stage_sha, "review_receipt_sha256": review_sha,
                "runtime_manifest_sha256": manifest, "runtime_closure_sha256": "b" * 64,
                "runtime_catalog_roster_sha256": "c" * 64, "archive_sha256": "d" * 64,
                "install_id": owner.install_id, "runtime_member_count": 51,
                "runtime_directory_identity": [1, 2], "candidate_directory_identity": [1, 3],
                "managed_runtime_path": str(canonical)}
        plan_raw = _raw(plan)
        plan_sha = sut._sha(plan_raw)
        pub_raw = b'{"fixture_only":"not actual cryptographic verification"}'
        pub_receipt = {
            "schema": "hub-nomic-cpu-stock-publisher-observation/1",
            "status": "archive_publisher_verified_candidate_reviewed",
            "install_id": owner.install_id, "stage_receipt_sha256": stage_sha,
            "candidate_review_receipt_sha256": review_sha, "runtime_manifest_sha256": manifest,
            "runtime_closure_sha256": plan["runtime_closure_sha256"],
            "runtime_catalog_roster_sha256": plan["runtime_catalog_roster_sha256"],
            "actual_candidate_member_count": 51, "archive_sha256": plan["archive_sha256"],
            "snapshot_only_reverify_before_publication": True, "archive_publisher_verified": True,
            "publication_authorized": False, "publication_performed": False, "runtime_active": False,
            "qualification_receipt_issued": False, "activation_allowed": False,
            "verified_stdout_sha256": sut._sha(pub_raw), "verified_stdout_bytes": len(pub_raw),
        }
        files = {}
        namespaces = {candidate}
        events = []
        output_path, intent_path, terminal_path = (state / x for x in (sut._OUTPUT, sut._INTENT, sut._TERMINAL))
        if kind == "previous_journal":
            files[intent_path] = b"partial fixture"
        if kind == "existing_canonical":
            namespaces.add(canonical)
        renamed = False

        @contextmanager
        def installation_lock(path, timeout):
            self.assertEqual((path, timeout), (install, 0))
            events.append("install_enter")
            try:
                yield
            finally:
                events.append("install_exit")

        @contextmanager
        def state_lock(path, timeout):
            self.assertEqual((path, timeout), (state, 0))
            events.append("state_enter")
            try:
                yield object()
            finally:
                events.append("state_exit")

        def exists(path):
            return path in files or path in namespaces

        def location(source, target):
            return ("both" if source in namespaces and target in namespaces else
                    "candidate" if source in namespaces else
                    "canonical" if target in namespaces else "neither")

        def observe(lease, actual_install, spec, actual_plan, digest):
            self.assertEqual((actual_install, actual_plan, digest), (install, plan, plan_sha))
            loc = location(candidate, canonical)
            events.append(("observe", loc))
            valid = loc in ("candidate", "canonical")
            if kind == "postobserve_bad" and loc == "canonical":
                valid = False
            if kind == "post_intent_readback_changed" and loc == "canonical":
                files[intent_path] = b"fixture post-rename intent readback differs"
            if kind == "post_output_readback_changed" and loc == "canonical":
                files[output_path] = b"fixture post-rename publisher output readback differs"
            if kind == "candidate_changed" and "publisher_live" in events and loc == "candidate":
                valid = False
            return {"status": loc + "_path_matches_plan" if valid else "publication_recovery_hold",
                    "actual_paths_verified": valid,
                    "actual_runtime_member_count": 51 if valid else None,
                    "runtime_manifest_sha256": manifest if valid else None}

        def verify_publisher(lease, actual_install, **kw):
            self.assertEqual(actual_install, install)
            self.assertEqual(kw["gh"], gh)
            self.assertEqual(kw["archive"], archive)
            self.assertEqual(kw["bundle"], bundle)
            self.assertEqual(kw["stage_sha"], stage_sha)
            self.assertEqual(kw["review_sha"], review_sha)
            events.append("publisher_live")
            if kind == "publisher_failed":
                raise sut.NomicCpuCanonicalPublicationError("fixture_verification_failure")
            observed = dict(pub_receipt)
            if kind == "publisher_wrong_binding":
                observed["runtime_manifest_sha256"] = "e" * 64
            return NomicCpuPublisherVerification(observed, pub_raw)

        def write(path, raw):
            self.assertNotIn(path, files, "no journal replacement")
            events.append(("write", str(path.name)))
            files[path] = raw
            if kind == "intent_failed" and path == intent_path:
                files[path] = b"partial intent"
                raise OSError("fixture disk failure")
            if kind == "output_failed" and path == output_path:
                files[path] = b"partial output"
                raise OSError("fixture disk failure")
            if kind == "terminal_failed" and path == terminal_path:
                files[path] = b"partial terminal"
                raise OSError("fixture disk failure")
            return sut._sha(raw)

        def verify_file(path, size, digest):
            events.append(("recheck", str(path.name)))
            if kind == "journal_changed" and path == intent_path:
                files[path] = b"changed intent"
            raw = files[path]
            if len(raw) != size or sut._sha(raw) != digest:
                raise ValueError("fixture journal identity/digest mismatch")

        def rename(source, target):
            nonlocal renamed
            self.assertEqual((source, target), (candidate, canonical))
            self.assertIn(intent_path, files)
            self.assertIn(output_path, files)
            self.assertNotIn(terminal_path, files)
            events.append("rename_once")
            if kind == "destination_race":
                namespaces.add(canonical)
            if target in namespaces:
                raise FileExistsError
            self.assertIn(source, namespaces)
            namespaces.remove(source)
            namespaces.add(target)
            renamed = True
            if kind == "rename_return_uncertain":
                raise OSError("fixture transport uncertainty")

        def validate(lease, actual_install):
            if kind == "owner_changed" and intent_path in files:
                return SimpleNamespace(install_id="other-owner")
            return owner

        kwargs = dict(plan_receipt=plan_raw, expected_plan_receipt_sha256=plan_sha,
                      owner_approved_plan_sha256=plan_sha, stage_receipt=stage_raw,
                      expected_stage_receipt_sha256=stage_sha, review_receipt=review_raw,
                      expected_review_receipt_sha256=review_sha, gh=gh, archive=archive,
                      bundle=bundle, scratch_root=scratch)
        if kind == "approval_wrong":
            kwargs["owner_approved_plan_sha256"] = "0" * 64
        if kind == "stage_wrong":
            raw = _raw({"runtime_manifest_sha256": "e" * 64})
            kwargs.update(stage_receipt=raw, expected_stage_receipt_sha256=sut._sha(raw))
        stopped_checks = 0

        def stopped_manager(*args):
            nonlocal stopped_checks
            stopped_checks += 1
            if kind == "manager_running" or kind == "manager_changed" and stopped_checks > 1:
                raise ValueError("fixture manager running")
            if kind == "manager_changed_after_intent" and stopped_checks >= 3:
                raise ValueError("fixture manager changed")
            if kind == "manager_changed_after_rename" and stopped_checks >= 4:
                raise ValueError("fixture manager changed")
            return ("same config", "same disabled marker")

        fake_os = SimpleNamespace(name="posix" if kind == "posix" else "nt", rename=rename)
        with ExitStack() as stack:
            for name, value in {
                "Path": _Path, "os": fake_os, "platform": SimpleNamespace(machine=lambda: "AMD64"),
                "_directory": lambda p: p, "_stock_spec": lambda: object(),
                "installation_update_lock": installation_lock, "state_directory_lease": state_lock,
                "_scope": lambda *_: (owner, state, runtime, candidate, canonical),
                "_exists": exists, "_location": location, "_observe_recovery": observe,
                "_identity": lambda p: [1, 2] if p == runtime else [1, 3],
                "validate_runtime_identity": validate, "_verify_publisher_under_lease": verify_publisher,
                "_write_new": write, "_verify_file": verify_file,
                "_require_stopped_manager": stopped_manager,
            }.items():
                stack.enter_context(patch.object(sut, name, value))
            if kind in {"success", "ui_success"}:
                if kind == "ui_success":
                    selected = iter(("nomic-runtime", "/plan", plan_sha, "/stage", "/review",
                                     str(gh), str(archive), str(bundle), str(scratch), "PUBLISH " + plan_sha))
                    receipt_files = {_Path("/plan"): plan_raw, _Path("/stage"): stage_raw, _Path("/review"): review_raw}
                    for name, value in {
                        "Path": _Path, "os": fake_os, "platform": SimpleNamespace(machine=lambda: "AMD64"),
                        "sys": SimpleNamespace(stdin=SimpleNamespace(isatty=lambda: True), stdout=SimpleNamespace(isatty=lambda: True)),
                        "_stock_spec": lambda: SimpleNamespace(catalog_roster_sha256="c" * 64),
                        "_directory": lambda p: p, "_exists": exists,
                        "_configuration": lambda p: ({"server": {"state_dir": str(state)}}, ()),
                        "read_install_identity": lambda p: owner, "read_state_owner_identity": lambda p: owner,
                        "_read_selected_receipt": lambda p, digest: (receipt_files[p], sut._read_receipt(receipt_files[p], digest)),
                        "_ordinary_file": lambda *p: None, "_verify_file": lambda *p: None,
                    }.items():
                        stack.enter_context(patch.object(maintenance, name, value))
                    stack.enter_context(patch("builtins.input", side_effect=lambda *a: next(selected)))
                    stack.enter_context(patch("builtins.print"))
                    self.assertEqual(maintenance.maybe_run_local_nomic_cpu_maintenance(
                        install, install / "config.toml", state), 0)
                    result = json.loads(files[terminal_path])
                else:
                    result = sut._execute_owner_approved_nomic_cpu_runtime_publication(install, state, **kwargs)
                self.assertEqual(result["status"], "canonical_published_pending_qualification")
                self.assertIs(result["publication_performed"], True)
                self.assertIsNone(result["failure_phase"])
                self.assertEqual(files[terminal_path], _raw(result))
                self.assertEqual(result["intent_sha256"], sut._sha(files[intent_path]))
                self.assertEqual(files[output_path], pub_raw)
                intent = json.loads(files[intent_path])
                self.assertEqual(intent["verified_publisher_stdout_sha256"], sut._sha(pub_raw))
                self.assertEqual(intent["owner_approved_plan_sha256"], plan_sha)
                for key in ("qualification_receipt_issued", "runtime_active", "activation_allowed",
                            "manager_resume_authorized", "external_approval_cryptographically_verified_here"):
                    self.assertIs(result[key], False)
                self.assertIn(canonical, namespaces)
                self.assertNotIn(candidate, namespaces)
                # Same plan can never run again, even if caller repeats consent.
                with self.assertRaises(sut.NomicCpuCanonicalPublicationError):
                    sut._execute_owner_approved_nomic_cpu_runtime_publication(install, state, **kwargs)
                self.assertEqual(events.count("publisher_live"), 1)
            else:
                with self.assertRaises((sut.NomicCpuCanonicalPublicationError, ValueError)):
                    sut._execute_owner_approved_nomic_cpu_runtime_publication(install, state, **kwargs)
        attempted = kind in {"success", "ui_success", "destination_race", "rename_return_uncertain",
                             "postobserve_bad", "terminal_failed", "manager_changed_after_rename",
                             "post_intent_readback_changed", "post_output_readback_changed"}
        self.assertEqual(events.count("rename_once"), int(attempted))
        if attempted:
            self.assertEqual(renamed, kind != "destination_race")
        if kind in {"approval_wrong", "stage_wrong", "posix"}:
            self.assertEqual(events, [])
        else:
            self.assertEqual(events[-2:], ["state_exit", "install_exit"])
        if kind in {"previous_journal", "existing_canonical", "manager_running"}:
            self.assertNotIn("publisher_live", events)
        if kind in {"approval_wrong", "stage_wrong", "posix", "existing_canonical",
                    "publisher_failed", "publisher_wrong_binding", "candidate_changed",
                    "manager_running", "manager_changed"}:
            self.assertEqual(files, {})
        if kind in {"destination_race", "rename_return_uncertain", "postobserve_bad",
                    "owner_changed", "journal_changed", "manager_changed_after_intent", "manager_changed_after_rename",
                    "post_intent_readback_changed", "post_output_readback_changed"}:
            hold = json.loads(files[terminal_path])
            self.assertEqual(hold["status"], "publication_hold")
            self.assertIs(hold["publication_performed"], None if attempted else False)
            self.assertIs(hold["manager_resume_authorized"], False)
            phase = ("rename" if kind in {"destination_race", "rename_return_uncertain"} else
                     "canonical_postobservation" if kind == "postobserve_bad" else
                     "post_rename_journal_recheck" if kind in {"post_intent_readback_changed", "post_output_readback_changed", "manager_changed_after_rename"}
                     else "pre_rename_recheck")
            self.assertEqual(hold["failure_phase"], phase)
        if kind == "destination_race":
            self.assertEqual(namespaces, {candidate, canonical})
        if kind == "terminal_failed":
            self.assertEqual(files[terminal_path], b"partial terminal")
            self.assertIn(intent_path, files)
        if kind in {"output_failed", "intent_failed"}:
            self.assertIn(output_path, files)
            self.assertNotIn(terminal_path, files)

    def test_exact_approved_plan_durable_success_and_repeat_denial(self):
        self._case("success")

    def test_local_console_calls_actual_transaction(self):
        self._case("ui_success")

    def test_denials_precommit_and_uncertain_publication(self):
        for kind in ("approval_wrong", "stage_wrong", "posix", "previous_journal", "existing_canonical",
                     "publisher_failed", "publisher_wrong_binding", "candidate_changed",
                     "output_failed", "intent_failed", "owner_changed", "journal_changed",
                     "destination_race", "rename_return_uncertain", "postobserve_bad", "terminal_failed",
                     "post_intent_readback_changed", "post_output_readback_changed", "manager_running",
                     "manager_changed", "manager_changed_after_intent", "manager_changed_after_rename"):
            with self.subTest(kind=kind):
                self._case(kind)


class JournalWriteTests(unittest.TestCase):
    def test_exclusive_create_flush_fsync_and_readback(self):
        events = []
        payload = b"fixture"
        class Stream(io.BytesIO):
            def write(self, data):
                events.append(("write", data))
                return super().write(data)
            def flush(self):
                events.append("flush")
            def fileno(self):
                return 11
        class Target:
            def open(self, mode):
                events.append(("open", mode))
                return Stream()
        target = Target()
        with patch.object(sut, "os", SimpleNamespace(fsync=lambda fd: events.append(("fsync", fd)))), \
             patch.object(sut, "_verify_file", side_effect=lambda *args: events.append(("readback", args))):
            digest = sut._write_new(target, payload)
        self.assertEqual(digest, hashlib.sha256(payload).hexdigest())
        self.assertEqual(events, [("open", "xb"), ("write", payload), "flush", ("fsync", 11),
                                  ("readback", (target, len(payload), digest))])

    @unittest.skipUnless(os.name == "nt", "Windows-only inert filesystem no-clobber control")
    def test_windows_rename_refuses_occupied_inert_directory(self):
        # No model/runtime path, no owner state, no actual publication.
        with tempfile.TemporaryDirectory(prefix="nomic-rename-inert-") as root:
            a, b = Path(root) / "inert-source", Path(root) / "inert-target"
            a.mkdir()
            b.mkdir()
            (a / "source.txt").write_text("source", encoding="utf-8")
            (b / "target.txt").write_text("target", encoding="utf-8")
            with self.assertRaises(FileExistsError):
                os.rename(a, b)
            self.assertEqual((a / "source.txt").read_text(encoding="utf-8"), "source")
            self.assertEqual((b / "target.txt").read_text(encoding="utf-8"), "target")
