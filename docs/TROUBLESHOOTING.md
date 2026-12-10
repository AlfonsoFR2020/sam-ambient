# First-run troubleshooting

Start with `uv run sam doctor --root .` (or `sam doctor` after wheel installation).
For safe lifecycle detail, run `uv run sam-ambient --verbose`. JSON diagnostics:
`uv run sam doctor --root . --json`. DEBUG adds Sam diagnostics without HTTP bodies,
prompts, file contents, credentials, or microphone audio.

## Private candidate recovery

### v0.3.0 source and typed readiness

A source version can be current while its generated frontend is older. Run the
frontend provenance check before starting from source. Use the supported build
procedure if the inputs differ. [Candidate setup](GETTING_STARTED.md#v030-source-candidate)

For a typed response failure, check the exact activated local model and whether
its service is reachable. A listed alias can still need to be loaded separately.
If an answer stopped partway, inspect Saved History before submitting again. Sam
keeps incomplete responses out of committed assistant messages. Shutdown and
recovery only retire resources that Sam can confirm it owns.

- **Provider unavailable.** Start with a known healthy loopback route and the exact conversational model alias. Installed, loaded and ready describe different states. An owner-configured LM Studio loopback URL can be checked independently of the CLI. A missing, unusable or stopped CLI does not establish endpoint failure. A profile with unavailable inventory can be left saved for later activation. [Cold provider recovery](COLD_PROVIDER_RECOVERY.md)
- **Native startup responds 503.** Retain the initialization phase, elapsed time, exact binary and model identity, slot state and inventory. S26 repeated the tokenizer-stage stall. A later check confirmed the process and port disappeared after the in-job observation timed out. The backend cause is open. S26 receipt
- **Speech unavailable or voice list stale.** Keep typing. Try **Refresh local voices** from the idle authenticated window and check the inventory status. Confirm the selected voice separately from recognition and reply language. Installed speech still needs runtime acceptance. S27 speech evidence
- **History or Console shows uncertainty.** Reconnect through the owner window and refresh saved History or repeat search before submitting new work. A prior operation may have retired without a confirmed outcome. A stale search observation cannot authorize access to a replacement file. S28 boundaries

Example for an already-running LM Studio endpoint in trusted S27/S28 configuration, using the port configured by the owner. Set the model to the exact alias advertised by that endpoint. Copy these keys into the appropriate tables of the existing configuration.

```toml
[provider]
preference = "lm-studio"
base_url = "http://127.0.0.1:1234/v1"

[privacy]
allow_cloud = false
```

**Memory unavailable after changing builds.** Check which profile and database you opened. S41 rejects schema 3. Quit the newer build and open a separate copy of the verified pre-upgrade snapshot with S41 for rollback. Keep the migrated database intact. [Memory upgrade and rollback](USER_GUIDE.md#prepare-for-the-memory-schema-3-upgrade)

## Unresolved speech cleanup (isolated I1-C3 candidate)

The unreleased I1-C3 lifecycle repair distinguishes
completed cleanup, pending/quarantined ownership and failure. Quarantined speech
blocks replacement synthesis while typed interaction remains available. A stopped
core process does not itself prove a native speech helper was reaped. The core
reports unresolved cleanup to its supervisor and exits with code 3 if normal loop
teardown would cancel owned transport observers. Review the correlated cleanup
record; do not infer ownership from a reused PID or stop unrelated processes.
The same unresolved-exit guard applies to explicit diagnostic speech probes.
This candidate does not change the published v0.2.5 or enable incremental speech.

The isolated I1-C5 supervisor repair also
distinguishes confirmed process/pipe retirement from pending or failed cleanup.
`SAM_SUPERVISOR_CLEANUP` plus code 3 means the supervisor could not confirm a clean
shutdown; a broken reporting channel still fails with code 3. Native exit alone
does not erase a child's unresolved cleanup report. Do not retry by launching
replacement processes or terminate unrelated PIDs. Embedded callers must retain
the event loop and cleanup owner while pending, or use an explicit unresolved-exit
boundary. C5 has fake/synthetic acceptance, not new installed-speech acceptance.

## Configuration error

Sam names malformed TOML, unknown keys, wrong types, and unsupported
`schema_version` values before runtime startup. Compare the file with
`config/sam.example.toml`. Precedence is CLI, environment, workspace config,
user config, then defaults (highest first). Use `sam --config PATH doctor` to
validate a specific file. Do not put API keys in TOML; runtime last-good state in
`.sam/state.db` is intentionally separate and may be stale without blocking
fallback discovery.

## Browser or UI does not open

Use the reported owner-window startup error to repair the installed Edge/Chrome
or Python Playwright setup, then restart through `Start Sam.cmd`. A manually
opened loopback URL is an unauthenticated debug view; it cannot replace the
private owner binding. Source launches use app mode in a Sam-only profile and
fail closed when that binding cannot be created. `--ui-mode browser` is a debug
surface, not an authentication bypass. There is no browser installation, native
shell fallback, or broad process-kill fallback; if automatic app-window closure is
refused, close the stopped page yourself. Closing the dedicated window gracefully
stops Sam; closing a fallback browser tab does not. A second launch reports the existing UI URL.
The browser is opened once per launch; reconnecting or restarting the core does
not open another window. Look for `sam-ui ready` and the UI URL in the console.
**Starting Sam** means the UI is ready but the local core is still checking models
or speech. **Reconnecting** means the core disconnected/restarted; committed text
is retained. Expand Controls for the exact provider and degraded reason.
If the port is already occupied, close the earlier Sam instance. If packaged
assets are missing, run the frontend build or reinstall the wheel. Vite is not
required to run the compiled UI. Keep the default 8765/8766 ports for the packaged UI.

Quit through **Quit Sam** or Ctrl+Q; confirm once. The page shows that Sam has
stopped and can be closed. Ctrl+C in the launch console also stops the managed
components. Merely closing a fallback browser tab leaves Sam running.
Confirmation is an in-app **Confirm quit / Cancel** dialog with keyboard focus;
Escape cancels it. After accepted shutdown, reconnection is disabled;
acknowledgement is not evidence that external models/services have already stopped.

## Native shell does not build

The unreleased shell requires Rust/Cargo and Tauri's platform compiler
prerequisites. On Windows, a missing linker usually means the MSVC C++ Build
Tools or Windows SDK are absent, or the terminal predates their installation.
Open a fresh developer terminal and inspect `pnpm exec tauri info`. WebView2 is
the runtime renderer. These are developer build dependencies, not Sam runtime
requirements; use the supported browser path while the native shell is unavailable.

The native source expects a fixed `companion/sam-supervisor.exe` resource in
release mode and fails clearly if it is absent. The guarded NSIS script is for
controlled release validation only and must not be treated as a normal source
check. Do not run unsigned packaged companions, bypass security software, sign,
or publish artifacts as part of ordinary development validation.

If uv reports a certificate-chain error behind a trusted corporate proxy, try
`uv --native-tls sync --locked` to use the OS trust store; do not disable TLS verification.

## No local model selected

The UI can load without an inference service, but Sam cannot respond without a
usable model. Doctor shows each service and the selected model/reason. Use the
startup model picker when several models are installed, or **Rescan providers/models**
after loading one externally. Sam never downloads models. A valid explicit choice
wins, then a valid last-successful choice, then a sole installed conversational
model; explicit `--provider` / `--base-url` / `--model` selections do not silently fall back.

## Ollama is installed but unavailable

Check your existing Ollama app/service and `ollama list`. Its usual endpoint is
`http://127.0.0.1:11434`; `OLLAMA_HOST` or `--base-url` can point to another loopback
endpoint. Installed models are listed by doctor. An installed executable alone
does not mean a service or model is ready.

## LM Studio / lms / llmster is unavailable

Check `lms daemon status --json --quiet` and `lms server status --json --quiet`.
Application startup attempts `lms server start` on loopback and loads an explicit,
remembered, or sole installed conversational model if none is loaded. Service
readiness stays short; model loading has a separate 180-second bound. Multiple
installed chat models require explicit selection. A missing
`lms` CLI, no installed chat model, or startup/load failure is reported. If it
fails, follow the manual LM Studio app or CLI startup procedure in
[Getting started](GETTING_STARTED.md), verify `lms ps`, then use **Rescan
providers/models** or restart Sam. The default API endpoint is
`http://127.0.0.1:1234/v1`; a running port reported by `lms` is also recognized.
Use `--provider lm-studio --base-url http://127.0.0.1:PORT/v1` for an explicit port.
Installed inventory comes from bounded structured `lms ls`; loaded/served state
comes from local serving metadata. Thus an empty serving inventory does not mean
that no model is installed.
Local servers requiring API authentication are not selected by automatic discovery.

## No microphone or STT

Doctor lists audio devices and the configured STT endpoint's TCP reachability.
Check OS microphone permissions/default input, then your separately installed
whisper.cpp server/model. Reachability does not prove model transcription works.
On Windows, voice startup checks HTTP health and can start the existing
`<workspace>/.sam/runtime/whisper-b4938/Release/whisper-server.exe` using
`<workspace>/.sam/models/ggml-base.bin` at the default localhost:8080 endpoint.
No assets are downloaded. Missing/invalid assets and startup failures report
their expected paths. Custom endpoints must already be running. Sam stops only
the STT process it started; after correcting an unavailable service, restart Sam.
Text requests remain available; `--no-voice` disables microphone capture. Capture
device failures are retried twice. Protocol/lifecycle faults and unavailable speech
services are classified separately in development logs and stop automatic input retry;
correct the cause, then re-enable the microphone. An active model response may still
speak. Backend `voice_input` health reports degradation/recovery independently of turn
state; richer presentation of these health details remains UI follow-up work.
Development logs retain the exception site and conversational stage timings.

## Visual motion

If visual motion is distracting, enable Reduced motion in Controls or your system
accessibility settings. If canvas rendering is unavailable, controls, text and
state labels still work. Mobile hardware/GPU performance is not yet live-validated.

## TTS unavailable

On the development line, INFO logs report requested speech language, installed
voice/locale and fallback reason. If a language has no installed voice, Windows
falls back to a configured/system voice; recognition of a language does not imply
that its matching speech voice is installed. Brief ambiguous replies retain recent
language context. No voice or cloud service is installed/enabled automatically.

Output underruns now log a recovery warning rather than dropping the remainder of
an utterance. Persistent gaps still need device/load investigation; acoustic echo
and physical interruption quality remain separate hardware validation tasks.

Windows uses installed System.Speech voices; Linux needs an external `espeak-ng`
or `espeak` executable. Check the default output device. Doctor probes synthesis;
successful synthesis does not prove the speakers are audible. `--no-tts` keeps
responses text-only. Speech quality and physical echo handling are MVP limitations.

## Safe mode or a crash loop

Inspect `uv run sam-supervisor --root . --status` and doctor. Fix the reported
component/dependency issue before restarting; unavailable model services normally
degrade the core rather than causing a restart loop. Do not delete the state
database to bypass revoked capabilities. After reviewing the cause, the trusted
console option `--restore-capabilities` explicitly leaves persisted safe mode;
then start Sam again. No model or UI tool can restore this authority.

## Console and local readiness

Rescan reports its own outcome. A configured recognition language is a preference; check capture and spoken output separately in Speech readiness. Browser actions are limited to the isolated browser. Open requires an explicit public HTTPS URL with no embedded credentials. Read requires a current page, and closing an already closed browser is harmless. If closure could not be confirmed, retry Close before opening a page. See the latest result for an actionable reason.

If clipboard access is refused, open **View status text for manual copy** and use your usual copy shortcut. Check the current outcome before repeating an uncertain action.
