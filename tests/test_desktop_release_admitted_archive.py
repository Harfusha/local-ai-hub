from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from tools import verify_desktop_release
from tools.desktop_sbom import bind_sbom


class AdmittedDesktopArchiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "source"
        self.destination = self.root / "staging"
        self.repo = self.root / "repo"
        self.source.mkdir()
        self.destination.mkdir()
        (self.repo / "desktop").mkdir(parents=True)
        self.lock = self.repo / "desktop" / "Cargo.lock"
        self.lock.write_bytes(b"version = 4\n")
        self.version, self.revision = "8.2.2", "c" * 40
        self.name = "local-ai-hub-desktop-Linux-X64.zip"

    def fixture(self, binary=b"synthetic release binary"):
        archive_path = self.source / self.name
        auxiliary = {"LICENSE": b"synthetic license", "THIRD-PARTY-NOTICES.txt": b"synthetic notices",
                     "Cargo.lock": self.lock.read_bytes()}
        digests = {key: hashlib.sha256(value).hexdigest() for key, value in auxiliary.items()}
        digest = hashlib.sha256(binary).hexdigest()
        receipt = {"format": 2, "hub_version": self.version, "repository_revision": self.revision,
                   "os": "Linux", "architecture": "X64", "binary": "local-ai-hub-desktop",
                   "sha256": digest, "auxiliary_sha256": digests}
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("local-ai-hub-desktop", binary)
            archive.writestr("README.txt", "synthetic release")
            archive.writestr("desktop-receipt.json", json.dumps(receipt))
            archive.writestr("SHA256SUMS", f"{digest}  local-ai-hub-desktop\n" + "".join(
                f"{sha}  {entry}\n" for entry, sha in sorted(digests.items())))
            for entry, value in auxiliary.items():
                archive.writestr(entry, value)
        original = buffer.getvalue()
        archive_path.write_bytes(original)
        binary_file = self.root / "binary"
        binary_file.write_bytes(binary)
        sbom = self.source / "local-ai-hub-desktop-Linux-X64.sbom.cdx.json"
        sbom.write_text(json.dumps({
            "bomFormat": "CycloneDX", "specVersion": "1.5",
            "metadata": {"component": {"name": "local-ai-hub-desktop"}},
            "components": [{"name": "fixture-dependency", "version": "1.0"}],
        }), encoding="utf-8")
        bind_sbom(sbom, binary_path=binary_file, cargo_lock=self.lock, revision=self.revision,
                  target="x86_64-unknown-linux-gnu")
        return archive_path, sbom, original

    def stage(self):
        with patch.object(verify_desktop_release, "ROOT", self.repo), \
                patch.object(verify_desktop_release, "TARGETS", (("Linux", "X64"),)):
            verify_desktop_release.stage(self.source, self.destination, self.version, self.revision)

    def test_valid_stage_refuses_existing_archive_without_replacing_it(self):
        archive_path, sbom, original = self.fixture()
        staged = self.destination / self.name
        existing = b"existing published archive"
        staged.write_bytes(existing)
        with self.assertRaisesRegex(ValueError, "already contains"):
            self.stage()
        self.assertEqual(staged.read_bytes(), existing)
        self.assertEqual(archive_path.read_bytes(), original)
        self.assertFalse((self.destination / sbom.name).exists())

    def test_stage_copies_admitted_bytes_after_atomic_source_replacement(self):
        archive_path, sbom, original = self.fixture()
        real_verify = verify_desktop_release.verify_archive
        replacement = b"unverified replacement archive"
        calls = []

        def verify_and_replace(raw, **kwargs):
            calls.append(len(raw))
            self.assertEqual(raw, original)
            admitted = real_verify(raw, **kwargs)
            other = self.root / "replacement.zip"
            other.write_bytes(replacement)
            other.replace(archive_path)
            return admitted

        with patch.object(verify_desktop_release, "verify_archive", side_effect=verify_and_replace):
            self.stage()
        self.assertEqual(calls, [len(original)])
        self.assertEqual((self.destination / self.name).read_bytes(), original)
        self.assertEqual(archive_path.read_bytes(), replacement)
        self.assertEqual((self.destination / sbom.name).read_bytes(), sbom.read_bytes())

    def test_unverified_archive_does_not_overwrite_destination(self):
        archive_path, _, _ = self.fixture()
        archive_path.write_bytes(b"invalid archive")
        staged = self.destination / self.name
        staged.write_bytes(b"preserve previous staging")
        with self.assertRaises(zipfile.BadZipFile):
            self.stage()
        self.assertEqual(staged.read_bytes(), b"preserve previous staging")

    def test_descriptor_bounds_and_growth_fail_closed(self):
        archive = self.root / "synthetic.zip"
        archive.write_bytes(b"x" * 9)
        with patch.object(verify_desktop_release, "_MAX_PORTABLE_ARCHIVE", 8):
            with self.assertRaisesRegex(ValueError, "oversized"):
                verify_desktop_release._read_stage_archive(archive)

        archive.write_bytes(b"abc")
        real_fdopen = verify_desktop_release.os.fdopen
        reads = []

        class GrowDuringRead:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.stream.close()

            def fileno(self):
                return self.stream.fileno()

            def read(self, size):
                reads.append(size)
                with archive.open("ab") as writer:
                    writer.write(b"more synthetic bytes")
                return self.stream.read(size)

        with patch.object(verify_desktop_release.os, "fdopen",
                          side_effect=lambda fd, mode: GrowDuringRead(real_fdopen(fd, mode))):
            with self.assertRaisesRegex(ValueError, "changed while reading"):
                verify_desktop_release._read_stage_archive(archive)
        self.assertEqual(reads, [4])  # observed 3 B plus a single growth-detection byte

    def test_same_file_never_truncates(self):
        source = self.root / "same.zip"
        source.write_bytes(b"admitted bytes")
        raw, observed = verify_desktop_release._read_stage_archive(source)
        with self.assertRaises(shutil.SameFileError):
            verify_desktop_release._write_admitted_archive(source, source, raw, observed)
        self.assertEqual(source.read_bytes(), raw)

    def test_old_source_hardlink_cannot_be_overwritten_after_replacement(self):
        source = self.root / "source.zip"
        destination = self.root / "alias.zip"
        source.write_bytes(b"admitted bytes")
        raw, observed = verify_desktop_release._read_stage_archive(source)
        try:
            os.link(source, destination)
        except OSError:
            self.skipTest("Synthetic hard links unavailable on this filesystem")
        replacement = self.root / "replacement.zip"
        replacement.write_bytes(b"new source")
        replacement.replace(source)
        with self.assertRaises(shutil.SameFileError):
            verify_desktop_release._write_admitted_archive(source, destination, raw, observed)
        self.assertEqual(source.read_bytes(), b"new source")
        self.assertEqual(destination.read_bytes(), raw)

    @unittest.skipUnless(hasattr(os, "mkfifo") and hasattr(os, "O_NONBLOCK"), "Synthetic POSIX FIFO unavailable")
    def test_nonregular_archive_paths_refused_without_io(self):
        fifo = self.root / "unsafe.zip"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(ValueError, "oversized"):
            verify_desktop_release._read_stage_archive(fifo)
        source = self.root / "source.zip"
        source.write_bytes(b"admitted bytes")
        raw, observed = verify_desktop_release._read_stage_archive(source)
        with self.assertRaises(shutil.SpecialFileError):
            verify_desktop_release._write_admitted_archive(source, fifo, raw, observed)


if __name__ == "__main__":
    unittest.main()
