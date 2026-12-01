# Windows setup wizard implementation plan

> **For agentic workers:** Use superpowers:executing-plans. Verify each step before making completion claims.

**Goal** Deliver a Windows x64 setup executable and a verifiable release build.

**Architecture** A native WinForms wizard prepares the pinned release and calls a JSON preview/install adapter. Python owns option definitions and routing, with application handed to the existing deterministic installer.

**Spec** [Windows setup wizard](../specs/2026-12-01-windows-setup-wizard-design.md)

- [x] Cover option parity, profile and model preview, explicit download controls, preservation of existing TOML and changed-review rejection in focused tests.
- [x] Implement the Python adapter and explicit setup inputs. Capture installer outcomes and review failures.
- [x] Implement and build the Windows wizard. Render all seven steps with the Python adapter's live options.
- [x] Add release build, signing and checksum inclusion. Document the isolated local build.
- [ ] Run the signed release installer on clean Windows x64. Exercise application, service and a configured client, then repeat setup with retained data and models.
