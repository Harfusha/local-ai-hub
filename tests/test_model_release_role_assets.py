"""Synthetic no-copy text/vision asset binding tests; no real filesystem."""
from copy import deepcopy
import hashlib
import io
import json
from pathlib import PurePosixPath
import stat
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from local_ai_hub import model_release_bundle as bundle
from local_ai_hub import model_release_role_assets as roles
from local_ai_hub import trained_models


def raw(doc):
    value = json.dumps(doc, sort_keys=True, ensure_ascii=False,
                       separators=(",", ":"), allow_nan=False).encode("utf-8")
    return value, hashlib.sha256(value).hexdigest()


def member(kind, name, content, repository="Fixture/shared", revision="a" * 40):
    return {"kind": kind, "filename": name, "sha256": hashlib.sha256(content).hexdigest(),
            "size_bytes": len(content), "repository": repository, "revision": revision}


TARGET = member("model", "target.gguf", b"fixture-target")
DRAFT = member("draft", "draft.gguf", b"fixture-draft", "Fixture/draft", "b" * 40)
PROJECTOR = member("projector", "projector.gguf", b"fixture-vision")
T, D, P = [item["sha256"] for item in (TARGET, DRAFT, PROJECTOR)]
TEXT = {"profile_id": "text-cuda", "logical_model": "fixture:text", "modality": "text",
        "hardware_fingerprint": "c" * 64, "execution_profile_sha256": "d" * 64,
        "target_sha256": T, "draft_sha256": D, "projector_sha256": None}
VISION = {**TEXT, "profile_id": "vision-cuda", "logical_model": "fixture:vision",
          "modality": "vision", "execution_profile_sha256": "e" * 64,
          "draft_sha256": None, "projector_sha256": P}
PLAIN = {**TEXT, "profile_id": "plain-cpu", "hardware_fingerprint": "f" * 64,
         "execution_profile_sha256": "1" * 64, "draft_sha256": None}


class VirtualPath:
    def __init__(self, value, fs):
        self.value = PurePosixPath(str(value))
        self.fs = fs

    def __str__(self):
        return str(self.value)

    def __eq__(self, other):
        return isinstance(other, VirtualPath) and self.value == other.value

    def __truediv__(self, name):
        return VirtualPath(self.value / name, self.fs)

    @property
    def name(self):
        return self.value.name

    @property
    def parent(self):
        return VirtualPath(self.value.parent, self.fs)

    def is_absolute(self):
        return self.value.is_absolute()

    def resolve(self, strict=True):
        target = self.fs.aliases.get(str(self), str(self))
        if strict and target not in self.fs.roots and target not in self.fs.files:
            raise FileNotFoundError("virtual")
        return VirtualPath(target, self.fs)

    def is_symlink(self):
        return str(self) in self.fs.aliases

    def lstat(self):
        self.fs.metadata.append(str(self))
        if str(self) in self.fs.aliases:
            return SimpleNamespace(st_mode=stat.S_IFLNK, st_dev=1, st_ino=90, st_file_attributes=0)
        if str(self) in self.fs.roots:
            return SimpleNamespace(st_mode=stat.S_IFDIR, st_dev=1, st_ino=self.fs.roots[str(self)],
                                   st_file_attributes=0)
        if str(self) not in self.fs.files:
            raise FileNotFoundError("virtual")
        return SimpleNamespace(st_mode=stat.S_IFREG, st_dev=1, st_ino=self.fs.ids[str(self)][1],
                               st_size=len(self.fs.files[str(self)]),
                               st_file_attributes=0x400 if str(self) in self.fs.reparse else 0)

    def is_dir(self):
        return str(self) in self.fs.roots

    def is_file(self):
        return str(self) in self.fs.files

    def open(self, mode):
        assert mode == "rb"
        self.fs.reads.append(str(self))
        return io.BytesIO(self.fs.files[str(self)])


class RoleAssetTests(unittest.TestCase):
    def setUp(self):
        self.doc = {"schema": roles.SCHEMA, "release": "fixture-v1",
                    "artifacts": [deepcopy(TARGET), deepcopy(DRAFT), deepcopy(PROJECTOR)],
                    "profiles": [deepcopy(TEXT), deepcopy(VISION), deepcopy(PLAIN)]}
        self.locations = {T: "/shared/target.gguf", D: "/research/draft.gguf",
                          P: "/research/projector.gguf"}
        self.roots = {"/shared": 10, "/research": 11}
        self.files = dict(zip(self.locations.values(), (b"fixture-target", b"fixture-draft", b"fixture-vision")))
        self.ids = {name: (1, index + 20, len(content), 10, 11, 12)
                    for index, (name, content) in enumerate(self.files.items())}
        self.aliases = {}
        self.reparse = set()
        self.reads, self.metadata, self.verify_calls = [], [], []
        self.after_verify = lambda root, hashes: None
        self.observed = True
        for item in (
            patch.object(roles, "Path", side_effect=lambda path: VirtualPath(path, self)),
            patch.object(trained_models, "Path", side_effect=lambda path: VirtualPath(path, self)),
            patch.object(bundle, "model_file_stat_identity", side_effect=lambda path: self.ids[str(path)]),
            patch.object(bundle, "verified_hash_manifest_receipt", side_effect=self.verify),
        ):
            item.start()
            self.addCleanup(item.stop)

    def verify(self, root, hashes, *, identity):
        self.verify_calls.extend(hashes.items())
        verified = trained_models.verify_hash_manifest(root, hashes)
        observed = tuple((name, str(root / name), self.ids[str(root / name)]) for name in sorted(hashes))
        self.after_verify(root, hashes)
        return verified, observed if self.observed else None

    def inspect(self, ids=("text-cuda", "vision-cuda"), *, document=None, locations=None):
        data, digest = raw(self.doc if document is None else document)
        return roles.inspect_role_assets(data, expected_sha256=digest, profile_ids=ids,
                                         locations=self.locations if locations is None else locations)

    def assert_hold(self, candidate, missing):
        self.assertFalse(candidate.assets_complete)
        self.assertEqual(candidate.missing_or_unverified, missing)
        self.assertFalse(candidate.execution_ready)
        self.assertFalse(candidate.promotion_allowed)

    def test_two_profiles_one_target_one_verification_each(self):
        text, vision = self.inspect()
        self.assertTrue(text.assets_complete and vision.assets_complete)
        self.assertIs(text.assets[0], vision.assets[0])
        self.assertNotEqual(text.profile.binding_sha256, vision.profile.binding_sha256)
        self.assertEqual([x.member.kind for x in text.assets], ["model", "draft"])
        self.assertEqual([x.member.kind for x in vision.assets], ["model", "projector"])
        self.assertEqual(self.reads, list(self.locations.values()))
        self.assertEqual(len(self.verify_calls), 3)
        self.assertFalse(text.execution_ready or vision.promotion_allowed)

    def test_projector_absent_wrong_or_unverified_holds_only_vision(self):
        good = self.files[self.locations[P]]
        cases = ("not supplied", "missing", "hash", "size", "link", "reparse")
        for case in cases:
            with self.subTest(case=case):
                loc = dict(self.locations)
                self.files[self.locations[P]] = good
                self.aliases.clear()
                self.reparse.clear()
                if case == "not supplied":
                    del loc[P]
                elif case == "missing":
                    del self.files[self.locations[P]]
                elif case == "hash":
                    self.files[self.locations[P]] = b"X" * len(good)
                elif case == "size":
                    self.files[self.locations[P]] = b"X"
                elif case == "link":
                    self.aliases[self.locations[P]] = self.locations[T]
                elif case == "reparse":
                    self.reparse.add(self.locations[P])
                text, vision = self.inspect(locations=loc)
                self.assertTrue(text.assets_complete)
                self.assert_hold(vision, (P,))

    def test_text_selection_never_probes_projector_and_no_implicit_fallback(self):
        text, = self.inspect(("text-cuda",))
        self.assertTrue(text.assets_complete)
        self.assertNotIn(self.locations[P], self.metadata)
        self.assertNotIn(self.locations[P], self.reads)
        del self.files[self.locations[D]]
        text, vision = self.inspect()
        self.assert_hold(text, (D,))
        self.assertTrue(vision.assets_complete)
        plain, = self.inspect(("plain-cpu",))
        self.assertTrue(plain.assets_complete)
        self.assertEqual(plain.profile.profile_id, "plain-cpu")
        self.assertEqual([x.member.kind for x in plain.assets], ["model"])

    def test_wrong_target_holds_both_and_unknown_stat_holds_all(self):
        good = self.files[self.locations[T]]
        self.files[self.locations[T]] = b"X" * len(good)
        text, vision = self.inspect()
        self.assert_hold(text, (T,))
        self.assert_hold(vision, (T,))
        self.files[self.locations[T]] = good
        self.observed = False
        text, vision = self.inspect()
        self.assert_hold(text, (T, D))
        self.assert_hold(vision, (T, P))

    def test_late_target_observation_drift_holds_both(self):
        def drift(root, hashes):
            if PROJECTOR["filename"] in hashes:
                identity = self.ids[self.locations[T]]
                self.ids[self.locations[T]] = identity[:-1] + (identity[-1] + 1,)
        self.after_verify = drift
        text, vision = self.inspect()
        self.assert_hold(text, (T,))
        self.assert_hold(vision, (T,))

    def test_late_root_replacement_isolated(self):
        def drift(root, hashes):
            if PROJECTOR["filename"] in hashes:
                self.roots["/shared"] += 1
        self.after_verify = drift
        text, vision = self.inspect()
        self.assert_hold(text, (T,))
        self.assert_hold(vision, (T,))

    def test_manifest_and_selection_fail_closed_before_observation(self):
        for modify in (
            lambda doc: doc["artifacts"][2].update(repository="Other/model"),
            lambda doc: doc["artifacts"][2].update(revision="9" * 40),
            lambda doc: doc["artifacts"][2].update(sha256=T),
            lambda doc: doc["artifacts"][2].update(filename=TARGET["filename"].upper()),
            lambda doc: doc["profiles"][0].update(projector_sha256=P),
            lambda doc: doc["profiles"][1].update(projector_sha256=None),
            lambda doc: doc["profiles"][1].update(draft_sha256=D),
            lambda doc: doc["profiles"][1].update(target_sha256=D),
            lambda doc: doc["profiles"][1].update(profile_id="text-cuda"),
            lambda doc: doc["profiles"][1].update(hardware_fingerprint=False),
            lambda doc: doc["profiles"][1].update(execution_ready=True),
            lambda doc: doc["profiles"].__delitem__(1),
            lambda doc: doc["profiles"][0].update(draft_sha256=None),
            lambda doc: doc["profiles"][0].update(modality=[]),
            lambda doc: doc["artifacts"][2].update(size_bytes=True),
        ):
            doc = deepcopy(self.doc)
            modify(doc)
            with self.assertRaises(bundle.BundleError):
                self.inspect(document=doc)
        for selection in ((), ("text-cuda", "text-cuda"), ("unknown",), ["text-cuda"]):
            with self.assertRaises(bundle.BundleError):
                self.inspect(selection)
        with self.assertRaises(bundle.BundleError):
            self.inspect(locations={**self.locations, "a" * 64: "/extra"})
        with self.assertRaises(bundle.BundleError):
            roles.inspect_role_assets(raw(self.doc)[0], expected_sha256="1" * 64,
                                      locations=self.locations, profile_ids=("text-cuda",))
        self.assertEqual(self.reads, [])
        self.assertEqual(self.metadata, [])

    def test_alias_or_noncanonical_location_not_searched_or_copied(self):
        self.aliases["/retired/target.gguf"] = self.locations[T]
        for location in ("/retired/target.gguf", "shared/target.gguf", "/shared//target.gguf",
                         "/shared/other.gguf"):
            with self.subTest(location=location):
                self.reads.clear()
                text, vision = self.inspect(locations={**self.locations,T:location})
                self.assert_hold(text, (T,))
                self.assert_hold(vision, (T,))
                self.assertNotIn(self.locations[T], self.reads)

    def test_actual_publisher_manifest_metadata_only(self):
        target = "217002fa8008ef4fc6d548353a3aebef055a96e6ff8e0e2c0953ef8254a89c14"
        draft = "1f9d639423cf61dc38ced018e6ba37c9549859ef4832240304c506e2a4653636"
        projector = "aebc8a348f0be53d0eb7efc28fd2a42aa224c800a6c83fc9d42d5b96c7fa47c0"
        repository = "ggml-org/Qwen3.5-4B-GGUF"
        revision = "8d43d974efc48399cb58957ad49c8b26bf5a109c"
        self.doc["artifacts"] = [
            {"kind":"model","filename":"Qwen3.5-4B-Q4_K_M.gguf","sha256":target,
             "size_bytes":3032091584,"repository":repository,"revision":revision},
            {"kind":"draft","filename":"qwen3.5-4b-dflash2-Q4_K_M.gguf","sha256":draft,
             "size_bytes":464893600,"repository":"oneiron-dev/Qwen3.5-4B-DFlash2-GGUF",
             "revision":"e13aeeed2a6245d9283c44dac39a6b8d1c457b10"},
            {"kind":"projector","filename":"mmproj-Qwen3.5-4B-BF16.gguf","sha256":projector,
             "size_bytes":675569120,"repository":repository,"revision":revision},
        ]
        # Only publisher identities here; hardware/execution digests remain
        # deliberately synthetic, not a native qualification record.
        self.doc["profiles"] = [{**TEXT,"target_sha256":target,"draft_sha256":draft},
                                {**VISION,"target_sha256":target,"projector_sha256":projector}]
        data, digest = raw(self.doc)
        manifest = roles.load_role_asset_manifest(data, expected_sha256=digest)
        self.assertEqual(len(manifest.members), 3)
        self.assertEqual(manifest.profiles[0].target_sha256, manifest.profiles[1].target_sha256)
        self.assertEqual(self.reads, [])
        self.assertEqual(self.metadata, [])
