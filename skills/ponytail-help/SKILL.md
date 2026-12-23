---
name: ponytail-help
description: >
  Quick reference for ponytail levels, skills and commands. One-shot display.
  Use for /ponytail-help, "ponytail help", "how do I use ponytail".
---

# Ponytail Help

## Quick start

- Trigger: User asks how Ponytail modes or companion skills work.
- Skip: User requests a mode change; apply the explicit command instead.
- Example: `Explain Ponytail modes and the available companion skills.`
- Expected: This reference card, without changing mode or writing settings.
- On failure: Clarify that host skill names and slash-command support vary.

Display this reference card when invoked. One-shot, do NOT change mode,
write flag files, or persist anything.

This is the companion-skill copy shipped by Local AI Hub. Hub setup copies the
selected skill directories into the agent's skill location; it does not install
the separate upstream Ponytail plugin, its command handlers or its status band.
Use the current host's displayed skill names or request the skill in plain text.
The slash forms below are shorthand when that host supports them.

## Levels

| Level | Trigger | What change |
|-------|---------|-------------|
| **Lite** | `/ponytail lite` | Build what was asked, name the smaller option in one line. |
| **Full** | `/ponytail` | The smallest complete change, a check where the logic needs one, and a reply that names what was skipped and any risk. Default. |
| **Ultra** | `/ponytail ultra` | Also questions the request and pushes back before building. |

Level sticks until changed or session end.

## Skills

| Skill | Trigger | What it does |
|-------|---------|--------------|
| **ponytail** | `/ponytail` | Lazy mode itself: least new code, clear replies that name skipped work and risks. |
| **ponytail-review** | `/ponytail-review` | Quality review of a diff: bugs, security, load, missing tests, speed, what to cut. Each finding says what goes wrong and how to fix it. |
| **ponytail-audit** | `/ponytail-audit` | The same quality review for the whole repo, ranked. |
| **ponytail-debt** | `/ponytail-debt` | Harvest `shortcut:` comments into a tracked ledger. |
| **ponytail-gain** | `/ponytail-gain` | Measured-impact scoreboard: less code, less cost, more speed. |
| **ponytail-help** | `/ponytail-help` | This card. |

Do not assume the upstream `ponytail:` namespace or six registered slash commands
exist in a Hub-managed installation. Skill discovery and invocation are controlled
by the agent host.

## Deactivate

Say "stop ponytail" or "normal mode". Resume anytime with `/ponytail`.
`/ponytail off` also works.

## Configuration and updates

The bundled skill applies its declared mode when the host loads it. Hub has no
Ponytail-specific persistent mode setting, band command or session-cost importer;
`PONYTAIL_DEFAULT_MODE` and the upstream plugin's configuration file are not
read by Hub setup. Do not create those files to configure this copy.

Refresh Hub-managed companion skills through the supported Hub setup/update
workflow, preserving local ownership conflicts. If the user separately installed
the upstream Ponytail plugin, its commands, settings and update process belong
to that independent installation. Check that host's actual capabilities before
giving plugin commands; a missing command alone does not prove an outdated host.

## More

Upstream project: [Ponytail](https://github.com/DietrichGebert/ponytail).
Its full-plugin documentation is separate from this bundled-skill integration.
