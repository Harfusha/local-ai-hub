from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest

from tools import auto_update, hubctl


def test_current_desktop_acceptance_doc_has_no_retired_ui_guidance():
    root = Path(__file__).resolve().parents[1]
    text = (root / "docs" / "DESKTOP_PARITY.md").read_text(encoding="utf-8").casefold()

    # Historical migration evidence can name the removed implementation. It
    # must not direct operators to launch it or link to the retired endpoint.
    assert not re.search(r"(?:python\S*\s+)?tools[/\\]dashboard\.py\b", text)
    assert not re.search(r"\bhubctl(?:\.py)?\s+(?:--\S+\s+)*dashboard\b", text)
    assert not re.search(r"\]\(https?://[^)\s]+/dashboard(?:[/?)#]|$)", text)


def test_retired_dashboard_cli_name_is_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["hubctl.py", "dashboard"])

    with pytest.raises(SystemExit) as caught:
        hubctl.main()

    assert caught.value.code == 2


def test_retired_dashboard_update_flag_is_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["auto_update.py", "--dashboard"])

    with pytest.raises(SystemExit) as caught:
        auto_update.main()

    assert caught.value.code == 2


@pytest.mark.parametrize("args", [
    ["changes", "commit-staged", "--root", "."],
    ["changes", "sequence-apply", "--root", ".", "--allow-unverified"],
])
def test_commit_compatibility_bypasses_are_rejected(monkeypatch, args):
    monkeypatch.setattr(sys, "argv", ["hubctl.py", *args])

    with pytest.raises(SystemExit) as caught:
        hubctl.main()

    assert caught.value.code == 2
