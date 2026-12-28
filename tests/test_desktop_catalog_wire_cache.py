import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.check_desktop_catalog_wire import _cached_catalog_libraries


class DesktopCatalogCacheDiscoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve() / "build"
        self.root.mkdir()

    def library(self, package, unit, filename):
        path = self.root / package / unit / "out" / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"synthetic rlib identity only")
        return path.resolve()

    def test_canonical_map_and_rustc_arguments_match_generic_discovery(self):
        for package in ("serde", "serde_core", "serde_json", "itoa", "memchr", "zmij", "ryu"):
            for unit in ("first", "second"):
                path = self.library(package, unit, f"lib{package}-{unit}.rlib")
                # Equal mtimes intentionally exercise the existing stable tie choice.
                os.utime(path, ns=(1234567890000000000, 1234567890000000000))
        for index in range(40):
            self.library(f"unrelated-{index}", "unused", "libunrelated-a.rlib")
        self.library("serde_json", "ignored", "libserde_json_extra-ignored.rlib")
        with patch("subprocess.run", side_effect=AssertionError("no compiler")):
            generic = _cached_catalog_libraries(self.root, canonical_project_cache=False)
            directed = _cached_catalog_libraries(self.root, canonical_project_cache=True)
        self.assertEqual(generic, directed)
        self.assertEqual(list(generic), list(directed))
        self.assertEqual(len(directed), 7)
        self.assertEqual(sum(map(len, directed.values())), 14)

        def rustc_args(libraries):
            selected = max(libraries["serde_json"], key=lambda path: path.stat().st_mtime_ns)
            directories = sorted({str(path.parent) for paths in libraries.values() for path in paths})
            return ["--extern", "serde_json=" + str(selected)] + [
                arg for directory in directories for arg in ("-L", "dependency=" + directory)
            ]

        self.assertEqual(rustc_args(generic), rustc_args(directed))

    def test_alternate_explicit_cache_retains_generic_package_discovery(self):
        path = self.library("alternative-package-name", "unit", "libserde_json-alt.rlib")
        self.assertEqual(_cached_catalog_libraries(self.root, canonical_project_cache=False),
                         {"serde_json": [path]})
        self.assertEqual(_cached_catalog_libraries(self.root, canonical_project_cache=True), {})

    def test_absent_known_packages_or_build_root_stay_empty(self):
        self.library("unrelated", "unit", "libunrelated-a.rlib")
        for root in (self.root, self.root / "missing"):
            for canonical in (True, False):
                self.assertEqual(_cached_catalog_libraries(root, canonical_project_cache=canonical), {})


if __name__ == "__main__":
    unittest.main()
