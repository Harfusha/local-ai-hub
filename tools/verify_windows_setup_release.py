"""Verify Windows setup receipts against the exact release binary."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil


def verify_setup_release(artifact: Path, revision: str) -> tuple[Path, Path, Path]:
    binary = artifact / "LocalAIHub-Setup.exe"
    signing = artifact / "windows-setup-signing.json"
    acceptance = artifact / "windows-setup-acceptance.json"
    for path in (binary, signing, acceptance):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or not path.is_file():
            raise ValueError(f"Windows setup release asset is not a regular unlinked file: {path.name}")
    receipt = json.loads(signing.read_text(encoding="utf-8-sig"))
    acceptance_bytes = acceptance.read_bytes()
    smoke = json.loads(acceptance_bytes.decode("utf-8-sig"))
    if (not revision or not isinstance(smoke, dict) or type(smoke.get("format")) is not int
            or smoke.get("format") != 1 or smoke.get("revision") != revision
            or any(smoke.get(key) != "passed" for key in ("first_install", "repair", "agent_mcp"))):
        raise ValueError("Windows setup acceptance did not pass for this release revision")
    with binary.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if (not isinstance(receipt, dict) or type(receipt.get("format")) is not int
            or receipt.get("format") != 1 or receipt.get("status") != "Valid"
            or receipt.get("signed_render_smoke") != "passed"
            or not isinstance(receipt.get("signer"), str) or not receipt["signer"].strip()
            or receipt.get("revision") != revision or receipt.get("sha256") != digest
            or receipt.get("acceptance_sha256") != hashlib.sha256(acceptance_bytes).hexdigest()):
        raise ValueError("Signed Windows setup does not match the release revision or checksum")
    return binary, signing, acceptance


def copy_setup_release(artifact: Path, destination: Path, revision: str) -> None:
    """Verify the published copies as well as the downloaded release artifacts."""
    assets = verify_setup_release(artifact, revision)
    destination = destination.absolute()
    if any(path.is_symlink() or getattr(path, "is_junction", lambda: False)()
           for path in (destination, *destination.parents)):
        raise ValueError("Windows setup destination contains a link")
    targets = [destination / asset.name for asset in assets]
    if any(path.exists() or path.is_symlink() for path in targets):
        raise ValueError("Windows setup destination already contains release assets")
    for asset, target in zip(assets, targets):
        # Exclusive creation also rejects a target inserted after the preflight.
        with asset.open("rb") as source, target.open("xb") as output:
            shutil.copyfileobj(source, output)
    verify_setup_release(destination, revision)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    copy_setup_release(args.artifact, args.destination, args.revision)


if __name__ == "__main__":
    main()
