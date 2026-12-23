"""Git HEAD reader for tests whose command broker uses Git HEAD as its revision."""

import subprocess


class GitHeadRevisionReader:
    def fingerprint(self, root, force=False):
        revision = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, check=True,
            text=True, capture_output=True,
        ).stdout.strip()
        return {"success": True, "kind": "git", "fingerprint": revision}
