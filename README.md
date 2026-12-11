<p align="center">
  <img src="docs/images/Sam-Ambient-v0.3.0.png" alt="Sam Ambient AI: a warm, flowing digital presence in a personal computing environment" width="100%">
</p>

<h1 align="center">Sam Ambient AI</h1>
<p align="center"><strong>Your models. Your computer. A living intelligence.</strong></p>
<p align="center">
  <a href="https://github.com/AlfonsoFR2020/sam-ambient/releases/tag/v0.3.0"><strong>Try v0.3.0</strong></a> ·
  <a href="#get-started">Quick start</a> ·
  <a href="https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/USER_GUIDE.md">User guide</a> ·
  <a href="#whats-next">What's next</a>
</p>

Sam explores a different way to experience a computer: not another chatbot in a window, but a responsive, personal AI presence that understands your instructions, remembers what you choose to share, and increasingly helps you work with the digital environment around you.

Built around local intelligence and user ownership, Sam brings conversation, real-time visual computing and controlled computer capabilities together in one open-source project. The illustration above expresses the product vision, including future interface concepts.

## Discover Sam

| | What you can explore today |
| --- | --- |
| **A living visual presence** | Organic membranes, evolving colour territories, light, particles and atmosphere respond to conversational states and audio. Tune appearance, motion and rendering quality to suit your desktop. |
| **Your choice of intelligence** | Connect a compatible local chat model via LM Studio, Ollama or an explicitly configured inference endpoint. Save model connection profiles and switch deliberately between them. |
| **Personal conversation** | Type naturally, experiment with spoken interaction, choose reply language and voice, and tailor Sam's name, preferred form of address and personal instructions. |
| **Memory you control** | Review, correct, supersede or delete remembered claims; inspect their sources and uncertainty; create verified local backups. Saved conversation history is separate from reviewed Memory. |
| **A workspace for exploration** | Use Console to inspect, search and compare bounded workspace information, select evidence, request local AI suggestions and submit individual proposed operations for review. Some capabilities require explicit opt-in. |
| **Confidence and control** | Dedicated controls and diagnostics expose provider readiness, conversation, audio and renderer status. Approved actions, cancellation, recovery and update foundations are governed by trusted software, not by the model. |

## Make it yours

**Pair Sam with your favourite local model.** Try a compact quantised model on everyday hardware, a larger reasoning model when resources permit, or a community-customised chat model suited to your language, writing style or specialist domain. Sam's provider-neutral design lets you explore different compatible models without replacing the surrounding application. Models differ in quality, context capacity and supported features; they must be installed and served separately.

**Create a personal research companion.** Set your preferred terminology and style, keep reviewed facts about an ongoing project, and inspect workspace excerpts to support a focused discussion.

**Bring AI into your daily desktop routine.** Use a calm visual presence for conversation, brainstorming, technical explanations or language practice. Experiment with voice and visual reactivity, or keep it text-only.

**Explore the engineering.** Sam is also a practical platform for studying agent reliability, local model integration, memory, permission boundaries, asynchronous systems and procedural graphics. Developers and researchers are welcome to examine and extend it.

## Get started

**[Download Sam v0.3.0](https://github.com/AlfonsoFR2020/sam-ambient/releases/tag/v0.3.0)** — Windows-first experimental prerelease, Apache 2.0.

1. Install Python 3.12 or later and have Microsoft Edge or Google Chrome available.
2. Install a local inference runtime such as [LM Studio](https://lmstudio.ai/). Download and load a chat/instruct model that fits your hardware, then start its local server.
3. Download the [Python wheel](https://github.com/AlfonsoFR2020/sam-ambient/releases/download/v0.3.0/sam_ambient-0.3.0-py3-none-any.whl) and [checksums](https://github.com/AlfonsoFR2020/sam-ambient/releases/download/v0.3.0/SHA256SUMS-0.3.0.txt). Verify the download. From its folder, run in PowerShell:

```powershell
py -3.12 -m venv .sam-venv
& ".\.sam-venv\Scripts\python.exe" -m pip install ".\sam_ambient-0.3.0-py3-none-any.whl"
& ".\.sam-venv\Scripts\sam-ambient.exe" --no-voice --no-tts
```

Choose your loaded model in **Controls → System**, then try a typed request. Explore **Appearance**, **Conversation**, **History**, **Memory**, **Console** and **Diagnostics** at your own pace. For the new suspended membrane treatment, select **Suspended films** in the Living Surface preview. Quit with **Ctrl+Q** or **Quit Sam**.

<a id="try-the-published-alpha-on-windows"></a>

[Step-by-step setup](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/GETTING_STARTED.md) · [User guide](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/USER_GUIDE.md) · [Troubleshooting](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/TROUBLESHOOTING.md)

Voice is experimental and needs separately configured speech engines. Existing users should [prepare a verified Memory backup before upgrading](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/USER_GUIDE.md#prepare-for-the-memory-schema-3-upgrade). Use disposable data when experimenting.

## What's new in v0.3.0

- More expressive Living Surface previews, including lifted membranes and experimental particle treatments.
- Saved local model profiles, personalised conversation preferences and better protection against incomplete model responses.
- Reviewed Memory with provenance, correction, unresolved relationships and verified backup facilities.
- Workspace inspection, comparison and reviewed local recommendations, with separate approval for proposed operations.
- Improved controls, diagnostics and recovery foundations.

Real English local-model conversation has been demonstrated. Synthetic persistence, recommendations and recovery checks passed. Broader bilingual, physical speech, genuine embedding and browser acceptance remain open. See the [release notes](https://github.com/AlfonsoFR2020/sam-ambient/releases/tag/v0.3.0) for the precise scope. No native installer is offered yet.

## What's next

| Direction | Product ambition |
| --- | --- |
| **A more organic presence** | Consolidate the best visual treatments into a coherent identity with smoother motion, materials and expressive audio reactivity. |
| **Multimodal intelligence** | Bring compatible vision, audio and image-generation models into the same local-first experience. |
| **A capable workspace** | Expand Console, browser and desktop interactions into useful, reviewable workflows with specialist agents. |
| **Generative interfaces** | Compose task-specific controls, comparisons, visualisations and interactive workspaces around the user's goals. |
| **Controlled self-improvement** | Propose, test, stage and reverse software changes under explicit owner authority. |
| **Everyday usability** | Improve natural conversation, reliability, accessibility, installation and Linux and wider desktop portability. |

These are development directions, not claims of completed capabilities. The ultimate ambition is an AI-native interaction layer over the operating system: express a goal, rather than learning another collection of menus.

[Roadmap](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/ROADMAP.md) · [Known work](https://github.com/AlfonsoFR2020/sam-ambient/blob/dev/docs/BACKLOG.md)

## Under the hood

Python, React/TypeScript, procedural WebGL rendering, SQLite and replaceable model/speech adapters form the core of Sam. A separate supervisor and trusted capability policy keep system authority outside probabilistic model output. Local conversation and Memory data are plaintext; model access and data sharing remain explicit.

- [Architecture and trust boundaries](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/ARCHITECTURE.md) · [System diagram](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/diagrams/sam-system-architecture.svg) · [Owner authority](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/docs/OWNER_AUTHORITY.md)
- [v0.3.0 source](https://github.com/AlfonsoFR2020/sam-ambient/tree/v0.3.0) · [Development documentation](https://github.com/AlfonsoFR2020/sam-ambient/tree/dev/docs) · [Contributing](https://github.com/AlfonsoFR2020/sam-ambient/blob/v0.3.0/CONTRIBUTING.md) · [Security](SECURITY.md)

The default `main` branch retains the older source baseline; use the v0.3.0 release or tag for the current published version.

## About

Sam is an independent AI research and engineering project by **Alfonso Ernesto de la Fuente Ruiz, PhD**, inspired in part by the vision of ambient computing in *Her*. It is not affiliated with the film or its creators.

Technical feedback, research collaboration and contributions are welcome.

[Apache 2.0 licence](LICENSE) · [Attribution](NOTICE) · [Third-party notices](THIRD_PARTY.md)
