import hashlib
import importlib.util
import tempfile
import unittest
import zipfile
from pathlib import Path

MODULE = Path(__file__).resolve().parents[2] / "tools" / "stage_update_wheel.py"
spec = importlib.util.spec_from_file_location("stage_update_wheel", MODULE)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class StageWheelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.wheel = self.root / "local_ai_hub.whl"
        self.dest = self.root / "stage"

    def make_wheel(self, extra=None):
        with zipfile.ZipFile(self.wheel, "w") as archive:
            archive.writestr("local_ai_hub-1.dist-info/METADATA", "Name: local-ai-hub\nVersion: 1\n")
            if extra:
                archive.writestr(extra, "bad")
        return hashlib.sha256(self.wheel.read_bytes()).hexdigest()

    def test_stage_preserves_original(self):
        sha = self.make_wheel()
        manifest = module.stage(self.wheel, self.dest, sha)
        self.assertTrue(manifest.is_file())
        self.assertEqual((self.dest / self.wheel.name).read_bytes(), self.wheel.read_bytes())

    def test_refuses_existing_destination_and_bad_digest(self):
        sha = self.make_wheel()
        with self.assertRaises(ValueError):
            module.stage(self.wheel, self.dest, "0" * 64)
        self.assertFalse(self.dest.exists())
        self.dest.mkdir()
        (self.dest / "keep").write_text("keep")
        with self.assertRaises(ValueError):
            module.stage(self.wheel, self.dest, sha)
        self.assertEqual((self.dest / "keep").read_text(), "keep")

    def test_refuses_traversal(self):
        sha = self.make_wheel("../outside")
        with self.assertRaises(ValueError):
            module.stage(self.wheel, self.dest, sha)
        self.assertFalse(self.dest.exists())


if __name__ == "__main__":
    unittest.main()
