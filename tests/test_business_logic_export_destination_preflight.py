"""Virtual destination controls: no source files, SQLite DB, or OS writes."""
import errno
import io
import stat
from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from local_ai_hub import business_logic_export as exporter


class DestinationFixture:
    ROOT = "/fixture/project"
    INDEX = "/fixture/index.sqlite"
    OUTPUT = "/fixture/report.md"
    TEMP = "/fixture/temp-report"
    CHUNKS = ("# Business logic\n\n", "Ověřený zdrojový citát.\n")

    def __init__(self, mode=None, *, late_create=False, denied=False):
        self.mode = mode
        self.late_create = late_create
        self.denied = denied
        self.target = b"existing bytes" if mode is not None else None
        self.events = []
        self.root = Mock()
        self.root.resolve.return_value = self.ROOT
        self.root.is_dir.return_value = True
        self.index = Mock()
        self.index.is_file.return_value = True
        self.index.resolve.return_value = SimpleNamespace(as_uri=lambda: "file://" + self.INDEX)
        self.output = Mock()
        self.output.parent = "/fixture"
        self.output.lstat.side_effect = self.lstat
        self.temp = Mock()
        # The real export function stringifies its selected destination in a
        # FileExistsError. Make the virtual path retain the same contract.
        self.output = _Output(self.OUTPUT, self.output)
        self.conn = Mock()
        self.connect = Mock(return_value=self.conn)
        self.handle = _Handle(self.TEMP)
        self.named_temp = Mock(return_value=self.handle)
        self.report = Mock(side_effect=self.render)
        self.link = Mock(side_effect=self.publish)
        self.fsync = Mock()
        self.stdout = io.StringIO()
        self.stderr = io.StringIO()

    def path(self, value):
        return {self.ROOT: self.root, self.INDEX: self.index,
                self.OUTPUT: self.output, self.TEMP: self.temp}[str(value)]

    def lstat(self):
        self.events.append("lstat")
        if self.denied:
            raise PermissionError(errno.EACCES, "fixture denied", self.OUTPUT)
        if self.target is None:
            raise FileNotFoundError(errno.ENOENT, "fixture missing", self.OUTPUT)
        return SimpleNamespace(st_mode=self.mode)

    def render(self, connection, root):
        self.events.append("render")
        assert connection is self.conn and root == self.ROOT
        yield self.CHUNKS[0]
        if self.late_create:
            self.target = b"foreign destination"
            self.mode = stat.S_IFREG
        yield self.CHUNKS[1]

    def publish(self, temporary, output):
        self.events.append("link")
        assert temporary is self.temp and output is self.output
        if self.target is not None:
            raise FileExistsError(errno.EEXIST, "fixture already exists", self.OUTPUT)
        self.target = self.handle.data.encode("utf-8")
        self.mode = stat.S_IFREG

    @contextmanager
    def installed(self):
        with patch.multiple(exporter, Path=self.path,
                            sqlite3=SimpleNamespace(connect=self.connect, Row=object(), Error=RuntimeError),
                            tempfile=SimpleNamespace(NamedTemporaryFile=self.named_temp),
                            os=SimpleNamespace(fsync=self.fsync, link=self.link),
                            sys=SimpleNamespace(stdout=self.stdout, stderr=self.stderr),
                            iter_business_logic_report=self.report):
            yield

    def export(self, with_output=True):
        return exporter.export_project_business_logic(self.root, self.index, self.output if with_output else None)


class _Output:
    def __init__(self, name, mock):
        self.name = name
        self.parent = mock.parent
        self.lstat = mock.lstat

    def __str__(self):
        return self.name


class _Handle:
    def __init__(self, name):
        self.name = name
        self.data = ""
        self.flushed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def write(self, text):
        self.data += text

    def flush(self):
        self.flushed = True

    def fileno(self):
        return 17


class BusinessLogicExportDestinationTests(unittest.TestCase):
    def assert_no_export(self, f):
        f.connect.assert_not_called()
        f.named_temp.assert_not_called()
        f.report.assert_not_called()
        f.fsync.assert_not_called()
        f.link.assert_not_called()
        f.temp.unlink.assert_not_called()
        self.assertEqual(f.stdout.getvalue(), "")

    def test_existing_file_directory_or_dangling_link_refuses_before_index_read(self):
        for mode in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK):
            with self.subTest(mode=mode):
                f = DestinationFixture(mode)
                with f.installed():
                    with self.assertRaises(FileExistsError) as error:
                        f.export()
                self.assertEqual(error.exception.errno, errno.EEXIST)
                self.assertEqual(error.exception.filename, f.OUTPUT)
                self.assertEqual(f.target, b"existing bytes")
                self.assertEqual(f.events, ["lstat"])
                self.assert_no_export(f)

    def test_documented_cli_existing_destination_fails_without_render(self):
        f = DestinationFixture(stat.S_IFREG)
        with f.installed():
            self.assertEqual(exporter.main(["--root", f.ROOT, "--index-db", f.INDEX,
                                            "--output", f.OUTPUT]), 1)
        self.assertIn("already exists", f.stderr.getvalue())
        self.assertEqual(f.target, b"existing bytes")
        self.assert_no_export(f)

    def test_destination_metadata_denial_preserves_errno_and_does_not_render(self):
        f = DestinationFixture(denied=True)
        with f.installed():
            with self.assertRaises(PermissionError) as error:
                f.export()
        self.assertEqual(error.exception.errno, errno.EACCES)
        self.assert_no_export(f)

    def test_missing_destination_publishes_original_utf8_after_complete_render(self):
        f = DestinationFixture()
        with f.installed():
            f.export()
        self.assertEqual(f.target, "".join(f.CHUNKS).encode("utf-8"))
        self.assertEqual(f.events, ["lstat", "render", "link"])
        f.connect.assert_called_once_with("file://" + f.INDEX + "?mode=ro", uri=True)
        self.assertEqual(f.conn.execute.call_args_list, [call("PRAGMA query_only=ON"), call("BEGIN")])
        self.assertTrue(f.handle.flushed)
        f.fsync.assert_called_once_with(17)
        f.link.assert_called_once_with(f.temp, f.output)
        f.temp.unlink.assert_called_once_with(missing_ok=True)

    def test_late_foreign_creation_still_refused_by_final_atomic_publication(self):
        f = DestinationFixture(late_create=True)
        with f.installed():
            with self.assertRaises(FileExistsError) as error:
                f.export()
        self.assertEqual(error.exception.errno, errno.EEXIST)
        self.assertEqual(f.target, b"foreign destination")
        self.assertEqual(f.events, ["lstat", "render", "link"])
        f.link.assert_called_once_with(f.temp, f.output)
        f.temp.unlink.assert_called_once_with(missing_ok=True)

    def test_stdout_remains_unchanged_and_never_inspects_destination(self):
        f = DestinationFixture()
        with f.installed():
            f.export(with_output=False)
        self.assertEqual(f.stdout.getvalue(), "".join(f.CHUNKS))
        self.assertEqual(f.events, ["render"])
        f.output.lstat.assert_not_called()
        f.named_temp.assert_not_called()
        f.link.assert_not_called()


if __name__ == "__main__":
    unittest.main()
