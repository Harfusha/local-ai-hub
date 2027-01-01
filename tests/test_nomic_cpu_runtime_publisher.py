"""Portable inert checks; no real gh execution, trust roots, model or install."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from local_ai_hub import nomic_cpu_runtime_publisher as sut


def _path(relative):
    return Path(Path.cwd().anchor) / relative


def _fixture():
    cert = {
        "subjectAlternativeName": sut._SIGNER_URI, "issuer": sut._ISSUER,
        "sourceRepositoryURI": sut._REPO_URI, "sourceRepositoryIdentifier": "612354784",
        "sourceRepositoryOwnerURI": "https://github.com/ggml-org",
        "sourceRepositoryOwnerIdentifier": "134263123",
        "sourceRepositoryDigest": sut._COMMIT, "sourceRepositoryRef": sut._REF,
        "buildSignerURI": sut._SIGNER_URI, "buildSignerDigest": sut._COMMIT,
        "runnerEnvironment": "github-hosted", "runInvocationURI": sut._RUN_URI,
        "sourceRepositoryVisibilityAtSigning": "public",
    }
    subjects = [{"name": "another-release-file-" + str(i), "digest": {"sha256": f"{i:064x}"}}
                for i in range(35)]
    subjects.append({"name": sut._ARCHIVE_NAME, "digest": {"sha256": sut._ARCHIVE_SHA}})
    return [{"attestation": {}, "verificationResult": {"signature": {"certificate": cert},
             "statement": {"predicateType": sut._PREDICATE, "subject": subjects},
             "verifiedTimestamps": [{"type": "Tlog", "uri": "https://rekor.sigstore.dev",
                                     "timestamp": "2026-12-21T22:23:14+01:00"}]}}]


def _raw(value):
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")


class PublisherOutputTests(unittest.TestCase):
    def test_exact_release_multi_subject(self):
        value = sut._parse_live_output(_raw(_fixture()))
        self.assertEqual(value["verified_subject_count"], 36)
        self.assertEqual(value["verified_attestation_count"], 1)
        self.assertEqual(value["verified_timestamp_count"], 1)
        self.assertEqual(value["verified_source_repository_id"], "612354784")

    def test_certificate_identity_denials(self):
        for field in _fixture()[0]["verificationResult"]["signature"]["certificate"]:
            for replacement in (None, "other"):
                with self.subTest(field=field, replacement=replacement):
                    value = _fixture()
                    cert = value[0]["verificationResult"]["signature"]["certificate"]
                    if replacement is None:
                        del cert[field]
                    else:
                        cert[field] = replacement
                    with self.assertRaises(sut.NomicCpuPublisherVerificationError):
                        sut._parse_live_output(_raw(value))

    def test_subject_predicate_timestamp_denials(self):
        def mutate(kind):
            value = _fixture()
            result = value[0]["verificationResult"]
            statement = result["statement"]
            subjects = statement["subject"]
            if kind == "name":
                subjects[-1]["name"] += ".other"
            elif kind == "digest":
                subjects[-1]["digest"]["sha256"] = "0" * 64
            elif kind == "duplicate_name":
                subjects.append({"name": sut._ARCHIVE_NAME, "digest": {"sha256": "0" * 64}})
            elif kind == "duplicate_digest":
                subjects.append({"name": "another", "digest": {"sha256": sut._ARCHIVE_SHA}})
            elif kind == "missing":
                subjects.pop()
            elif kind == "predicate":
                statement["predicateType"] = "other"
            elif kind == "no_timestamps":
                result["verifiedTimestamps"] = []
            elif kind == "naive_timestamp":
                result["verifiedTimestamps"][0]["timestamp"] = "2026-12-21T21:23:14"
            return value
        for kind in ("name", "digest", "duplicate_name", "duplicate_digest", "missing",
                     "predicate", "no_timestamps", "naive_timestamp"):
            with self.subTest(kind=kind), self.assertRaises(sut.NomicCpuPublisherVerificationError):
                sut._parse_live_output(_raw(mutate(kind)))

    def test_malformed_output_denials(self):
        for raw in (b"", b"success", b"[]", b"{}", b"[{}]", b'[{"a":1,"a":2}]',
                    b"[NaN]", _raw(_fixture() * 2), b"x" * (sut._MAX_OUTPUT + 1)):
            with self.subTest(size=len(raw)), self.assertRaises(sut.NomicCpuPublisherVerificationError):
                sut._parse_live_output(raw)


class PublisherProcessTests(unittest.TestCase):
    def _invoke(self, returncode, output):
        gh = _path("owned tools/gh.exe")
        archive = _path("owned archive/llama-b13584-bin-win-sycl-x64.zip")
        bundle = _path("owned bundle/public.jsonl")
        scratch = _path("owned scratch")
        called = []

        @contextmanager
        def temporary_directory(**kwargs):
            self.assertEqual(kwargs["dir"], scratch)
            yield str(scratch / "fresh")

        def child(argv, **kwargs):
            called.append((argv, kwargs))
            kwargs["stdout"].write(output)
            return SimpleNamespace(returncode=returncode)

        with patch.object(sut.tempfile, "TemporaryDirectory", temporary_directory), \
             patch.object(sut.tempfile, "TemporaryFile", side_effect=lambda **kw: io.BytesIO()), \
             patch.object(sut, "_directory", side_effect=lambda path: path), \
             patch.object(sut, "_isolated_env", return_value={"GH_CONFIG_DIR": "fresh"}), \
             patch.object(sut.subprocess, "run", side_effect=child):
            result = sut._run_live(gh, archive, bundle, scratch)
        self.assertEqual(len(called), 1)
        argv, kwargs = called[0]
        self.assertEqual(argv, [str(gh), "attestation", "verify", str(archive),
            "--hostname", "github.com", "--repo", "ggml-org/llama.cpp",
            "--signer-workflow", "ggml-org/llama.cpp/.github/workflows/release-publish.yml",
            "--source-digest", sut._COMMIT, "--signer-digest", sut._COMMIT,
            "--source-ref", "refs/heads/master", "--cert-oidc-issuer", sut._ISSUER,
            "--deny-self-hosted-runners", "--predicate-type", sut._PREDICATE,
            "--digest-alg", "sha256", "--bundle", str(bundle), "--format", "json"])
        self.assertIs(kwargs["shell"], False)
        self.assertIs(kwargs["close_fds"], True)
        self.assertEqual(kwargs["stdin"], sut.subprocess.DEVNULL)
        self.assertEqual(kwargs["cwd"], scratch / "fresh")
        self.assertEqual(kwargs["timeout"], sut._TIMEOUT_SECONDS)
        self.assertNotIn("--custom-trusted-root", argv)
        return result

    def test_fixed_live_argv_capture(self):
        raw = _raw(_fixture())
        self.assertEqual(self._invoke(0, raw), raw)

    def test_nonzero_even_with_success_json_and_oversize(self):
        for code, output in ((1, _raw(_fixture())), (0, b"x" * (sut._MAX_OUTPUT + 1))):
            with self.subTest(code=code), self.assertRaises(sut.NomicCpuPublisherVerificationError):
                self._invoke(code, output)

    def test_isolated_env_never_inherits_token_or_roots(self):
        directory = _path("owned/fresh")
        fake_os = SimpleNamespace(environ={"SystemRoot": str(_path("windows")),
                                           "GH_TOKEN": "fixture",
                                           "HTTPS_PROXY": "fixture",
                                           "GH_CONFIG_DIR": "other",
                                           "XDG_CACHE_HOME": "other",
                                           "SSL_CERT_FILE": "other"})
        with patch.object(sut, "os", fake_os), patch.object(sut, "_directory", side_effect=lambda p: p):
            env = sut._isolated_env(directory)
        self.assertEqual(env["GH_CONFIG_DIR"], str(directory))
        self.assertEqual(env["XDG_CACHE_HOME"], str(directory))
        self.assertEqual(env["GH_HOST"], "github.com")
        self.assertFalse({"GH_TOKEN", "HTTPS_PROXY", "SSL_CERT_FILE"} & set(env))


class PublisherFileTests(unittest.TestCase):
    def test_locked_input_digest_and_identity_rechecked(self):
        payload = b"fixture"
        ident = (1, 2, len(payload), 3, 4)
        sha = hashlib.sha256(payload).hexdigest()
        for kind in ("ok", "size", "sha", "changed_bytes", "changed_identity"):
            with self.subTest(kind=kind), ExitStack() as stack:
                stream = io.BytesIO(payload)
                stack.enter_context(patch.object(sut, "_ordinary_file", side_effect=(
                    [ident, (1, 9, len(payload), 3, 4)] if kind == "changed_identity" else [ident, ident])))
                stack.enter_context(patch.object(sut, "_windows_locked_stream", return_value=stream))
                stack.enter_context(patch.object(sut, "_handle_identity", return_value=ident))
                expected_size = len(payload) + (kind == "size")
                expected_sha = "0" * 64 if kind == "sha" else sha

                def observe():
                    with sut._locked_input(_path("owned/file"), expected_size, expected_sha):
                        if kind == "changed_bytes":
                            stream.seek(0)
                            stream.write(b"changed")
                if kind == "ok":
                    observe()
                else:
                    with self.assertRaises(sut.NomicCpuPublisherVerificationError):
                        observe()
                if kind != "size":
                    self.assertTrue(stream.closed)


class PublisherOwnerTests(unittest.TestCase):
    def _owner_case(self, kind):
        install, state, scratch = _path("install"), _path("state"), _path("scratch")
        gh, archive, bundle = _path("gh.exe"), _path("stock") / sut._ARCHIVE_NAME, _path("bundle")
        owner = SimpleNamespace(install_id="fixture-install")
        stage = {"install_id": owner.install_id}
        stage_raw = _raw(stage)
        stage_sha = hashlib.sha256(stage_raw).hexdigest()
        review = {"install_id": owner.install_id, "stage_receipt_sha256": stage_sha,
                  "runtime_manifest_sha256": "a" * 64, "runtime_closure_sha256": "b" * 64,
                  "actual_candidate_member_count": 51}
        review_raw = _raw(review)
        review_sha = hashlib.sha256(review_raw).hexdigest()
        spec = SimpleNamespace(sources=[{"filename": sut._ARCHIVE_NAME,
            "size_bytes": sut._ARCHIVE_SIZE, "sha256": sut._ARCHIVE_SHA,
            "source_revision": sut._COMMIT}], catalog_roster_sha256="c" * 64)
        events = []

        class Lease:
            def require_active(self):
                self_test.assertEqual(events[:2], ["install_enter", "state_enter"])
                return state
        self_test = self

        @contextmanager
        def install_lock(root, timeout):
            self.assertEqual((root, timeout), (install, 0))
            events.append("install_enter")
            try:
                yield
            finally:
                events.append("install_exit")

        @contextmanager
        def state_lock(root, timeout):
            self.assertEqual((root, timeout), (state, 0))
            events.append("state_enter")
            try:
                yield Lease()
            finally:
                events.append("state_exit")

        @contextmanager
        def locked_input(path, size, sha, name=None):
            events.append(("pin", path, size, sha, name))
            try:
                if (kind, path) in {("wrong_bundle", bundle), ("wrong_gh", gh),
                                    ("wrong_archive", archive)}:
                    raise sut.NomicCpuPublisherVerificationError("fixture_input_mismatch")
                yield (1, 2, size, 4, 5)
                if kind == "changed_archive" and path == archive:
                    raise sut.NomicCpuPublisherVerificationError("fixture_archive_change")
            finally:
                events.append(("unpin", path))

        def run(*args):
            events.append("direct_child")
            if kind == "timeout":
                raise sut.NomicCpuPublisherVerificationError("fixture_timeout")
            return _raw(_fixture()) if kind != "bad_output" else b"success"

        def fresh(*args):
            events.append("review_actual_candidate")
            value = dict(review)
            if kind == "changed_review":
                value["runtime_manifest_sha256"] = "d" * 64
            return value

        fake_os = SimpleNamespace(name="nt")
        with ExitStack() as stack:
            for name, value in {
                "os": fake_os, "platform": SimpleNamespace(machine=lambda: "AMD64"),
                "StateDirectoryLease": Lease, "_directory": lambda p: p,
                "installation_update_lock": install_lock, "state_directory_lease": state_lock,
                "validate_runtime_identity": lambda *_: owner,
                "_stock_spec": lambda: spec, "_locked_input": locked_input,
                "_run_live": run, "_verify_under_lease": fresh,
            }.items():
                stack.enter_context(patch.object(sut, name, value))
            kwargs = {"gh": gh, "archive": archive, "bundle": bundle, "scratch_root": scratch,
                      "stage_receipt": stage_raw, "expected_stage_receipt_sha256": stage_sha,
                      "review_receipt": review_raw, "expected_review_receipt_sha256": review_sha,
                      "verification_authorized": kind != "unauthorized"}
            if kind == "wrong_review_sha":
                kwargs["expected_review_receipt_sha256"] = "0" * 64
            if kind == "ok":
                result = sut.verify_nomic_cpu_runtime_publisher(install, state, **kwargs)
                self.assertEqual(result.verified_stdout, _raw(_fixture()))
                receipt = result.receipt
                self.assertEqual(receipt["verified_stdout_sha256"], hashlib.sha256(result.verified_stdout).hexdigest())
                self.assertEqual(receipt["runtime_manifest_sha256"], review["runtime_manifest_sha256"])
                self.assertEqual(receipt["actual_candidate_member_count"], 51)
                self.assertEqual(receipt["gh_file_identity"], [1, 2, sut._GH_SIZE, 4, 5])
                self.assertEqual(receipt["archive_file_identity"], [1, 2, sut._ARCHIVE_SIZE, 4, 5])
                self.assertEqual(receipt["bundle_file_identity"], [1, 2, sut._BUNDLE_SIZE, 4, 5])
                self.assertEqual(receipt["verification_argv_sha256"],
                                 hashlib.sha256(_raw(sut._argv(gh, archive, bundle))).hexdigest())
                self.assertEqual(receipt["verification_returncode"], 0)
                self.assertIs(receipt["snapshot_only_reverify_before_publication"], True)
                self.assertIs(receipt["archive_publisher_verified"], True)
                for key in ("publication_authorized", "publication_performed", "runtime_active",
                            "qualification_receipt_issued", "activation_allowed"):
                    self.assertIs(receipt[key], False)
                self.assertEqual(events[2:5], [
                    ("pin", gh, sut._GH_SIZE, sut._GH_SHA, "gh.exe"),
                    ("pin", archive, sut._ARCHIVE_SIZE, sut._ARCHIVE_SHA, sut._ARCHIVE_NAME),
                    ("pin", bundle, sut._BUNDLE_SIZE, sut._BUNDLE_SHA, None)])
            else:
                with self.assertRaises((sut.NomicCpuPublisherVerificationError, ValueError)):
                    sut.verify_nomic_cpu_runtime_publisher(install, state, **kwargs)
        if kind in {"unauthorized", "wrong_review_sha"}:
            self.assertEqual(events, [])
        else:
            self.assertEqual(events[-2:], ["state_exit", "install_exit"])
            self.assertEqual(events.count("direct_child"), 0 if kind in {"wrong_bundle", "wrong_gh", "wrong_archive"} else 1)

    def test_owner_binding_and_no_promoted_status(self):
        self._owner_case("ok")

    def test_owner_denials_do_not_produce_receipt(self):
        for kind in ("unauthorized", "wrong_review_sha", "wrong_bundle", "wrong_gh", "wrong_archive",
                     "bad_output", "timeout", "changed_review", "changed_archive"):
            with self.subTest(kind=kind):
                self._owner_case(kind)
