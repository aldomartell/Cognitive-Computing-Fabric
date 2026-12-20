# J.A.R.V.I.S. — v6.0 | Personal Assistant & Automation Platform

**Author: Aldo Martell** · Python · Windows desktop · SQLite

JARVIS is an ongoing systems engineering project exploring how a personal AI assistant can interact with applications, files, cameras and external services while keeping consequential actions under explicit user control.

It began as a voice assistant using Ollama, Google speech recognition and Edge TTS. Version 6 builds on that foundation with modular services, persistent workflows, local voice processing, multimodal input and controlled integrations.

This repository is a sanitized **v6.0 source snapshot**, with a credential-free component demo and offline regression suite. It is a Windows research prototype, not a turnkey cross-platform product or a deployed distributed robot system.

## Quick demonstration — no credentials or AI calls

From this repository root:

```powershell
py demo.py
```

The demo uses the actual approved-memory and checkpointed-report components with temporary synthetic data. It saves an approved note, advances a report checkpoint, reopens the SQLite store and finishes the report. It does not open a microphone/camera, control applications, contact APIs or touch the owner's data. Temporary demo data is removed on exit.

## Current capabilities

| Area | Implementation |
| --- | --- |
| Voice | Local Whisper speech recognition, wake-word handling, speech interruption and follow-up listening; Piper voice with optional isolated Kokoro/Fenrir support |
| Model orchestration | Claude conversation/tool loop, model selection, bounded tool iterations and estimated usage accounting |
| Memory | SQLite-backed approved notes, retrieval, correction, deletion and export; separate conversation context |
| Persistent workflows | Single-file/collection statistics reports, checkpointed execution, pause/resume/cancellation, approved AI analysis and DOCX/TXT exports |
| Desktop/browser tools | Allowlisted applications, read-back checks, Chrome companion extension, file operations and operation-specific confirmations |
| Integrations | Outlook calendar, Spotify and an owner-paired Telegram bot |
| Vision / EDITH | Ephemeral webcam snapshots and separately approved image analysis; electronics guidance distinguishes visual inference from measurements |
| Defensive analysis / Sentinel | Local network counters, process/socket inventory, Windows protection configuration, optional bounded SQLite history and comparisons |
| Reliability controls | Request cancellation, channel-bound approvals, duplicate-process guards and receipts that avoid blind retries after uncertain paid/upload outcomes |

Sentinel and EDITH are specialist policies and workflows within JARVIS; they are not separately trained AI models. Persistent missions currently implement bounded report workflows, not unrestricted autonomous computer operation.

## Architecture

```mermaid
flowchart TD
    D[Desktop text and voice] --> C[Native conversation and tool loop]
    T[Owner-paired Telegram] --> C
    C --> M[Claude routing and usage tracking]
    C --> P[Executor permissions and confirmation]
    P --> A[Desktop and Chrome adapters]
    P --> E[Calendar and delivery adapters]
    P --> V[Snapshot capture and approved vision]
    C --> N[Approved memory / SQLite]
    C --> W[Persistent report workers / SQLite]
    C --> S[Sentinel observations]
```

The working desktop conversation remains the foundation. This release does not claim that the full assistant is an independently deployed headless server. A central server, hardware nodes, glasses and live video are future extensions.

## Run the offline regression tests

The tests exercise state transitions, scoped approvals, cancellation, expiry, ownership checks, model/tool contracts and recovery behavior. Model responses and integration outputs are scripted or synthetic.

```powershell
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.venv\Scripts\python.exe run_tests.py
```

The runner blocks network connections, credential-store operations and real audio streams. Suites run in separate processes. Some tests create short-lived local helper processes using synthetic data. Tests do not establish live speech accuracy, API compatibility or protection against every security issue.

The original development baseline passed **257 tests across 16 suites on December 19, 2026**. The sanitized export is tested separately; see `docs/VERIFICATION.md` for its result and limitations.

Python 3.14 on Windows is the development environment used for this export. Fresh dependency installation in an empty environment has not yet been verified. Dependency files record installed direct versions; they are not a complete dependency lockfile.

## Full desktop application: local setup is still required

`app/` includes the real implementation, UI and Chrome extension. The historical guarded launcher (`start_v6.py`) expects separately prepared local state. Its `--prepare` option is an existing-installation migration path, not a first-run installer for a new clone. No state-adoption approval or private settings are distributed here. Do not bypass those guards to obtain a demo; use `demo.py` instead.

A full local deployment additionally needs the optional packages in `requirements-runtime.txt`, downloaded voice/wake-word models, microphone configuration and each integration's own local authentication. Review the adapters before connecting accounts or enabling real actions. Optional camera and Fenrir environments are not included.

Public-copy configuration changes:

- Piper model: `JARVIS_PIPER_MODEL` environment variable, otherwise `app/models/en_US-ryan-high.onnx`.
- Optional intro audio: `JARVIS_BOOT_SOUND`; no sound file is distributed.
- Home location: `JARVIS_HOME_LOCATION`, empty by default.
- Integration settings: local `runtime/config/`, excluded from version control.
- Camera dependencies: local `camera-deps/`, excluded from version control.
- Optional Fenrir worker settings: local `fenrir-runtime.json`, excluded from version control.

`.env.example` documents names only; the application does not automatically load dotenv files. Credentials belong in the OS credential store or the adapter's documented local authentication flow. This repository contains no account pairing or enabled bot configuration.

## Repository layout

```text
app/                    Assistant modules, desktop UI and Chrome extension
baseline-v5.5/          Two sanitized historical source fixtures used by regression tests
legacy/v1/              Original JARVIS v1 voice assistant
DEVLOG.md               Development history from v1 to v6
tests/                  Offline regression suites and synthetic fixtures
docs/                   Architecture, verification and public-export review
scripts/                Public-export verification helper
demo.py                 Credential-free component demonstration
run_tests.py            Isolated offline test runner
start_v6.py             Historical guarded desktop launcher
state_adoption.py       Local migration primitives, tested with synthetic databases
requirements-test.txt   Direct test dependencies from the development environment
requirements-runtime.txt Optional desktop integration dependencies
```

## Security and data boundaries

Source text, images, browser pages and logs are untrusted inputs. Approval is bound to the relevant request/channel and expires; the model cannot approve its own action. An uncertain delivery or paid analysis is not automatically retried. These controls reduce specific risks; they do not make the system impossible to compromise.

Actual credentials, private conversations, databases, photos, packet captures, account settings, backups, downloaded models and execution logs are deliberately excluded. New runtime data must also remain private. See `SECURITY.md` and run `py scripts/verify_public_export.py` before publishing a modified copy.

## Next engineering work

- Reproducible first-run installation and a maintained dependency lock.
- Measured voice latency/interruption accuracy and supervised integration acceptance.
- Further configuration cleanup, operational logging and recovery validation.
- Incremental server/device interfaces when the hardware work begins.

No public deployment, full-house monitoring, general vulnerability scanner, live-video interpretation or physical robot controller is claimed here.

## Third-party code and licensing

The bundled Three.js asset retains its attribution. See `THIRD_PARTY_NOTICES.md`. Model weights are not included and have their own licenses. No license for original JARVIS code has been selected in this export.
