# Integrate All Branches and Pull Requests

## Goal

Preserve and integrate all changes from every local branch, registered worktree, remote branch, and currently open GitHub pull request into `master`, including changes that fail validation.

## Requirements

- Commit tracked source changes already present in each worktree on that worktree's branch before integrating it.
- Preserve existing commits and resolve conflicts by retaining both sides' intended content wherever possible.
- Integrate unique commits from all local and remote branches into `master`.
- Integrate every currently open GitHub pull request into `master`, even if it is draft, conflicted, or failing CI.
- Preserve uncommitted, untracked, and stashed content until it is inspected and classified; do not silently discard any content.
- Do not claim tests or builds passed unless they are actually run and pass.

## Acceptance Criteria

- Every local branch, remote branch, registered worktree, stash, and open PR has a recorded disposition.
- Every selected worktree change is committed on its source branch before integration.
- `master` contains all selected branch and PR changes, and is pushed to GitHub.
- No changes are deleted or hidden to make integration succeed; any unresolved content is explicitly reported with its recoverable location.
- Verification reports the final master commit and accurately states whether validation was run.
