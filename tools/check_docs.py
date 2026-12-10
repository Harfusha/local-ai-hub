"""Check maintained Markdown links, anchors and release wording without runtime imports.

Historical/design collections and evaluation fixtures are not current guides.
Top-level docs can identify dated evidence with <!-- historical-document -->.
This checks local Markdown targets, not external URLs or runtime behavior.
"""
from __future__ import annotations

import argparse
from collections import Counter
import html
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
HISTORICAL_MARKER = "<!-- historical-document -->"
LINK = re.compile(r"!?\[[^\]\n]*\]\((<[^>\n]+>|[^()\s]+)(?:\s+[\"'][^\n]*?[\"'])?\)")
REFERENCE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*(<[^>]+>|\S+)")


def visible_lines(text: str) -> list[tuple[int, str]]:
    """Keep original line numbers while excluding fenced Markdown examples."""
    result = []
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        match = re.match(r"^\s*(?:>\s*)?(`{3,}|~{3,})", line)
        if match:
            marker = match.group(1)
            if not fence:
                fence = marker
            elif marker[0] == fence[0] and len(marker) >= len(fence):
                fence = ""
            continue
        if not fence:
            result.append((number, line))
    return result


def markdown_anchors(text: str) -> set[str]:
    """Recognize ordinary GitHub heading slugs and explicit HTML anchors."""
    anchors: set[str] = set()
    counts: Counter[str] = Counter()
    previous = ""
    for _, line in visible_lines(text):
        for match in re.finditer(r"\b(?:id|name)=[\"']([^\"']+)[\"']", line):
            anchors.add(match.group(1))
        heading = re.match(r"^ {0,3}#{1,6}\s+(.+?)\s*#*\s*$", line)
        title = heading.group(1) if heading else ""
        if not title and previous.strip() and re.fullmatch(r" {0,3}(?:=+|-+)\s*", line):
            title = previous.strip()
        previous = line
        if not title:
            continue
        title = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", title)
        title = html.unescape(re.sub(r"<[^>]+>", "", title))
        slug = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
        count = counts[slug]
        counts[slug] += 1
        candidate = f"{slug}-{count}" if count else slug
        while candidate in anchors:
            count += 1
            counts[slug] = count + 1
            candidate = f"{slug}-{count}"
        anchors.add(candidate)
    return anchors


def maintained_documents(root: Path) -> list[Path]:
    paths = set(root.glob("*.md")) | set((root / "docs").glob("*.md"))
    paths.update((root / "docs" / "adr").glob("*.md"))
    paths.update((root / "docs" / "examples").rglob("*.md"))
    for directory in ("plugins", "skills", ".github"):
        paths.update((root / directory).rglob("*.md"))
    for name in ("browser_bridge/README.md", ".local-ai-hub/README.md"):
        path = root / name
        if path.is_file():
            paths.add(path)
    return sorted(
        path for path in paths
        if HISTORICAL_MARKER not in {
            line.strip()
            for number, line in visible_lines(path.read_text(encoding="utf-8"))
            if number <= 12
        }
    )


def check_links(root: Path, paths: list[Path]) -> list[str]:
    errors: list[str] = []
    anchor_cache: dict[Path, set[str]] = {}
    root = root.resolve()
    for path in paths:
        for line_number, line in visible_lines(path.read_text(encoding="utf-8")):
            targets = [match.group(1) for match in LINK.finditer(line)]
            reference = REFERENCE.match(line)
            if reference:
                targets.append(reference.group(1))
            for raw in targets:
                target = urlsplit(html.unescape(raw.strip("<>")))
                if target.scheme or target.netloc:
                    continue
                target_path = unquote(target.path)
                destination = (
                    root / target_path.lstrip("/") if target_path.startswith("/")
                    else path.parent / target_path if target_path else path
                ).resolve()
                location = f"{path.relative_to(root).as_posix()}:{line_number}"
                if not destination.is_relative_to(root):
                    errors.append(f"{location}: link leaves the repository: {raw}")
                    continue
                if not destination.exists():
                    errors.append(f"{location}: missing target: {raw}")
                    continue
                if target.fragment and destination.is_file() and destination.suffix == ".md":
                    if destination not in anchor_cache:
                        anchor_cache[destination] = markdown_anchors(destination.read_text(encoding="utf-8"))
                    if unquote(target.fragment) not in anchor_cache[destination]:
                        errors.append(f"{location}: missing heading/anchor: {raw}")
    return errors


def check_release_wording(root: Path) -> list[str]:
    manifest = json.loads((root / "RELEASE.json").read_text(encoding="utf-8"))
    text = (root / "README.md").read_text(encoding="utf-8")
    status = re.search(r"^\*\*Release status:\*\*.*$", text, re.MULTILINE)
    if status is None:
        return ["README.md: missing release status line"]
    line = status.group(0).lower().replace("-", " ").replace("_", " ")
    errors = []
    if not re.search(r"(?<![\d.])" + re.escape(str(manifest["version"])) + r"(?![\d.])", status.group(0)):
        errors.append("README.md: release status version differs from RELEASE.json")
    if manifest["status"] == "release-candidate":
        if "release candidate" not in line or "stable release" in line:
            errors.append("README.md: RELEASE.json declares a release candidate, not a stable release")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    root = args.root.resolve()
    paths = maintained_documents(root)
    errors = check_links(root, paths) + check_release_wording(root)
    for error in errors:
        print(error)
    print(f"Documentation: {len(paths)} maintained Markdown files checked, {len(errors)} errors.")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
