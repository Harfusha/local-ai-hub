"""Run the desktop bridge against checkout code, independent of installed wheels."""

import sys


def source_desktop_command(root, *arguments):
    bootstrap = """
import runpy, sys
from pathlib import Path
root = Path(sys.argv[1]).resolve()
sys.path[:0] = [str(root / 'src'), str(root)]
from tools import service_entry
service_entry._service_source = lambda _root: root / 'src'
import local_ai_hub.client
Path(local_ai_hub.client.__file__).resolve().relative_to(root / 'src')
script = root / 'tools' / 'desktop.py'
sys.argv = [str(script), *sys.argv[2:]]
runpy.run_path(str(script), run_name='__main__')
"""
    return [sys.executable, "-B", "-c", bootstrap, str(root), *arguments]
