# Contributing to Local AI Hub

Start with the [documentation index](docs/README.md), [architecture](docs/ARCHITECTURE.md)
and [repository instructions](AGENTS.md). The supported version and release state
come from [RELEASE.json](RELEASE.json); a version number is not evidence that a
particular checkout passed its release gates.

## Development environment

Use Python 3.11 or later. CI's interpreter and operating-system matrix is defined
in [.github/workflows/ci.yml](.github/workflows/ci.yml).

```bash
git clone https://github.com/Harfusha/local-ai-hub.git
cd local-ai-hub
python -m venv .venv
```

Activate that environment with `source .venv/bin/activate` on Linux/macOS or
`.venv\Scripts\Activate.ps1` in PowerShell, then install the development extra:

```bash
python -m pip install -e ".[dev]"
```

This prepares a source checkout. Installing the managed Hub, registering client
configuration and downloading optional models are separate operations described
in [installation](docs/INSTALLATION.md). Native desktop work also needs the Rust
toolchain and platform dependencies listed in [desktop setup](docs/DESKTOP.md).

## Make a focused change

Inspect the working tree and preserve existing work. Work on the existing
default branch (`master`) only; do not create branches, worktrees, stashes or pull
requests. Follow the [integration workflow](docs/WORKTREE_INTEGRATION.md).
When a running Hub is available, use its supported planner interface for durable
task state; do not edit plan JSON directly or invent execution receipts. The
repository remains inspectable with ordinary source and Git tools when Hub tools
are not exposed. See [AGENTS.md](AGENTS.md) for that distinction.

Keep one implementation of each current contract. Historical inputs belong in
explicit update migrations, not runtime aliases or parallel read/write paths.
Durable Git records and disposable projections have different ownership and
recovery rules; consult [the storage ADR](docs/adr/0001-canonical-git-first-ownership.md)
before changing either.

The public MCP interface has seven tool families. Extend their action contracts
and feature gates in [operation_contracts.py](src/local_ai_hub/operation_contracts.py)
instead of duplicating schemas. Preserve bounded execution, cancellation,
repository/task scope and meaningful incomplete or unavailable results. An
optional backend's failure must not turn into fabricated successful output.

The supported access model is one local owner over loopback, without Hub API
tokens or tenant partitions. Do not add a remote-access example or token setting
that the runtime rejects. See [the security model](docs/SECURITY_MODEL.md).

## Validate the changed behavior

Select tests for the affected behavior and record the actual command and result.
For example, changes to Git snapshot/commit handling can use:

```bash
python -m pytest -q tests/test_git_change_intelligence.py tests/test_change_commit_preflight.py
```

The repository deliberately rejects unselected `pytest` runs. A full run is an
explicit release/integration activity, not a prerequisite for every prose edit.
[Testing](docs/TESTING.md) describes selectors, fresh execution, native desktop
checks and the release sequence.

For documentation and generated instructions, run the focused checks in
[documentation maintenance](docs/DOCUMENTATION.md). Update the canonical generator
before regenerating provider copies. Do not run setup against a live installation
just to validate prose.

## Checkpoint on master

For routine authorized work, commit and publish the coherent source change
promptly on `master` when repository rules permit. Do not bypass protections;
report a blocker rather than creating a new branch or PR. Explain behavior and
focused validation once. Identify
pre-existing failures and pending checks separately. Do not block a source
checkpoint on packaging, physical-device acceptance or unrelated release tests;
never claim pending checks passed. Add a changelog entry for user-visible
behavior changes. For documentation corrections, describe corrected contracts
in the commit instead of creating another release-completion
report.

Use an imperative commit subject, for example `Fix scoped task recovery` or
`Align installation instructions with managed setup`. Include affected docs and
generated contracts in the same change.

## Report bugs or security issues

Use the repository's Bug report issue template and include the OS, Python and Hub
versions, reproduction steps, and relevant logs. Review logs before publishing
them. Follow [SECURITY.md](SECURITY.md) for private vulnerability reporting.

Contributions are released under the [MIT license](LICENSE).
