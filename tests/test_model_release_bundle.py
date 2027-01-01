"""Synthetic release-contract regressions; no model, device, transfer or config writes."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from capability_evidence_support import config, evidence, identity
from local_ai_hub import config as cfg
from local_ai_hub import model_capability_matrix as capability
from local_ai_hub import model_release_bundle as bundle
from local_ai_hub import trained_models

RAW_MODEL = b"synthetic-not-a-model"
RAW_DRAFT = b"synthetic-not-a-draft"
MODEL = "fixture:gguf"
FILENAME = "fixture-q4.gguf"
DRAFT = "fixture-draft.gguf"
DIGEST = hashlib.sha256(RAW_MODEL).hexdigest()
DRAFT_DIGEST = hashlib.sha256(RAW_DRAFT).hexdigest()
RUNTIME = "b10964 (fixture):sha256:" + "e" * 64
REVISION = "f" * 64
OWNER = (11, 42)
ROOT = PurePosixPath("/fixture-models")


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def raw(value):
    encoded = canonical(value)
    return encoded, hashlib.sha256(encoded).hexdigest()


def manifest(cfg_data, route, *, draft=False):
    execution = {**identity(), "model_digest": DIGEST, "provider": "llama.cpp-cpu"}
    item = {
        "filename": FILENAME, "sha256": DIGEST, "size_bytes": len(RAW_MODEL), "kind": "model",
        "repository": "Fixture/model", "revision": "1" * 40,
    }
    wanted = [item]
    preset = {
        "preset_id": "cpu-reference", "role": "general", "model": MODEL, "model_filename": FILENAME,
        "draft_filename": DRAFT if draft else None,
        "hardware_fingerprint": capability.current_hardware_fingerprint(cfg_data),
        "runtime_version": RUNTIME, "device": "cpu",
        "route_settings_sha256": bundle.managed_route_settings_digest(route),
        "identity": execution, "task_kind": "classify", "purpose": "log_level", "language": "en",
        "domain": "general", "modality": "text", "receipt_id": "reviewed-case-set", "dataset_sha256": "6" * 64,
        "max_input_tokens": 1024, "max_output_tokens": 128, "max_context_tokens": 8192,
    }
    if draft:
        wanted.append({**item, "filename": DRAFT, "sha256": DRAFT_DIGEST,
                       "size_bytes": len(RAW_DRAFT), "kind": "draft"})
    return {"schema": bundle.SCHEMA, "release": "fixture-v1", "provenance": {
        "base_repository": "Fixture/base", "base_revision": "2" * 40, "adapter_sha256": "3" * 64,
        "conversion_sha256": "4" * 64, "evaluation_sha256": "5" * 64, "license": "Apache-2.0",
        "training_kind": "base", "training_manifest_sha256": None,
    }, "artifacts": wanted, "presets": [preset]}


class VirtualPath:
    def __init__(self, path, files, observations):
        self.path = str(path)
        self.files = files
        self.observations = observations

    def __str__(self):
        return self.path

    def __truediv__(self, filename):
        return VirtualPath(self.path.rstrip("/") + "/" + filename, self.files, self.observations)

    def __eq__(self, other):
        return isinstance(other, VirtualPath) and self.path == other.path

    @property
    def parent(self):
        return VirtualPath(self.path.rsplit("/", 1)[0], self.files, self.observations)

    def resolve(self, strict=True):
        return self

    def lstat(self):
        if self.path == str(ROOT):
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_dev=1, st_ino=10, st_file_attributes=0)
        data = self.files[self.path]
        return SimpleNamespace(st_mode=stat.S_IFREG, st_dev=1, st_ino=20, st_size=len(data),
                               st_file_attributes=0)

    def stat(self):
        return self.lstat()

    def is_symlink(self):
        return False

    def is_file(self):
        return self.path in self.files

    def is_dir(self):
        return self.path == str(ROOT)

    def open(self, mode):
        assert mode == "rb"
        return io.BytesIO(self.files[self.path])


class BundleTests(unittest.TestCase):
    def setUp(self):
        route = {"model_filename": FILENAME, "model_sha256": DIGEST, "context_length": 8192,
                 "gpu_layers": 0}
        self.config = config(models={"general": MODEL}, llama_cpp={"mode": "on", "models": {MODEL: route}},
                             _config_path=str(Path("/fixture/config.toml")))
        self.route = route
        self.doc = manifest(self.config, route)
        self.preset = self.doc["presets"][0]
        self.records = evidence(hardware_config=self.config)
        for key in ("installed", "qualifications", "host_results"):
            self.records[key][0].update({"model": MODEL, **self.preset["identity"]})
        for key in ("installed", "host_results"):
            self.records[key][0].update(runtime_version=RUNTIME, device="cpu")
        self.records["installed"][0]["size_bytes"] = len(RAW_MODEL)
        self.records["qualifications"][0]["dataset_hash"] = "6" * 64
        self.source = cfg.GenerationConfigSourceReceipt(
            paths=(Path("/fixture/defaults.toml"), Path("/fixture/config.toml"), Path("/fixture/config.runtime.toml")),
            layer_digests=("7" * 64, "8" * 64, REVISION), semantic_revision="9" * 64,
        )
        self.layers = [({}, value) for value in self.source.layer_digests]
        self.observed = {**self.preset["identity"], "model": MODEL, "runtime_version": RUNTIME,
                         "device": "cpu", "max_context_tokens": 8192,
                         "identity_source": "native_props_owned_process_and_hashed_gguf",
                         "model_path": str(ROOT / FILENAME)}
        self.files = {str(ROOT / FILENAME): RAW_MODEL}
        self.observations = {str(ROOT / FILENAME): (1, 20, len(RAW_MODEL), 10, 11, 12)}
        self.root = VirtualPath(ROOT, self.files, self.observations)
        self.runtime = SimpleNamespace(config=self.config, llama_config=self.config["llama_cpp"],
                                       _route_model_dir=lambda route: self.root,
                                       process_identity=lambda: OWNER, current_device=lambda: "none",
                                       launched_model_digest=lambda model: DIGEST)
        self.patches = [
            patch.object(capability, "host_instance_fingerprint", return_value="synthetic-host"),
            patch.object(capability, "load_capability_evidence", side_effect=lambda config: self.records),
            patch.object(cfg, "_read_generation_config_layer", side_effect=lambda path: self.layers[self.source.paths.index(path)]),
            patch.object(cfg, "_generation_config_semantic_revision", return_value=self.source.semantic_revision),
            patch.object(bundle, "model_file_stat_identity", side_effect=lambda path: self.observations[str(path)]),
            patch.object(trained_models, "Path", side_effect=lambda path: VirtualPath(path, self.files, self.observations)),
            patch.object(bundle, "verified_hash_manifest_receipt", side_effect=self.verify),
        ]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)

    def verify(self, root, hashes, *, identity):
        # Actual existing verifier reads only synthetic in-memory bytes. The
        # expensive platform file-identity observation is a fake here.
        verified = trained_models.verify_hash_manifest(root, hashes)
        observed = tuple((name, str(root / name), self.observations[str(root / name)]) for name in sorted(hashes))
        return verified, observed

    def load(self, doc=None):
        data, digest = raw(self.doc if doc is None else doc)
        return bundle.load_model_release_bundle(data, expected_sha256=digest)

    def test_release_manifest_accepts_selected_embedding_vision_and_max_roles(self):
        for role in ("embedding", "vision", "max"):
            with self.subTest(role=role):
                doc = deepcopy(self.doc)
                doc["presets"][0]["role"] = role
                self.assertEqual(self.load(doc).presets[0].role, role)

    def test_finetuned_bundle_requires_pinned_training_manifest_digest(self):
        doc = deepcopy(self.doc)
        doc["provenance"].update(training_kind="fine_tuned", training_manifest_sha256=None)
        with self.assertRaisesRegex(bundle.BundleError, "bundle_provenance_invalid"):
            self.load(doc)

        doc["provenance"]["training_manifest_sha256"] = "a" * 64
        parsed = self.load(doc)
        self.assertEqual(dict(parsed.provenance)["training_kind"], "fine_tuned")
        self.assertEqual(dict(parsed.provenance)["training_manifest_sha256"], "a" * 64)

    def test_v2_bundle_requires_explicit_training_provenance(self):
        doc = deepcopy(self.doc)
        doc["provenance"].pop("training_kind")
        doc["provenance"].pop("training_manifest_sha256")
        with self.assertRaisesRegex(bundle.BundleError, "bundle_provenance_invalid"):
            self.load(doc)

    def test_malformed_schema_type_is_rejected_with_bundle_error(self):
        doc = deepcopy(self.doc)
        doc["schema"] = []
        with self.assertRaisesRegex(bundle.BundleError, "bundle_schema_invalid"):
            self.load(doc)

    def test_legacy_bundle_without_training_fields_remains_readable(self):
        doc = deepcopy(self.doc)
        doc["schema"] = "hub-model-bundle/1"
        doc["provenance"].pop("training_kind")
        doc["provenance"].pop("training_manifest_sha256")
        parsed = self.load(doc)
        self.assertNotIn("training_kind", dict(parsed.provenance))

    def inspect(self, *, doc=None, **changes):
        data, digest = raw(self.doc if doc is None else doc)
        return bundle.inspect_managed_gguf_bundle(data, expected_sha256=digest, preset_id=self.preset["preset_id"],
            **({"runtime": self.runtime, "config_source": self.source,
                "expected_runtime_revision": REVISION, "observed_execution": self.observed,
                "observed_owner_identity": OWNER} | changes))

    def test_max_role_cannot_be_qualified_by_llama_inspector(self):
        doc = deepcopy(self.doc)
        doc["presets"][0]["role"] = "max"
        with self.assertRaisesRegex(bundle.BundleError, "bundle_role_mismatch"):
            self.inspect(doc=doc)

    def test_max_release_members_stage_into_shared_cas_without_activation(self):
        import tempfile

        from local_ai_hub.managed_artifact_store import ManagedArtifactStore

        doc = deepcopy(self.doc)
        doc["presets"][0]["role"] = "max"
        data, digest = raw(doc)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / FILENAME
            source.write_bytes(RAW_MODEL)
            store = ManagedArtifactStore(root / "cas")
            receipt = bundle.stage_model_release_bundle_members(
                data, expected_sha256=digest, source_locations={FILENAME: str(source)},
                artifact_store=store,
            )
            cached = store.find_verified_artifact(
                FILENAME, expected_sha256=DIGEST, size_bytes=len(RAW_MODEL),
            )
            self.assertEqual(cached.path.read_bytes(), RAW_MODEL)
            self.assertEqual(receipt["manifest_sha256"], digest)
            self.assertEqual(receipt["status"], "content_verified_pending_local_qualification")
            self.assertFalse(receipt["qualification_verified"])
            self.assertFalse(receipt["activation_allowed"])

    def test_bundle_stage_capacity_is_preflighted_before_import(self):
        import tempfile

        import local_ai_hub.managed_artifact_store as store_module
        from local_ai_hub.managed_artifact_store import ManagedArtifactStore

        data, digest = raw(self.doc)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / FILENAME
            source.write_bytes(RAW_MODEL)
            store = ManagedArtifactStore(root / "cas")
            with patch.object(store_module.shutil, "disk_usage", return_value=SimpleNamespace(free=0)):
                with self.assertRaisesRegex(bundle.BundleError, "bundle_member_stage_preflight_failed"):
                    bundle.stage_model_release_bundle_members(
                        data, expected_sha256=digest, source_locations={FILENAME: str(source)},
                        artifact_store=store,
                    )
            self.assertIsNone(store.find_verified_artifact(
                FILENAME, expected_sha256=DIGEST, size_bytes=len(RAW_MODEL),
            ))

    def test_owner_pinned_manifest_and_hardware_selection(self):
        result = self.load()
        preset, wanted = bundle.select_bundle_members(result, preset_id="cpu-reference",
            hardware_fingerprint=capability.current_hardware_fingerprint(self.config))
        self.assertEqual(preset.model, MODEL)
        self.assertEqual([member.sha256 for member in wanted], [DIGEST])
        self.assertEqual(wanted[0].size_bytes, len(RAW_MODEL))
        data, digest = raw(self.doc)
        for altered in (data + b" ", data.replace(b"fixture-v1", b"fixture-v2")):
            with self.assertRaisesRegex(bundle.BundleError, "bundle_digest_mismatch"):
                bundle.load_model_release_bundle(altered, expected_sha256=digest)
        noncanonical = data + b" "
        with self.assertRaisesRegex(bundle.BundleError, "bundle_not_canonical"):
            bundle.load_model_release_bundle(noncanonical, expected_sha256=hashlib.sha256(noncanonical).hexdigest())
        with self.assertRaisesRegex(bundle.BundleError, "hardware"):
            bundle.select_bundle_members(result, preset_id="cpu-reference", hardware_fingerprint="6" * 64)

    def test_multiple_hardware_presets_reuse_same_member_without_duplicate_bytes(self):
        second = deepcopy(self.preset)
        second.update(preset_id="other-host", hardware_fingerprint="7" * 64)
        doc = deepcopy(self.doc)
        doc["presets"].append(second)
        parsed = self.load(doc)
        for preset_id, fingerprint in ((self.preset["preset_id"], self.preset["hardware_fingerprint"]),
                                       ("other-host", "7" * 64)):
            picked, wanted = bundle.select_bundle_members(parsed, preset_id=preset_id,
                                                           hardware_fingerprint=fingerprint)
            self.assertEqual(picked.preset_id, preset_id)
            self.assertEqual(len(wanted), 1)
            self.assertEqual(wanted[0].sha256, DIGEST)
        self.assertEqual(len(parsed.members), 1)
        with self.assertRaisesRegex(bundle.BundleError, "hardware"):
            bundle.select_bundle_members(parsed, preset_id="other-host",
                                          hardware_fingerprint=self.preset["hardware_fingerprint"])

    def test_actual_file_card_scope_requires_the_existing_preprocess_contract(self):
        from local_ai_hub.preprocess_contract import FILE_CARD_OUTPUT_SCHEMA_ID, FILE_CARD_PROMPT_VERSION, FILE_CARD_SYSTEM
        contract = hashlib.sha256(FILE_CARD_SYSTEM.encode()).hexdigest()
        self.config["preprocessing"] = {"model": MODEL}
        self.preset.update(role="preprocessing", task_kind="preprocess", purpose="file_card", domain="code")
        self.preset["identity"]["prompt_contract"] = contract
        self.observed["prompt_contract"] = contract
        for key in ("installed", "qualifications", "host_results"):
            self.records[key][0]["prompt_contract"] = contract
        for key in ("qualifications", "host_results"):
            self.records[key][0].update(task_kind="preprocess", purpose="file_card", domain="code",
                output_schema_id=FILE_CARD_OUTPUT_SCHEMA_ID, prompt_contract_id=FILE_CARD_PROMPT_VERSION)
        self.assertEqual(self.inspect().preset_id, self.preset["preset_id"])
        self.records["qualifications"][0]["prompt_contract_id"] = "stale"
        with self.assertRaisesRegex(bundle.BundleError, "host_qualification"):
            self.inspect()

    def test_manifest_unsafe_or_inconsistent_metadata_is_refused(self):
        edits = [
            (("artifacts", 0, "filename"), "../../evil.gguf"),
            (("artifacts", 0, "filename"), "CON.gguf"),
            (("artifacts", 0, "filename"), "C:evil.gguf"),
            (("artifacts", 0, "sha256"), "F" * 64),
            (("artifacts", 0, "size_bytes"), True),
            (("artifacts", 0, "revision"), "main"),
            (("artifacts", 0, "repository"), "Fixture/../../bad"),
            (("presets", 0, "identity", "model_digest"), "0" * 64),
            (("presets", 0, "hardware_fingerprint"), None),
            (("presets", 0, "runtime_version"), "unpinned-runtime"),
            (("presets", 0, "max_context_tokens"), False),
            (("presets", 0, "max_output_tokens"), 8192),
            (("presets", 0, "draft_filename"), "missing.gguf"),
            (("presets", 0, "role"), "reranking"),
            (("presets", 0, "task_kind"), "embedding"),
            (("presets", 0, "modality"), "audio"),
            (("presets", 0, "receipt_id"), ""),
            (("provenance", "adapter_sha256"), "unknown"),
            (("provenance", "base_revision"), "main"),
        ]
        for path, value in edits:
            with self.subTest(path=path):
                bad = deepcopy(self.doc)
                row = bad
                for part in path[:-1]:
                    row = row[part]
                row[path[-1]] = value
                with self.assertRaises(bundle.BundleError):
                    self.load(bad)
        for bad in (self.doc | {"green": True},
                    self.doc | {"artifacts": self.doc["artifacts"] * 2},
                    self.doc | {"presets": self.doc["presets"] * 2}):
            with self.assertRaises(bundle.BundleError):
                self.load(bad)
        data, _ = raw(self.doc)
        duplicate = data.replace(b'{"artifacts":', b'{"release":"duplicate","artifacts":', 1)
        with self.assertRaises(bundle.BundleError):
            bundle.load_model_release_bundle(duplicate, expected_sha256=hashlib.sha256(duplicate).hexdigest())

    def test_actual_local_capability_manifest_and_managed_identity_required(self):
        result = self.inspect()
        self.assertEqual(result.manifest_sha256, raw(self.doc)[1])
        self.assertEqual(result.runtime_revision, REVISION)
        self.assertEqual(result.capability_generation_id, capability.load_execution_manifest(self.config)["generation_id"])
        self.assertFalse(hasattr(result, "activated"))
        mutations = [
            ("model_digest", "1" * 64), ("execution_settings_hash", "2" * 64),
            ("model_path", str(ROOT / "wrong.gguf")), ("runtime_version", RUNTIME + "x"),
            ("device", "CUDA0"), ("max_context_tokens", 4096), ("identity_source", "unverified"),
        ]
        for field, value in mutations:
            with self.subTest(field=field), self.assertRaisesRegex(bundle.BundleError, "native_identity"):
                self.inspect(observed_execution={**self.observed, field: value})
        for bad_owner in ((11, 43), (True, 42), None):
            with self.assertRaisesRegex(bundle.BundleError, "native_identity"):
                self.inspect(observed_owner_identity=bad_owner)
        self.runtime.launched_model_digest = lambda model: None
        with self.assertRaisesRegex(bundle.BundleError, "native_identity"):
            self.inspect()

    def test_config_qualification_and_hardware_drift_are_fail_closed(self):
        with self.assertRaises(cfg.GenerationConfigReceiptError):
            self.inspect(expected_runtime_revision="0" * 64)
        self.layers[2] = ({}, "0" * 64)
        with self.assertRaises(cfg.GenerationConfigReceiptError):
            self.inspect()
        self.layers[2] = ({}, REVISION)
        self.route["gpu_layers"] = 1
        with self.assertRaisesRegex(bundle.BundleError, "config_route"):
            self.inspect()
        self.route["gpu_layers"] = 0
        self.config["models"]["general"] = "other"
        with self.assertRaisesRegex(bundle.BundleError, "role_mismatch"):
            self.inspect()
        self.config["models"]["general"] = MODEL
        self.config["_hardware"]["ram"]["total_gb"] = 64
        with self.assertRaisesRegex(bundle.BundleError, "hardware_mismatch"):
            self.inspect()
        self.config["_hardware"]["ram"]["total_gb"] = 16
        for section, key, value in [
            ("qualifications", "operator_reviewed", False),
            ("qualifications", "passed", False),
            ("qualifications", "revoked", True),
            ("qualifications", "receipt_id", "other"),
            ("qualifications", "dataset_hash", "0" * 64),
            ("host_results", "measured", False),
            ("host_results", "hardware_fingerprint", "0" * 64),
            ("host_results", "runtime_version", "other"),
            ("host_results", "max_context_tokens", 4096),
            ("installed", "identity_verified", False),
        ]:
            with self.subTest(section=section, key=key):
                record = self.records[section][0]
                previous = dict(record)
                record[key] = value
                try:
                    with self.assertRaisesRegex(bundle.BundleError, "host_qualification"):
                        self.inspect()
                finally:
                    record.clear()
                    record.update(previous)

    def test_actual_member_hash_tamper_and_missing_identity_are_refused(self):
        self.files[str(ROOT / FILENAME)] = b"x" * len(RAW_MODEL)
        with self.assertRaisesRegex(bundle.BundleError, "members_unverified"):
            self.inspect()
        self.files[str(ROOT / FILENAME)] = RAW_MODEL
        with patch.object(bundle, "verified_hash_manifest_receipt", return_value=({FILENAME:DIGEST}, None)):
            with self.assertRaisesRegex(bundle.BundleError, "observation_changed"):
                self.inspect()
        self.files[str(ROOT / FILENAME)] = RAW_MODEL + b"!"
        with self.assertRaisesRegex(bundle.BundleError, "member_identity"):
            self.inspect()

    def test_file_identity_and_capability_generation_cannot_drift_mid_inspection(self):
        original = self.observations[str(ROOT / FILENAME)]
        def changed(root, hashes, *, identity):
            result = self.verify(root, hashes, identity=identity)
            self.observations[str(ROOT / FILENAME)] = (*original[:-1], original[-1] + 1)
            return result
        with patch.object(bundle, "verified_hash_manifest_receipt", side_effect=changed):
            with self.assertRaisesRegex(bundle.BundleError, "observation_changed"):
                self.inspect()
        self.observations[str(ROOT / FILENAME)] = original
        stale = deepcopy(self.records)
        stale["qualifications"][0]["revoked"] = True
        with patch.object(capability, "load_capability_evidence", side_effect=[self.records, stale]):
            with self.assertRaisesRegex(bundle.BundleError, "qualification_changed"):
                self.inspect()
        self.runtime.process_identity = lambda: OWNER
        with patch.object(self.runtime, "process_identity", side_effect=[OWNER, (11, 43)]):
            with self.assertRaisesRegex(bundle.BundleError, "qualification_changed"):
                self.inspect()

    def test_unqualified_gpu_preset_is_not_accidentally_treated_as_cpu_proof(self):
        self.preset["identity"]["provider"] = "llama.cpp-cuda"
        with patch.object(bundle, "_verify_members") as verify:
            with self.assertRaisesRegex(bundle.BundleError, "native_qualification_unavailable"):
                self.inspect()
            verify.assert_not_called()

    def test_draft_metadata_can_select_but_never_certifies_speculation(self):
        self.route.update(spec_draft_model_filename=DRAFT, spec_draft_model_sha256=DRAFT_DIGEST)
        doc = manifest(self.config, self.route, draft=True)
        preset, wanted = bundle.select_bundle_members(self.load(doc), preset_id="cpu-reference",
            hardware_fingerprint=capability.current_hardware_fingerprint(self.config))
        self.assertEqual(preset.draft_filename, DRAFT)
        self.assertEqual({row.sha256 for row in wanted}, {DIGEST, DRAFT_DIGEST})
        with patch.object(bundle, "_verify_members") as verify:
            with self.assertRaisesRegex(bundle.BundleError, "draft_native_qualification_unavailable"):
                self.inspect(doc=doc)
            verify.assert_not_called()

    def test_cpu_nonspec_current_owner_route_contract(self):
        for changes in ({"spec_type": "draft-mtp"}, {"spec_type": "ngram-simple"},
                        {"spec_type": "draft-dflash2"}, {"spec_type": ""}, {"spec_type": None},
                        {"spec_type": False}, {"gpu_layers": 99}, {"gpu_layers": True},
                        {"gpu_layers": False}, {"gpu_layers": "0"}, {"gpu_layers": -1},
                        {"spec_draft_model_filename": ""}, {"spec_draft_model_sha256": ""}):
            with self.subTest(changes=changes):
                original = dict(self.route)
                self.route.update(changes)
                doc = manifest(self.config, self.route)
                try:
                    with patch.object(bundle, "_verify_members") as verify:
                        with self.assertRaises(bundle.BundleError):
                            self.inspect(doc=doc)
                        verify.assert_not_called()
                finally:
                    self.route.clear()
                    self.route.update(original)
        for layers in (None, 0):
            for spec_present in (True, False):
                self.route["gpu_layers"] = layers
                if spec_present:
                    self.route["spec_type"] = "none"
                else:
                    self.route.pop("spec_type", None)
                self.assertIsInstance(self.inspect(doc=manifest(self.config, self.route)),
                                      bundle.QualifiedBundleCandidate)
        self.route.pop("gpu_layers")
        self.assertIsInstance(self.inspect(doc=manifest(self.config, self.route)),
                              bundle.QualifiedBundleCandidate)
        for device in (None, "CUDA0", "SYCL0", False):
            with self.subTest(device=device), patch.object(self.runtime, "current_device", return_value=device):
                with patch.object(bundle, "_verify_members") as verify:
                    with self.assertRaisesRegex(bundle.BundleError, "native_identity"):
                        self.inspect(doc=manifest(self.config, self.route))
                    verify.assert_not_called()
        with patch.object(self.runtime, "current_device", side_effect=["none", "CUDA0"]):
            with self.assertRaisesRegex(bundle.BundleError, "qualification_changed"):
                self.inspect(doc=manifest(self.config, self.route))

    def test_route_role_hardware_and_source_revalidated_after_last_callbacks(self):
        route = self.route
        initial_route = dict(route)
        config = self.config
        llama = self.runtime.llama_config
        initial_roles = dict(config["models"])
        initial_hardware = deepcopy(config["_hardware"])
        def restore():
            self.runtime.config = config
            self.runtime.llama_config = llama
            config["llama_cpp"] = llama
            llama["models"][MODEL] = route
            config["models"] = dict(initial_roles)
            config["_hardware"] = deepcopy(initial_hardware)
            route.clear()
            route.update(initial_route)
        for field, value in (("gpu_layers", 99), ("spec_type", "draft-mtp"),
                             ("model_dir", "/another-fixture-root")):
            def drift(root, hashes, *, identity):
                receipt = self.verify(root, hashes, identity=identity)
                route[field] = value
                return receipt
            try:
                with self.subTest(field=field), patch.object(bundle, "verified_hash_manifest_receipt", side_effect=drift):
                    with self.assertRaises(bundle.BundleError):
                        self.inspect()
            finally:
                restore()
        for change in (
                lambda: config["models"].update(general="some-other-model"),
                lambda: config["_hardware"]["ram"].update(total_gb=64),
                lambda: setattr(self.runtime, "config", dict(config)),
                lambda: llama["models"].update({MODEL:dict(route)}),
                lambda: config.update(models=None)):
            calls = 0
            def during_final_owner(model):
                nonlocal calls
                calls += 1
                if calls == 2:
                    change()
                return DIGEST
            try:
                with patch.object(self.runtime, "launched_model_digest", side_effect=during_final_owner):
                    with self.assertRaises(bundle.BundleError):
                        self.inspect()
                self.assertEqual(calls, 2)
            finally:
                restore()
        calls = 0
        def during_last_evidence(config):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.layers[2] = ({}, "0" * 64)
            return self.records
        with patch.object(capability, "load_capability_evidence", side_effect=during_last_evidence):
            with self.assertRaises(cfg.GenerationConfigReceiptError):
                self.inspect()
        self.assertEqual(calls, 2)
        self.layers[2] = ({}, REVISION)
        calls = 0
        def during_final_owner_revision(model):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.layers[2] = ({}, "0" * 64)
            return DIGEST
        with patch.object(self.runtime, "launched_model_digest", side_effect=during_final_owner_revision):
            with self.assertRaises(cfg.GenerationConfigReceiptError):
                self.inspect()
        self.assertEqual(calls, 2)

    def test_rollback_fences_unknown_owner_revision_and_dispatch(self):
        fence = bundle.BundleActivationFence("1"*64, raw(self.doc)[1], "2"*64, "3"*64)
        receipt = {"activation_id":fence.activation_id, "manifest_sha256":fence.manifest_sha256,
                   "runtime_revision":fence.attempted_revision, "status":"failed", "owned":True,
                   "settled":True, "outcome_unknown":False, "generation_dispatched":False}
        args = {"current_revision":fence.attempted_revision, "current_manifest_sha256":fence.manifest_sha256,
                "terminal_receipt":receipt}
        self.assertEqual(bundle.rollback_revision(fence, **args), fence.before_revision)
        for field, value in [("owned", False), ("settled", False), ("status", "pending"),
                             ("outcome_unknown", None), ("outcome_unknown", True),
                             ("generation_dispatched", True), ("generation_dispatched", 0),
                             ("activation_id", "0"*64), ("runtime_revision", "0"*64)]:
            with self.subTest(field=field), self.assertRaisesRegex(bundle.BundleError, "outcome_unproven"):
                bundle.rollback_revision(fence, **(args | {"terminal_receipt":receipt | {field:value}}))
        for field in ("current_revision", "current_manifest_sha256"):
            with self.assertRaisesRegex(bundle.BundleError, "revision_conflict"):
                bundle.rollback_revision(fence, **(args | {field:"0"*64}))
