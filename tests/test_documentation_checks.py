"""Exercise the documentation checker on real temporary Markdown trees."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tools.check_docs import check_links, check_release_wording, maintained_documents


class DocumentationChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()

    def write(self, name: str, content: str) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_missing_files_and_renamed_headings_are_reported(self):
        guide = self.write("README.md", "[Missing](absent.md)\n[Old](docs/guide.md#old-heading)\n")
        self.write("docs/guide.md", "# New heading\n")
        errors = check_links(self.root, [guide])
        self.assertEqual(len(errors), 2)
        self.assertIn("missing target", errors[0])
        self.assertIn("missing heading/anchor", errors[1])

    def test_relative_unicode_duplicate_and_explicit_anchors_resolve(self):
        self.write("docs/guide.md", '# Přehled\n## Settings\n## Settings\n<a id="manual"></a>\n')
        guide = self.write("docs/index.md", "[CZ](guide.md#p%C5%99ehled)\n[Again](guide.md#settings-1)\n[ID](guide.md#manual)\n")
        self.assertEqual(check_links(self.root, [guide]), [])

    def test_reference_links_and_images_are_checked(self):
        guide = self.write("README.md", "![Image](missing.png)\n[guide]: missing.md\n")
        self.assertEqual(len(check_links(self.root, [guide])), 2)

    def test_examples_and_external_links_are_not_local_targets(self):
        guide = self.write("README.md", "```md\n[Example](missing.md)\n```\n[Web](https://example.com/guide)\n")
        self.assertEqual(check_links(self.root, [guide]), [])

    def test_link_cannot_escape_the_repository(self):
        guide = self.write("README.md", "[Outside](../external.md)\n")
        self.assertIn("leaves the repository", check_links(self.root, [guide])[0])

    def test_historical_collections_do_not_hide_current_guides(self):
        current = self.write("docs/guide.md", "# Current\n")
        provider = self.write("plugins/codex/README.md", "# Provider\n")
        maintenance = self.write("docs/maintenance.md", "Use `<!-- historical-document -->` for a dated record.\n```md\n<!-- historical-document -->\n```\n")
        self.write("docs/AUDIT.md", "<!-- historical-document -->\n# Old observation\n")
        self.write("docs/history/old.md", "# Historical snapshot\n")
        self.write("docs/superpowers/specs/idea.md", "# Proposed behavior\n")
        self.assertEqual(set(maintained_documents(self.root)), {current, provider, maintenance})

    def test_contributor_skill_and_storage_guidance_is_checked(self):
        names = (
            ".github/PULL_REQUEST_TEMPLATE.md",
            ".github/instructions/contributing.md",
            ".local-ai-hub/README.md",
            "docs/adr/0001-storage.md",
            "skills/example/SKILL.md",
            "skills/example/references/workflow.md",
        )
        documents = {self.write(name, "[Missing guide](missing.md)\n") for name in names}
        self.write("docs/history/old-guide.md", "[Historical link](missing.md)\n")
        selected = maintained_documents(self.root)
        self.assertEqual(set(selected), documents)
        errors = check_links(self.root, selected)
        self.assertEqual(len(errors), len(names))
        self.assertTrue(all("missing target" in error for error in errors))

    def test_release_candidate_cannot_be_described_as_stable(self):
        self.write("RELEASE.json", json.dumps({"version": "8.2.1", "status": "release-candidate"}))
        self.write("README.md", "**Release status:** stable release **8.2.1**.\n")
        self.assertEqual(len(check_release_wording(self.root)), 1)
        self.write("README.md", "**Release status:** **8.2.1** release candidate.\n")
        self.assertEqual(check_release_wording(self.root), [])


if __name__ == "__main__":
    unittest.main()
