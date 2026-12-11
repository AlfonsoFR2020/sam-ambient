<p align="center">
  <img src="docs/images/Sam-Ambient-v0.3.0.png" alt="Sam v0.3.0 illustration of an amber, coral and teal ambient presence with flowing membranes beside a laptop" width="100%">
</p>

# Sam Ambient

**A living ambient AI presence for conversation and owner-controlled computing.**

Sam brings together a reactive visual presence, replaceable local intelligence,
text and experimental voice interaction, reviewed personal Memory, and a workspace
with bounded operations you can inspect and approve.

The illustration is a product vision and visual reference. It depicts future
interface concepts alongside the visual direction for Sam.

**Latest published prerelease: [Sam v0.3.0](https://github.com/AlfonsoFR2020/sam-ambient/releases/tag/v0.3.0).**
This Windows-first experimental release includes a Python wheel, source archive
and SHA-256 checksums. Download the wheel and verify it against the checksum file.
Use Python 3.12+ and installed Edge or Chrome. In PowerShell, from the download directory:

```powershell
py -3.12 -m venv .sam-venv
& ".\.sam-venv\Scripts\python.exe" -m pip install ".\sam_ambient-0.3.0-py3-none-any.whl"
& ".\.sam-venv\Scripts\sam-ambient.exe" --no-voice --no-tts
```

Typed replies require a healthy installed local provider and a loaded chat model.
Before opening an existing Memory database, prepare a verified backup and rollback
copy. No native installer is offered.

`main` retains the v0.2.5 source baseline. Use the [v0.3.0 tag](https://github.com/AlfonsoFR2020/sam-ambient/tree/v0.3.0)
or the release archive for v0.3.0 source. The [current setup and upgrade guide](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/GETTING_STARTED.md)
covers Memory schema 3 and rollback.


## What makes Sam different

- **A living presence.** The Orb combines evolving pigment, regional colour
  territories, flowing material, light and motion with real conversational
  signals. Reduced Motion, quality adaptation and Canvas/static recovery are
  part of the renderer's contract.
- **Local-first conversation.** Choose an exact provider and model. Each committed
  turn keeps its inference route; Sam does not silently substitute a cloud model
  or download models for you.
- **Conversation integrity.** Committed text, generation and spoken delivery have
  distinct lifetimes. Cancellation and recovery preserve completed answers, and
  typed input remains available when voice is unavailable.
- **Owner authority.** An authenticated private interface, capability policy,
  approvals and revocation govern bounded tools and Agency. A model does not own
  operating-system privileges or update authority.
- **Reviewed personal Memory.** Local, owner-managed entries have source/review
  information and correction/deletion controls. This is separate from operational
  recovery records and is not automatic retention of every conversation.
- **Recoverability.** A separate supervisor, durable committed text, diagnostics
  and staged update/rollback foundations keep the conversational runtime from
  becoming its own deployment authority.

![Sam system architecture: authenticated presentation, trusted core, services and private persistence](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/diagrams/sam-system-architecture.svg)

*Control and authority use copper paths; data and presentation use blue paths.
The visual engine observes trusted state. It does not command models, devices or
tools. [Architecture and trust boundaries](docs/ARCHITECTURE.md) explain the
contracts; the [development lifecycle diagram](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/diagrams/sam-conversation-lifecycle.svg)
shows recognition, committed turns and separate speech delivery.*

The diagrams explain shared trust boundaries. The [current state](docs/STATE.md) records which implementations and acceptance results apply to each version.

## Where Sam is headed

Generative interfaces, multimodal interaction and broader system assistance are
directions for future work. Sam’s existing approval and recovery boundaries are
the basis for that work. Genuine bilingual continuity and physical speech still
need broader acceptance. [Development roadmap](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/ROADMAP.md)
· [Open work](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/BACKLOG.md)

<a id="try-the-published-alpha-on-windows"></a>

## Try the published prerelease on Windows

Follow the wheel installation above or the [v0.3.0 source and upgrade instructions](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/GETTING_STARTED.md).

Sam opens a dedicated authenticated owner window. A localhost URL or ordinary
browser tab does not grant command authority. Closing that window stops Sam;
**Quit Sam** or **Ctrl+Q** requests graceful shutdown. See
[Getting started](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/GETTING_STARTED.md), the [User guide](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/USER_GUIDE.md) and
[owner authority](docs/OWNER_AUTHORITY.md) before enabling voice or tools.

| Provider path | Scope |
| --- | --- |
| **LM Studio / llmster** | Principal Windows validation path; explicit installed-model selection and bounded local preparation. |
| **Ollama** | Supported adapter and deterministic coverage; broader machine/runtime acceptance remains separate. |
| **OpenAI-compatible endpoint** | Explicit configuration only. Cloud use is opt-in; disabled fallback must not export local context. Reviewed Memory is not injected into cloud turns. |

Voice requires separately installed compatible whisper.cpp recognition and a
local speech backend. Windows uses installed System.Speech voices; Linux uses
eSpeak NG. English and Spanish recognition selections are explicit; real-world
mixed-language accuracy is not guaranteed. See
[speech prerequisites and limits](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/GETTING_STARTED.md)
and the [historical speech baseline](docs/SPEECH_BASELINE_2026-10-01.md).
For a content-free diagnostic launch, use
[`Diagnose Sam.cmd`](Diagnose%20Sam.cmd) and the
[diagnostic guide](docs/DIAGNOSTIC_LAUNCH.md).

## Explore and contribute

Node/pnpm is needed to rebuild the React frontend, not for ordinary use of
prepared assets. Native-shell development additionally needs Rust and the
platform toolchain; it does not imply a released native installer. Follow the
locked tool versions and commands in [Contributing](CONTRIBUTING.md) and the
[frontend guide](ui/README.md).

| Learn about | Start here |
| --- | --- |
| Setup, controls and recovery | [Getting started](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/GETTING_STARTED.md) · [User guide](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/USER_GUIDE.md) · [Troubleshooting](docs/TROUBLESHOOTING.md) |
| Architecture and ownership | [Architecture](docs/ARCHITECTURE.md) · [Owner authority](docs/OWNER_AUTHORITY.md) · [Editable diagrams](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/diagrams/README.md) |
| Security and licensing | [Security](SECURITY.md) · [Third-party notices](THIRD_PARTY.md) |
| Development and configuration | [Contributing](CONTRIBUTING.md) · [Configuration example](config/sam.example.toml) · [Decisions](docs/DECISIONS.md) |
| Release and project direction | [v0.2.5 notes](docs/RELEASE_NOTES_0.2.5.md) · [Changelog](CHANGELOG.md) · [Roadmap](docs/ROADMAP.md) |

## License and attribution

Copyright 2026 Alfonso Ernesto de la Fuente Ruiz, PhD

Original Sam material is licensed under the Apache License, Version 2.0.
See [LICENSE](LICENSE), [NOTICE](NOTICE) and [THIRD_PARTY.md](THIRD_PARTY.md) for the
exact terms and retained third-party notices.

Sam is an independent project, inspired in part by the ambient-computing vision
portrayed in *Her*. It is not affiliated with the film or its creators.
