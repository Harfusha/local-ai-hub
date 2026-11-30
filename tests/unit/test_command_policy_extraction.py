import pytest

from local_ai_hub.command_policy import (
    DANGEROUS_EXES,
    KNOWN_PYTHON_MODULES,
    MUTATING_WORDS,
    POWERSHELL_DANGEROUS,
    POWERSHELL_MUTATING,
    POWERSHELL_READ_PREFIXES,
    POWERSHELL_VALIDATION_KEYWORDS,
    PURE_VALIDATORS,
    READ_FILTERS,
    READ_ONLY,
    SHELL_INTERPRETERS,
    VALIDATORS,
    VOLATILE_READS,
)
from local_ai_hub.command_git import classify_git_command
from local_ai_hub.command_validation import _validation_classification
import local_ai_hub.command_broker as command_broker


<<<<<<< HEAD
def test_command_policy_lives_in_its_canonical_module():
    for name in (
        "READ_ONLY",
        "READ_FILTERS",
        "VOLATILE_READS",
        "VALIDATORS",
        "PURE_VALIDATORS",
        "KNOWN_PYTHON_MODULES",
        "MUTATING_WORDS",
        "DANGEROUS_EXES",
    ):
        assert not hasattr(CommandBroker, name)
=======
def test_command_broker_does_not_export_legacy_policy_aliases():
    names = (
        "READ_ONLY", "READ_FILTERS", "VOLATILE_READS", "VALIDATORS",
        "PURE_VALIDATORS", "KNOWN_PYTHON_MODULES", "MUTATING_WORDS", "DANGEROUS_EXES",
    )
    assert all(not hasattr(command_broker.CommandBroker, name) for name in names)
    assert all(not hasattr(command_broker, name) for name in names)
>>>>>>> origin/feat/verified-execution-engine


def test_extracted_command_policy_retains_fail_closed_classification_sets():
    assert {"git", "rg", "pytest"} <= READ_ONLY | VALIDATORS
    assert {"install", "delete", "deploy"} <= MUTATING_WORDS
    assert {"rm", "rmdir", "shutdown"} <= DANGEROUS_EXES
    assert VOLATILE_READS <= READ_ONLY
    assert "pytest" in PURE_VALIDATORS
    assert "select-string" in READ_FILTERS
    assert "compileall" in KNOWN_PYTHON_MODULES


def test_extracted_shell_policy_retains_classification_terms():
    assert SHELL_INTERPRETERS == {"sh", "bash", "dash", "zsh", "fish", "cmd", "powershell", "pwsh"}
    assert "invoke-webrequest" in POWERSHELL_DANGEROUS
    assert "set-content" in POWERSHELL_MUTATING
    assert POWERSHELL_VALIDATION_KEYWORDS == {"test", "validate", "check", "audit", "-runtests", "pester"}
    assert "get-" in POWERSHELL_READ_PREFIXES


def test_extracted_git_classifier_preserves_read_and_mutation_policy():
    read = classify_git_command(["git", "status"], ["status"], {})
    mutating = classify_git_command(["git", "push"], ["push"], {})

    assert read == {
        "class": "read",
        "cacheable": True,
        "allowed": True,
        "reason": "read-only git status",
    }
    assert mutating == {
        "class": "mutating",
        "cacheable": False,
        "allowed": False,
        "reason": "git push may mutate",
    }


def test_extracted_git_classifier_rejects_external_execution_flags():
    result = classify_git_command(
        ["git", "--paginate", "status"], ["--paginate", "status"], {}
    )

    assert result == {
        "class": "unknown",
        "cacheable": False,
        "allowed": False,
        "reason": "git flags may execute a pager or external program",
    }


def test_extracted_git_classifier_respects_read_mutation_config():
    read = classify_git_command(["git", "status"], ["status"], {"allow_read": False})
    mutating = classify_git_command(
        ["git", "push"], ["push"], {"allow_mutating": True}
    )

    assert read["allowed"] is False
    assert mutating["allowed"] is True


def test_extracted_validation_classification_shares_allow_policy():
    assert _validation_classification({}, "phpstan validation") == {
        "class": "validation",
        "cacheable": True,
        "allowed": True,
        "replay_safe": True,
        "reason": "phpstan validation",
    }
    assert _validation_classification(
        {"allow_validation": False}, "black check"
    )["allowed"] is False


def test_git_read_classification_respects_read_gate():
    tokens = ["git", "status"]
    assert classify_git_command(tokens, tokens, {}) == {
        "class": "read",
        "cacheable": True,
        "allowed": True,
        "reason": "read-only git status",
    }
    assert classify_git_command(tokens, tokens, {"allow_read": False})["allowed"] is False


@pytest.mark.parametrize(
    ("command", "config", "allowed", "cacheable", "replay_safe"),
    [
        (["rg", "needle", "."], {}, True, True, True),
        (["env"], {}, True, False, True),
        ("rg needle . | head -n 2", {}, True, False, True),
        (["python", "-m", "pytest", "-q"], {}, True, True, True),
        (["npm", "install"], {}, False, False, False),
        (["custom-tool"], {}, False, False, False),
        (["rg", "needle", "."], {"allow_read": False}, False, True, False),
        (["pytest"], {"allow_validation": False}, False, True, False),
        ("rg needle . | unknown-filter", {}, False, False, False),
        (["rm", "file"], {}, False, False, False),
    ],
)
def test_broker_classification_reads_canonical_policy_after_class_attributes_were_removed(
    command, config, allowed, cacheable, replay_safe,
):
    # Classification needs only configuration; do not create stores or processes.
    broker = CommandBroker.__new__(CommandBroker)
    broker.config = {"commands": config}

    result = broker.classify(command)

    assert result["allowed"] is allowed
    assert result["cacheable"] is cacheable
    assert result["replay_safe"] is replay_safe
