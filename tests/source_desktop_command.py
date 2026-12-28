"""Run the desktop bridge against checkout code, independent of installed wheels."""

import sys


def source_desktop_command(root, *arguments):
    bootstrap = """
import os, runpy, sys
from pathlib import Path
root = Path(sys.argv[1]).resolve()
package_root = Path(os.environ.get('LOCAL_AI_HUB_TEST_INSTALLED_SITE', root / 'src')).resolve()
sys.path[:0] = [str(package_root), str(root)]
from tools import service_entry
service_entry._service_source = lambda _root: package_root
import local_ai_hub.client
Path(local_ai_hub.client.__file__).resolve().relative_to(package_root)
script = root / 'tools' / 'desktop.py'
sys.argv = [str(script), *sys.argv[2:]]
runpy.run_path(str(script), run_name='__main__')
"""
    return [sys.executable, "-B", "-c", bootstrap, str(root), *arguments]
