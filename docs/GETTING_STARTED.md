# Getting started with Sam

## v0.3.0 source candidate

Use the reviewed candidate source and its own dependency environment. On Windows,
use Python 3.12 or later, `uv sync --locked`, and the frontend toolchain declared
in `ui/package.json`. Build the frontend with `pnpm --dir ui build` after
provisioning its frozen lockfile. Verify it with `uv run --no-sync python scripts/check_frontend_assets.py`
before launching. For a verified source snapshot, start with
`& ".\Start Sam.cmd" --no-voice --no-tts` in PowerShell. A verified wheel can use
`sam --version` and `sam doctor` from its installed environment.

Use disposable application data for candidate verification. Conversations,
Memory and backup snapshots are local plaintext. Prepare a verified pre-upgrade
snapshot and the older executable before considering an upgrade of existing data.
Use a healthy installed local provider and exact available chat model for typed
replies. Models are supplied separately. [Upgrade and rollback](USER_GUIDE.md#prepare-for-the-memory-schema-3-upgrade)

For published setup, pin `v0.2.5` and follow [the Windows quick start](../README.md#try-the-published-alpha-on-windows). Start typed with `--no-voice --no-tts`. The instructions for S10 and other named experiments document those historical candidates. For the current private version, build provenance and permission-dependent gates, use [State](STATE.md) and the [private user guide](USER_GUIDE.md#current-private-development-guide).

The owner can load and save unpinned conversation preferences in Controls. Settings sources and restart behavior explains when per-user or selected TOML takes precedence.

Optional concise responses, reply locale and local persona are configured in owner TOML. They require no additional installation.

**Release scope:** [v0.2.5](RELEASE_NOTES_0.2.5.md) is the published experimental
Python/source alpha. Windows is the principal validated runtime/development path;
Linux is an important target with passing v0.2.5 hosted Python/package checks,
but desktop and physical voice acceptance remain open. Unreleased changes on
`dev` are identified below; they are not part of the published artifacts.

The historical local S10 candidate was not published or merged,
and uses unchanged 0.2.5 metadata only for preflight. Follow the release tag for the
published alpha. Do not overwrite a working checkout/profile to try this candidate.
The historical S8 beta procedure uses a fresh workspace,
redirected process-local app-data/configuration and `--no-voice --no-tts`; using
`--root` alone does **not** isolate reviewed Memory or inherited user configuration.
The non-invasive source check is `python scripts/check_release.py --beta --json`;
it starts no Sam/device/provider and leaves physical/hosted/owner gates open.

In the candidate, use **Controls → Conversation** for typed requests and saved sessions;
**Controls → System** for choose/rescan/load/unload (**Model controls** opens it).
Opening a picker does not load anything. Inventory/selection/ACK do not prove ready.
**Inspect** reads committed saved history without activation; only deliberate
**Resume** plus authoritative state changes the active session. Console/Memory
navigation grants no authority. Unsent drafts are not persisted. [User details](USER_GUIDE.md).

Sam starts a separate local memory store in user application
data, not the checkout. No external database/embedding service is needed. Tests
use isolated paths. Advanced standalone core runs accept `--memory-db PATH` or
`--no-memory`; owner management is described in [Using Sam](USER_GUIDE.md).

Source launches use a dedicated Sam window using installed Edge, Chrome or
Chromium via the installed Python Playwright driver, after UI readiness while
the core continues starting. No browser installation is performed. The ignored
`.sam/owner-ui-profile` has a private owner-proof binding; ordinary browser/debug
tabs cannot control the live core. Missing owner-window tooling fails closed.
Native main-window launch has its own private proof path. See [owner authority](OWNER_AUTHORITY.md).
The window may initially say **Starting Sam** while the local core checks existing
providers and prepares speech. This is actual connection state, not a progress
percentage; readiness or a precise degraded explanation replaces it.
Quit Sam requests runtime shutdown and closure of its Windows app window; if the
browser/platform refuses, close the stopped page manually. Closing the dedicated
window also stops Sam; closing an unauthenticated debug tab does not. A second launch
for the same root reports the existing local UI instead of competing for ports.

On Windows, the source launcher prefers installed Chrome for the private owner
window, then uses Edge when Chrome is unavailable. Pass `--owner-browser chrome`
or `--owner-browser edge` to select an installed browser explicitly. Both use a
private browser profile. An abnormal exit is reported in the launch console.

Sam 0.2.5 experimental alpha is a Windows-first source/Python pre-release that runs from source with
a private local owner-window UI.
There is no public installer or signed native distribution. The integrated native
shell is development source, not an accepted package. Install prerequisites yourself; Sam downloads no
models.

## End-user runtime prerequisites

- Python 3.12+, [uv](https://docs.astral.sh/uv/) and Git, then a checkout of this repository.
- Installed Edge or Chrome for the isolated, authenticated source window. Sam
  does not install a browser or reuse your personal browsing profile.
- For answers: an installed local inference runtime with at least one **chat/instruct**
  model that fits your machine. An embedding model cannot answer conversations.
- [LM Studio](https://lmstudio.ai/) is the recommended currently validated Windows
  provider. Open it once after installation so its bundled `lms` CLI is available.
- Ollama support is covered by automated discovery/startup tests, but the current
  Windows v0.2.5 validation used LM Studio. Already-running loopback
  OpenAI-compatible endpoints can also be configured explicitly.
- Windows is the principal validated platform. Linux remains a development target;
  hosted CI coverage does not establish Linux desktop or voice-hardware acceptance.

The source checkout includes compiled frontend assets. Node/pnpm is needed only to
rebuild them. Rust, Cargo, Tauri, WebView2, MSVC Build Tools, and the Windows SDK are
developer-native build prerequisites, not end-user runtime requirements. A future
packaged Windows Sam will carry its Python companion and will not require a checkout,
Python, uv, Node, Rust, or Build Tools from the user.

## Install, load, and serve a model with LM Studio

1. Open LM Studio and use its model search/download view to choose a chat or instruct
   model whose size fits your available memory. Do not choose an embedding-only model.
2. Download the model in LM Studio. The equivalent CLI is `lms get MODEL_NAME`.
3. Verify disk inventory with `lms ls`. This means **installed**, not loaded.
4. `lms ps` lists models currently **loaded** in memory. An installed model may
   legitimately be unloaded; Sam can still discover it.

### LM Studio app path

1. Open LM Studio. If the advanced serving controls are hidden, enable
   **Settings → Developer**.
2. In **Chat** or **Developer**, select the downloaded chat/instruct model and load it.
   Loading allocates system and possibly GPU memory, so choose a model and settings
   appropriate for the machine.
3. In **Developer**, start the local server. Keep it bound to localhost; LM Studio's
   usual OpenAI-compatible endpoint is `http://127.0.0.1:1234/v1`.
4. Leave LM Studio running, then start Sam. If Sam asks which model to use, select the
   model you loaded and optionally remember the choice.

### LM Studio CLI path

Open LM Studio once after installation so `lms` is available. Then run:

```sh
lms ls
lms load MODEL_KEY
lms server start --port 1234
lms server status
lms ps
```

`MODEL_KEY` is a downloaded chat/instruct model shown by `lms ls`. If no model key is
provided, `lms load` can prompt for one. `lms server status` should report a running
localhost server, and `lms ps` should show the loaded model and its API identifier.
Use that identifier when making the choice explicit:

```sh
uv run sam-ambient --provider lm-studio --model MODEL_IDENTIFIER
```

Do not add `--bind 0.0.0.0` or enable CORS for normal Sam use; neither is needed for
the local connection and both broaden exposure. If port 1234 is unavailable, start
LM Studio on another loopback port and pass it explicitly:

```sh
lms server start --port 1235
uv run sam-ambient --provider lm-studio --base-url http://127.0.0.1:1235/v1 --model MODEL_IDENTIFIER
```

Sam never downloads a model. During normal startup it may start the installed LM
Studio server and load a valid explicit model, the last model that answered
successfully, or the sole installed conversational model. If several viable models
are installed, Sam waits for you to choose one rather than guessing. Manual loading
is therefore optional, but it is the clearest recovery path when automatic startup
reports that the server or model is unavailable.

### Native Windows development (unreleased)

The dedicated owner-window path remains supported. Ordinary browser tabs cannot
authenticate. Tauri 2 is a thin native window and lifecycle
layer around the same React UI and Python runtime; it does not replace Sam's core.
Native contributors need Node/pnpm, Rust/Cargo, WebView2, and on Windows the MSVC
C++ Build Tools plus a Windows SDK:

```sh
cd ui
pnpm install --frozen-lockfile
pnpm native:dev
```

`native:dev` loads mutable HTTP dev-server code and intentionally cannot obtain
owner proof. It is a UI-development surface, not a live-core authority path.
Use `Start Sam.cmd` / the source owner window for authenticated development;
bundled native origins have the private RPC path (physical packaging unvalidated).

The development shell starts one trusted `sam-supervisor --no-ui` child and uses
the existing localhost protocol. A second launch focuses the existing window.
Closing the native window opens Sam's existing Quit confirmation, and acknowledged
shutdown closes the window. The source owner app window remains available;
ordinary browser mode is an unauthenticated debugging surface.

The repository also contains guarded companion and NSIS packaging scripts for
later release work. They are intentionally outside this source-integration flow;
do not treat their presence as package, signing, antivirus, or release acceptance.
Historical [0.2.4 candidate evidence](ALPHA_CANDIDATE_0.2.4.md) covers the frozen
private-parent boundary and explicit Playwright resources/notices. The
[v0.2.5 release record](RELEASE_READINESS_0.2.5.md) also records hosted Windows native
checks; these do not replace clean-host, signing, security-software or owner
acceptance. Do not bypass security software or treat unsigned development
packages as a public installer.

## First launch

For the published release, pin the tag before preparing the environment:

```powershell
git clone --branch v0.2.5 https://github.com/AlfonsoFR2020/sam-ambient.git
cd sam-ambient
uv sync --locked
& ".\Start Sam.cmd" --no-voice --no-tts
```

This first session uses typed input without speech devices. After speech setup,
restart without `--no-voice --no-tts` before enabling the independent input/output
controls. An existing `dev`
checkout runs unreleased source; it does not become v0.2.5 merely because the
version string is unchanged. Do not switch a checkout containing local work just
to follow this example. Python wheel/sdist users can instead install the exact
v0.2.5 release artifact and follow its CLI setup; neither artifact is a Windows
installer.

On Windows, after preparing the source environment once, double-click
[`Start Sam.cmd`](../Start%20Sam.cmd) in the checkout. It uses that checkout's
existing `.venv`, opens the normal supervised Sam, and leaves an error visible
if launch fails. If the launcher reports a missing Python executable or Sam
entry point, use the checkout shown in that message. With Python 3.12+ and `uv`
available, prepare or repair that checkout from its root:

```sh
uv sync --locked
```

Then retry `Start Sam.cmd`. The launcher never installs or updates dependencies.

For a terminal/debug session, run `uv run --no-sync sam-ambient` from the
checkout. The supervisor starts the
core and static UI. Startup may take several tens of seconds while an installed
model loads. The dedicated owner window opens after UI readiness, using the
private binding at loopback port 8766 (core bridge: 8765). Opening that URL in a
normal browser does not authenticate or provide private command access. Closing
the owned app window requests graceful shutdown; closing a debug tab does not.
The startup card reports observed connection, provider, model and speech status.
Raw connection detail is expandable while the main explanation stays plain-language.
If several models
are available, choose a provider/model and optionally remember it. After changing
LM Studio externally, use **Rescan**; **Continue in available mode** keeps diagnostics
and settings usable but cannot produce an answer without a model.

Open **Controls → Conversation → Text request**, type a short question, and press **Send**. Ask a
follow-up: committed recent conversation context is retained locally. When the
separate voice prerequisites below are ready, enable **Microphone** to talk and
leave **Voice** enabled for spoken replies (renamed **Spoken replies** in unreleased
development). These are independent input/output preferences, not readiness claims.

## Configuration

For a checkout, copy `config/sam.example.toml` to `config/sam.toml`. Sam also
looks for `%APPDATA%\Sam\sam.toml` on Windows and
`${XDG_CONFIG_HOME:-~/.config}/sam-ambient/sam.toml` on Linux. Precedence is:

1. built-in safe defaults;
2. user configuration;
3. workspace `config/sam.toml`;
4. `SAM_*` environment variables;
5. explicit CLI options.

Use `sam-ambient --config PATH` for a specific file. With the `sam` diagnostics
CLI, place the option before the command: `sam --config PATH doctor`. Existing
CLI flags remain supported and always win. The concise example documents the
supported keys for provider/model, local compatible endpoint, workspace/UI,
STT/languages, system voice, privacy, and approval-gated workspace writes.
Unknown keys, wrong types, and unsupported schema versions fail with a direct
message. `OPENAI_API_KEY` and other secrets stay in their dedicated environment
or service configuration, never ordinary TOML. Last-good provider/model state
continues to live in `.sam/state.db` and cannot rewrite user configuration.

Optional local MCP servers may be declared as `[[external.mcp_servers]]` only in
the per-user file or an explicit `--config` file. Each entry has a stable `id`,
structured `command` argv, optional absolute `working_directory`, bounded
`timeout_s`, and `result_limit_bytes`; see `config/sam.example.toml`. Workspace
configuration cannot introduce process-launch authority. Discovery grants no
permission: every external call still presents Sam's exact owner approval.

Selection order: a valid explicit provider/model → a valid last-successful local
provider/model → the sole installed local conversational model. If several viable
models remain, Sam asks you to choose instead of selecting by list order. A stale
saved preference does not prevent fallback discovery; an explicit unavailable
choice is not silently replaced. No automatic cloud fallback occurs.

Installed stopped Ollama/LM Studio services receive a bounded startup attempt.
Sam reuses running services. For LM Studio, if no chat model is loaded, Sam loads
an explicit/saved installed model, or the sole installed conversational model.
Several candidates require an explicit choice. Loading has its own cancellable
180-second bound, with 4096-token context and 600-second idle TTL. It never evicts
an existing loaded model. It cannot install missing
runtimes/models or manage authenticated servers automatically.

Explicit choices, when needed:

```sh
uv run sam-ambient --provider lm-studio --model YOUR_INSTALLED_MODEL_ID
uv run sam-ambient --provider ollama
uv run sam-ambient --provider openai-compatible --base-url http://127.0.0.1:8000/v1
```

## Everyday controls

- **Rescan providers/models** refreshes installed and loaded inventory without a
  full restart when recovery is safe.
- **Restart Sam** confirms, cancels active work, and restarts Sam's managed Python
  components. It does not apply provider/model exit cleanup.
- **Reload interface** reloads React and reconnects to the running core. It does
  not restart Sam or the provider.
- **Quit Sam** confirms and stops the application. Provider/model exit preferences
  default to **Keep**. Opt-in cleanup can affect only a service Sam started or an
  LM Studio model Sam loaded during the current application lifetime. Controls and
  Quit confirmation explain when the current resources were reused and will stay
  running; these choices do not authorize stopping a pre-existing LM Studio service.
- **Microphone sensitivity** and **Output volume** are Sam input/output gains from
  0-200%; they do not change Windows mixer levels.
- **Appearance** contains quality, performance profile, reduced motion, visual
  intensity, motion, audio reactivity, particles, transcript, and fullscreen.

## Voice prerequisites

Text can work without voice. Microphone and playback use system-default devices.
For the most reliable v0.2.5 alpha experience, start in text mode; voice input is
experimental and has known physical and sustained-noise limitations.
Input needs a separately installed whisper.cpp server and multilingual model,
normally at `http://127.0.0.1:8080`.
On Windows Sam can automatically start the existing development layout:

```text
<root>/.sam/runtime/whisper-b4938/Release/whisper-server.exe
<root>/.sam/models/ggml-base.bin
```

It checks Whisper.cpp HTTP health and waits up to eight seconds for an owned service.
An invalid STT URL, missing executable or missing model leaves text usable and produces a
specific readiness summary. The explicit local doctor identifies expected paths.
Custom STT endpoints and Linux STT services must be started externally.
See startup and speech readiness for isolated workspaces.
Output uses Windows System.Speech; Linux needs an external `espeak-ng` or `espeak`.
Physical speech accuracy, speaker echo and natural barge-in still require human
acceptance; automated tests are not a claim that every microphone setup works.
Use `--no-voice --no-tts` for text-only operation.

In `[voice]`, `stt_language = "en"` or `"es"` forces recognition language;
`"auto"` permits recognizer detection. `preferred_languages = ["en", "es"]`
guides an uncertain automatic decode and never overrides a forced choice.
**Unreleased V-B:** common locale selectors such as `en-GB`, `es-ES` and `es_ES`
normalize to whisper.cpp's primary language code. They do not select a regional
acoustic model or guarantee code-switch recognition. Use `en` / `es` for v0.2.5.
The [recognition report](SPEECH_RECOGNITION_VB.md) distinguishes deterministic
pipeline protections from unmeasured natural-speech accuracy.

## Status, shutdown and common failures

The startup card shows discovery and long model-loading state. If action is needed,
choose an installed conversational model or use **Rescan** after changing an
external service; **Continue in available mode** leaves the non-model UI usable.
Controls can rescan later without restarting, and **Restart Sam** restarts managed
Sam components without stopping external provider services. Expand provider/model
status to read why it was selected, whether Sam started or reused it, and STT/TTS
readiness. No model means the UI can operate but cannot answer.
`uv run sam doctor --root .` is read-only and reports categorized readiness plus
actionable next steps. Add `--verbose` for bounded component inventories or
`--json` for automation. `uv run sam-ambient --verbose` shows startup decisions
without prompts, audio contents, or credentials.

Choose **Quit Sam → Confirm quit**, or Ctrl+Q. Cancel/Escape keeps Sam running.
The stopped screen means reconnection is off, not that every resource was reaped;
close any remaining fallback tab. In the unreleased candidate, cleanup explicitly
reports completed, pending/quarantined or failed. Exceptional unresolved cleanup
can produce code 3; its owner operational acceptance remains separate from a UI ACK.
Ctrl+C also stops managed components. By default local models and provider services
remain available. Application controls can opt into unloading a model Sam loaded or
stopping a service Sam started during graceful Quit. Existing/shared resources are
never claimed by discovery, and Restart keeps resources available.

If the owner window fails, install/use an already supported Edge or Chrome and
restart Sam. Opening the URL manually does not grant core access. If no model is usable, check your
runtime's installed chat models and the reported startup failure. If ports are
occupied, check for an earlier Sam instance. Rescan after correcting or externally
loading a model; restart Sam only when the reported recovery action requires it.
See [Troubleshooting](TROUBLESHOOTING.md) and [User guide](USER_GUIDE.md).

## Diagnostic launch

`Start Sam.cmd` preserves normal one-action launch. Compose `--verbose`,
`--keep-console`, `--log-file "PATH with spaces"`, `--keep-model` and `--keep-provider`
as needed. `Diagnose Sam.cmd` is the same path with a diagnostic preset, not another
implementation. Overrides never save cleanup preferences; external ownership,
owner authentication and Chromium sandbox remain unchanged.
See [commands, precedence, privacy and retention](DIAGNOSTIC_LAUNCH.md).
