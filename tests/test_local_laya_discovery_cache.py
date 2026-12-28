"""Process-local Laya discovery proofs must stay bound to the exact read."""
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from local_ai_hub import model_file_identity, trained_models


IDENTITY_REPO = "Harfusha/local-ai-hub-laya-run-expanded"
FILES = {
    "rl_agent_config.json": b'{"fixture":true}',
    "model.safetensors": b"a" * (8 * 1024 * 1024 + 17),
    "tokenizer/tokenizer.json": b'{"fixture":"tokenizer"}',
    "encoder/config.json": b'{"fixture":"encoder"}',
    "tokenizer/tokenizer_config.json": b'{"fixture":"config"}',
}
TOTAL_BYTES = sum(map(len, FILES.values()))


class _CountedReads:
    def __init__(self, path, source, counter):
        self.path, self.source, self.counter = path, source, counter

    def __enter__(self):
        self.source.__enter__()
        return self

    def __exit__(self, *exc):
        return self.source.__exit__(*exc)

    def fileno(self):
        return self.source.fileno()

    def read(self, size=-1):
        block = self.source.read(size)
        self.counter.bytes += len(block)
        if block and self.counter.after_read is not None:
            self.counter.after_read(self.path)
        return block


class _ReadCounter:
    def __init__(self, root, after_read=None):
        self.root, self.after_read = root, after_read
        self.original = Path.open
        self.opens = self.bytes = 0

    def open(self, path, mode="r", *args, **kwargs):
        source = self.original(path, mode, *args, **kwargs)
        if mode == "rb" and path.is_relative_to(self.root):
            self.opens += 1
            return _CountedReads(path, source, self)
        return source

    def install(self):
        return patch.object(Path, "open", lambda p, *a, **k: self.open(p, *a, **k))


class LocalLayaDiscoveryCacheTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "local-fixture"
        self.root.mkdir()
        for relative, data in FILES.items():
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        cache = patch.object(
            model_file_identity, "MODEL_VERIFICATION_CACHE",
            model_file_identity.ProcessModelVerificationCache(),
        )
        cache.start()
        self.addCleanup(cache.stop)

    def resolve(self, **fields):
        return trained_models.resolve_laya_checkpoint(
            {"checkpoint_path": str(self.root), **fields}, {},
        )

    def receipt(self, resolved, identity=None):
        path, revision, hashes = resolved
        return trained_models.verified_hash_manifest_receipt(
            path, hashes, identity=identity or (IDENTITY_REPO, revision),
        )

    def replace_weight(self):
        weight = self.root / "model.safetensors"
        info = weight.stat()
        replacement = self.root / "replacement"
        replacement.write_bytes(b"b" * len(FILES["model.safetensors"]))
        os.utime(replacement, ns=(info.st_atime_ns, info.st_mtime_ns))
        os.replace(replacement, weight)

    def test_complete_unpinned_local_discovery_reads_each_payload_once(self):
        # A filesystem without the native change-time witness must not cache.
        try:
            model_file_identity.model_file_stat_identity(self.root / "model.safetensors")
        except model_file_identity.ModelFileChangeTimeUnavailable:
            self.skipTest("reliable filesystem change-time witness unavailable")
        counter = _ReadCounter(self.root)
        with counter.install():
            resolved = self.resolve()
            self.assertEqual((5, TOTAL_BYTES), (counter.opens, counter.bytes))
            proof, observed = self.receipt(resolved)
            self.assertEqual((5, TOTAL_BYTES), (counter.opens, counter.bytes))
        expected = {name: hashlib.sha256(data).hexdigest() for name, data in FILES.items()}
        self.assertEqual((str(self.root), self.root.name, expected), resolved)
        self.assertEqual(expected, proof)
        self.assertEqual(trained_models.observe_hash_manifest(self.root, expected), observed)

    def test_partial_optional_inventory_keeps_independent_verification(self):
        removed = ("encoder/config.json", "tokenizer/tokenizer_config.json")
        for relative in removed:
            (self.root / relative).unlink()
        counter = _ReadCounter(self.root)
        with counter.install():
            resolved = self.resolve()
            self.assertEqual(3, counter.opens)
            proof, _ = self.receipt(resolved)
        self.assertEqual(set(FILES) - set(removed), set(proof))
        self.assertEqual(6, counter.opens)

    def test_late_optional_file_does_not_seed_discovery(self):
        optional = self.root / "tokenizer/tokenizer_config.json"
        optional.unlink()
        def add_optional(path):
            if path.name == "model.safetensors" and not optional.exists():
                optional.write_bytes(FILES["tokenizer/tokenizer_config.json"])
        counter = _ReadCounter(self.root, add_optional)
        with counter.install():
            resolved = self.resolve()
            self.assertEqual(set(FILES), set(resolved[2]))
            self.receipt(resolved)
        self.assertEqual((10, TOTAL_BYTES * 2), (counter.opens, counter.bytes))

    def test_unavailable_strong_observation_does_not_seed(self):
        counter = _ReadCounter(self.root)
        with patch.object(
            model_file_identity, "model_file_stat_identity",
            side_effect=model_file_identity.ModelFileChangeTimeUnavailable("fixture"),
        ), counter.install():
            resolved = self.resolve()
            proof, observed = self.receipt(resolved)
        self.assertEqual(resolved[2], proof)
        self.assertIsNone(observed)
        self.assertEqual((10, TOTAL_BYTES * 2), (counter.opens, counter.bytes))

    def test_replaced_same_size_same_mtime_after_discovery_rechecks_content(self):
        resolved = self.resolve()
        self.replace_weight()
        counter = _ReadCounter(self.root)
        with counter.install(), self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.receipt(resolved)
        self.assertGreater(counter.bytes, 8 * 1024 * 1024)

    def test_replaced_while_discovery_descriptor_is_open_does_not_seed(self):
        changed = False
        def replace(path):
            nonlocal changed
            if path.name == "model.safetensors" and not changed:
                changed = True
                try:
                    self.replace_weight()
                except PermissionError:
                    self.skipTest("open descriptor cannot be replaced on this filesystem")
        counter = _ReadCounter(self.root, replace)
        with counter.install():
            resolved = self.resolve()
            self.assertTrue(changed)
            self.assertEqual(hashlib.sha256(FILES["model.safetensors"]).hexdigest(), resolved[2]["model.safetensors"])
            before = counter.bytes
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                self.receipt(resolved)
        self.assertGreater(counter.bytes - before, 8 * 1024 * 1024)

    def test_seed_observation_mismatch_does_not_mask_later_validation(self):
        try:
            model_file_identity.model_file_stat_identity(self.root / "model.safetensors")
        except model_file_identity.ModelFileChangeTimeUnavailable:
            self.skipTest("reliable filesystem change-time witness unavailable")
        observed = trained_models.observe_hash_manifest
        replaced = False
        def replace_before_observation(directory, hashes):
            nonlocal replaced
            if not replaced:
                replaced = True
                self.replace_weight()
            return observed(directory, hashes)
        with patch.object(trained_models, "observe_hash_manifest", replace_before_observation):
            resolved = self.resolve()
        self.assertTrue(replaced)
        with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
            self.receipt(resolved)

    def test_explicit_configured_pins_do_not_hash_at_discovery(self):
        expected = {name: hashlib.sha256(data).hexdigest() for name, data in FILES.items()}
        counter = _ReadCounter(self.root)
        with counter.install():
            resolved = self.resolve(expected_sha256=expected)
            self.assertEqual((0, 0), (counter.opens, counter.bytes))
            self.receipt(resolved)
        self.assertEqual((5, TOTAL_BYTES), (counter.opens, counter.bytes))

    def test_other_role_identity_does_not_reuse_local_discovery_proof(self):
        counter = _ReadCounter(self.root)
        with counter.install():
            resolved = self.resolve()
            self.receipt(resolved, identity=(IDENTITY_REPO, "other-revision"))
        self.assertEqual((10, TOTAL_BYTES * 2), (counter.opens, counter.bytes))

    def test_unpinned_hf_selection_keeps_independent_verification(self):
        revision = "f" * 40
        checkpoint = self.root / "snapshots" / revision
        checkpoint.mkdir(parents=True)
        for relative in FILES:
            source, target = self.root / relative, checkpoint / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            source.replace(target)
        counter = _ReadCounter(self.root)
        with patch.object(
            trained_models, "resolve_runtime_trained_model", return_value=checkpoint,
        ), counter.install():
            resolved = trained_models.resolve_laya_checkpoint({"hf_repo_id": IDENTITY_REPO}, {})
            self.assertEqual((str(checkpoint), revision), resolved[:2])
            self.receipt(resolved)
        self.assertEqual((10, TOTAL_BYTES * 2), (counter.opens, counter.bytes))

    def test_external_file_link_still_refused_before_hashing(self):
        outside = self.root.parent / "outside"
        outside.write_bytes(b"foreign fixture")
        path = self.root / "model.safetensors"
        path.unlink()
        try:
            path.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("fixture symlink creation unavailable")
        counter = _ReadCounter(self.root)
        with counter.install(), self.assertRaisesRegex(ValueError, "external file link"):
            self.resolve()
        self.assertEqual(1, counter.opens)  # sorted encoder config precedes weight
