# Architecture

## Current private architecture

### v0.3.0 release boundaries

The owner presentation can inspect durable History and review bounded local
recommendations through authenticated routes. The model receives selected
observations as data. Each proposed operation passes through separate owner
authority. An incomplete provider stream cannot close a turn successfully.
Schema-3 recovery keeps old and migrated Memory snapshots separate.

The architecture diagrams show the shared trust boundaries and an earlier
conversation lifecycle. Consult the current text for later reviewed Memory,
recommendation and recovery flows.

- **S40 owner state.** Personal instructions reuse the revision-checked persona preference and captured local-only presentation context. Semantic refresh stays behind the owner broker and only appears when the host injects a local adapter with a stable identity. A refresh builds a scoped candidate in memory and publishes it only after checking owner authority, model identity and record revisions. Read-only Memory listing never starts embedding. Console retains selected excerpts until the matching user turn commits, so a failed submission keeps its intended context available for review. S40 handoff

- **S30 workspace context.** Opt-in `workspace.propose` validates structured local-model suggestions without invoking a workspace handler. Owner follow-ups use the same capability broker. A separately selected read excerpt is single-use, bounded, untrusted and locked to the same local route, owner connection, session and authority epoch. Attached requests advertise and invoke no tools. A small committed-turn marker keeps the entire attached turn out of automatic prompt history, including after restart. The ordinary answer remains in History. When rolling back to code predating the marker, use a separate disposable profile for inference. S30 handoff
- **Conversation and storage.** Each admitted turn owns its route, exact model alias and captured presentation preferences through delivery. Typed recovery retires stale generations. A committed assistant answer survives cancelled speech. SQLite stores committed user and assistant messages once per session, turn and role. Operational settings and saved history are separate from reviewed Memory. S24C/S25 · S25D–G
- **Discovery and profiles.** A listening service, responding HTTP endpoint, initialized slot and available exact alias are separate facts. A configured loopback LM Studio endpoint can be checked independently of the CLI. Saved profiles retain the local identity and an endpoint fingerprint, verify read-only inventory before adoption and need explicit activation after restart. Existing generations retain their route. S25D–G · S27
- **Multilingual delivery.** Recognition language, reply locale and preferred voice are separate. An authenticated idle voice refresh can retain the last confirmed inventory as stale. A marked Windows pre-synthesis selection failure can refresh and retry once with a different compatible voice. Published voice status follows successful synthesis. S27
- **Memory.** Owner review, scope and trust govern retrieval. Bilingual lexical ranking and deduplication select whole records inside the 4,800-character serialized context ceiling. The runtime retains bounded IDs and exact revisions for committed local responses. A fresh History read shows available revisions and hides corrected or deleted references. The attribution cache expires with the process. S27 recall · S28 attribution
- **Recommendations and recovery.** An explicitly requested Console recommendation sends bounded current excerpts to the selected local model without tools, and returns validated inspection suggestions for individual review. Schema 3 Memory relationships bind reviewed same-scope revisions and annotate recall when the owner marks a possible conflict unresolved. The private runtime database stores the latest backup receipt separately from the Memory snapshot. S45 handoff
- **Agency.** Owner proof and authority epochs govern admission. Workspace operations anchor root and file identity, reject path escapes and bound output and work. A plan uses a completed search observation and individually submitted metadata or line reads. Cancellation and changed identity stop unresolved steps. Windows suspended Job assignment and bounded pipe retirement were verified for trusted fixtures. The Job Object contains processes. Filesystem confinement is enforced separately, so live Console Git remains disabled. S26 containment · S28 plans
- **Rendering and build.** Ordinary Living Surface is the default. Optional previews share bounded body/film deformation, independent travelling relief and High-tier atmosphere. Seamed films holds a flank near the displaced surface and changes the visible lobe trajectory. Canonical provenance identifies normalized build inputs and emitted assets. The verified private frontend and locally built selective public frontend have independent artifact identities. See [current state](STATE.md) for the applicable checkpoints. S39 handoff · Visual acceptance · S26 historical provenance

## Earlier architectural checkpoints

The S22 optional Living Surface previews feed a bounded six-lobe field to the existing body and peel programs. One seeded sample follows existing motion clocks. Workspace status follows the authenticated snapshot, Memory pages follow admitted replies, and native llama.cpp acceptance readiness remains separate from Sam's generic provider adapter. See S22 source and validation gates.


S21 reuses the reference body deformation in experimental longitudinal membrane charts. Their workspace controls are session-only. The mixed High variant uses two depth-tested, depth-write-disabled sheets below lofted membrane geometry. The PortAudio boundary now retires cancel wakeups at stream teardown and retains ownership until the close worker returns. S21 handoff.

The S20 desktop uses one workspace stage for the Orb and one operational panel. The mounted composer, authoritative committed history and owner capabilities retain separate lifecycles. The Console copy action projects bounded status fields. Memory refreshes are retired with their panel or owner authority. Experimental peel tuning is window-local. Its High mixed atmospheric pass reuses the connected geometry and cannot write depth. S20 implementation and evidence.

S16 uses private owner command replies and revisioned operational SQLite for presentation settings. TOML pins win per field. The speech queue admits long completed replies a single safe segment at a time and updates its echo reference at the first accepted write.

S15 adds a bounded owner TOML presentation layer below trusted policy. Durable replies are separate from speech text, and the delivery ledger uses the prepared text at the first-write echo boundary. Reply locale is independent of recognition and prior turns.

S14 separates a successful durable append from its subsequent presentation refresh. Existing event and cancellation ownership supply response and playback outcomes. The bounded desktop detail and operational log retain correlation without copying transcript bodies. See the lifecycle matrix.

S17 snapshots effective presentation preferences at typed and recognized generation admission. STT configuration refusal and unready health are separate from owner connection or typed model readiness. The startup status exposes fixed summaries while the existing local doctor can inspect requested asset paths.

S13 checks capture permission again after awaiting generation retirement. Whisper tracks an explicit-language fallback hint separately from confirmed detection. The persistent composer shares the existing session fence and command admission.

S12 distinguishes the supervisor-selected UI origin and bridge port from the default ports. Exact loopback origin admission and private mutual owner proof remain separate. Model requests carry admitted input modality as runtime context. Interruption screening takes its text reference from chunks whose playback started, retaining the reference for late recognition of that generation.


The [system infographic](diagrams/sam-system-architecture.svg) is a historical
V-B trust-boundary overview, not a complete current release diagram. The local
S8 candidate preserves those boundaries:
S1 saves assistant text before completion; S7 routes bounded committed-history
reads through the authenticated dispatcher/store and private requester reply,
never the shared event broadcaster. Signed keyset cursors bind session/revision;
inspection does not activate a session, mutate Memory or retire a draft.
The graphic does not enumerate these query/reply/cursor checks, internal material
selectors or C5 quarantine details. [Diagram scope](diagrams/README.md) records
those omissions; no new SVG rendering or visual inspection is claimed.

Isolated CONV-07 adds an explicit constructor-only
`IncrementalOptions` injection. Default runtime callers retain whole-answer TTS.
After authoritative completion/history retention, the candidate partitions the
existing speech projection, serializes TTS through a bounded two-chunk/four-item
pipeline and feeds one output call for the generation. Source/accepted sequences
and metering remain continuous; only final observed PCM acceptance plus successful
output drain complete delivery. Partial failure preserves text and never replays.
One retirement slot quarantines noncooperative synthesis; typed recovery remains.
No settings migration, frontend/provider/tool/Memory/recognition policy or new
dependency is involved. Synthetic timing is not acoustic/physical acceptance.

Unreleased V-E [conversation sessions](CONVERSATION_SESSIONS.md) use runtime-owned
authenticated New/Resume/launch-policy operations, an additive operational registry
and transactional persisted revisions. Private ready/change snapshots restore saved
history and current drafts; UI/socket/runtime/session/generation identities remain
separate. Switching blocks active work and retains old committed text. Existing
per-turn model routing, context/cloud limits and reviewed Memory authority remain.

Unreleased V-D [keyboard PTT](KEYBOARD_PTT.md) adds an explicit persisted input
mode and authenticated, session/gesture-correlated hold/release/cancel controls.
It reuses the single capture/STT path and TurnManager; presentation cannot commit
recognition or authorize capture while muted. Capture is blocked during responses.

The [system / trust-boundary diagram](diagrams/sam-system-architecture.svg) shows
presentation, core authority, external services and private persistence. The
[development conversation lifecycle](diagrams/sam-conversation-lifecycle.svg)
separates provisional recognition, core commitment, completed text and optional
delivery. [Editable sources and conventions](diagrams/README.md) preserve that
distinction; file-only vector checks are not rendered layout acceptance.

**2026-10-21 experimental source amendment:** [Visual Identity IV-B](VISUAL_IDENTITY_IV.md)
replaces the six independent WebGL sheets described in the released baseline below
with one indexed cube-sphere parent skin and three irregular openings. Six welded
charts are draw partitions of one connected domain. Immutable setup geometry,
shared body displacement/field, existing membrane clock and full-surface sampled
normals drive C1 lifting collars. High contact follows those actual openings.
Physical tier clearance, opaque resting skin/soft rims, nine/nine/ten draws and
High opaque-interior priming are provisional optics; Canvas/static and all input,
policy, lifecycle and governor owners stay unchanged. No new pipeline/dependency.
IV-C focused source tests pass; shader/GPU evidence and visual acceptance remain open.

[Responsive Presence IV-C](RESPONSIVE_PRESENCE_IVC.md) projects admitted provider,
turn and delivery facts into bounded presentation phases. It adds no authority.
Typed send/commit/inference/response/speech preparation remain distinct. Compact
startup/unload/retirement poses reuse existing geometry; reduced motion, hidden
suspension and governor ownership persist. Playback observation follows bounded
accepted writes and separate delivery identity; text completion is not audio drain.
Only Sam-owned browser profiles get a local translation preference; the private
asset/proof bootstrap and sandbox remain. [IV-D](INTEGRATION_VALIDATION_IVD.md) now
builds these sources through the canonical frontend script into ordinary-launch
static assets, adding content fingerprints/Vite entry manifest without changing
private resolution. A setup-only resource ledger handles partial shader/uniform/
buffer failure and idempotent disposal. Deterministic tests pass; GPU proof is open.

Core startup snapshots distinguish configured/pending route identity from an
available current route: an explicit unavailable reason suppresses current model
and provider until confirmed discovery succeeds. Operational runtime and supervisor
SQLite transactions explicitly close their handles on success and rollback. See
[core-experience evidence](CORE_EXPERIENCE_ACCEPTANCE.md) for composed and real checks.

Sam is a supervised modular monolith with a separate ambient presentation client.
The installed `sam-ambient` command starts `sam-supervisor`, the authoritative
`sam-core`, and an optional static `sam-ui` server. The supervisor opens the UI
after its HTTP readiness, while core startup continues visibly in the window.
Presentation failure never becomes a core crash/restart condition.

## Trusted lifecycle

Provider cleanup reports success only after model absence or stopped serving is
confirmed. Missing confirmation is failure; external ownership and bounded exit
remain unchanged. See [core-experience evidence](CORE_EXPERIENCE_ACCEPTANCE.md).

Operational conversation state uses short transactions whose handles close on
both successful and exceptional exit. Transaction completion alone is not handle
release; this matters to Windows shutdown/recovery and isolated runtime stores.

The supervisor contains no LLM/provider logic. Trusted argv specifications launch
components, whose instance-correlated readiness records distinguish initialization
from health. Crashes trigger bounded backoff; three failures within 60 seconds
enter crash-loop handling/safe mode. Capability authority is revoked before
critical restart. Child stdin carries an initial private owner bootstrap and subsequent graceful stop requests; the core can
relay a direct UI quit over its instance-bound stdout lifecycle channel. Quit is
not a tool and cannot launch a process or restore authority.
On Windows the version launcher runs the resolved entry point in its existing
child process; POSIX uses `exec`. This keeps lifecycle pipes and process identity
attached to the component the supervisor actually monitors.

## Core and UI

Owner Console capabilities use the shared tool registry/policy/lease/executor;
manual action admission binds server-created connection identity and replay
sequence without altering conversation ownership. See [agency contract](AGENCY_CAPABILITIES.md).
The separate [owned browser](OWNED_BROWSER.md) has no UI owner binding and only
bounded scripts-disabled public HTTPS inspection. Browser/model content remains data.
The [agency simulator](AGENCY_FOUNDATION_I.md) proves exact approval, inert results,
cancellation and typed recovery using fake inference/local browser fixtures. Shutdown
revokes authority and cancels execution before owned-browser resource cleanup.
Durable memory uses a separate app-data SQLite store and the shared capability
boundary: [Memory Foundation I](MEMORY_FOUNDATION_I.md). A stable database owner
principal is distinct from ephemeral owner authentication. Owner-only CRUD is
hidden from model schemas and denied without a live direct-owner action. Only
typed `memory.propose` is model-facing; exact approval can store an unreviewed
candidate, and separate owner review/correction admits it to recall. Provenance
stays pinned to turn/generation or actual completed tool/page action, never
client-supplied trust. No automatic transcript/page/model-prose import.

Reviewed Personal/current-workspace lexical recall yields at most six whole entries
within 4,800 context characters. A named provenance-labelled user-context message
is distinct from system instructions, current question, history and tool results.
Stored text is data, not authority. All memory remains local/private; cloud routes
receive none even with ordinary question cloud opt-in. Empty/failed recall preserves
the existing text path. Transactions guard ownership before commit, enforce
revisions and remove replaced/deleted content rather than storing plaintext history.
Memory UI is separate from conversation/Console. Schema/open/lock failures are
bounded and recoverable by owner refresh after repair, never automatic erasure.
Semantic retrieval and person/consent extensions retain the
[memory authority contract](MEMORY_AUTHORITY_CONTRACT.md) as future seams.

The supervisor's `OwnerWindow` uses Playwright's private pipes to launch an installed
Chromium-family browser with `.sam/owner-ui-profile`, never the owner's browsing
profile. Main-frame proof bootstrap and authenticated WebSocket connections are
specified in [Owner authority](OWNER_AUTHORITY.md). Closing this context requests
orderly shutdown, not crash recovery. Ordinary browser/debug tabs have no owner
proof; unavailable owner windows fail closed. Tauri's bundled main window uses
private supervisor proof RPC instead; neither frontend receives the root secret.
An OS-released per-root lock prevents competing supervisors. The dedicated app
process exiting requests the same idempotent graceful shutdown as Ctrl+C; normal
browser tabs remain independent because their lifetime is not a reliable signal.

`SamRuntime` owns conversation state, the event bus, cancellation registry, voice
adapters, provider router, tool executor, and session persistence. React/TypeScript
consumes versioned events over the localhost WebSocket bridge. Its reducer rejects
stale events and coalesces high-frequency visualization updates. Text, approvals,
provider/model selection, and connection status stay secondary to the ambient
field. Visual preferences use the typed runtime-settings boundary and persisted
preference store; adaptive resolved quality remains renderer-local and is not
persisted as user intent.

Provider discovery is an explicit frontend operation beside the transport state.
Rescan/model-select commands have unique ids; core discovery events echo the id,
and the client retains the latest id across completion to reject late older scans.
The transport epoch separately rejects events from earlier WebSocket connections.
Core discovery serializes replacement scans and publishes scanning, ready,
blocked or failed results. A definitive empty result clears active model
availability; persisted last-good model preference remains separate. Disconnected
catalog and selection data are last-known only, and a new `system.ready` is the
authoritative reconnect snapshot. Command acknowledgements have a bounded wait,
while a terminal discovery event can itself release the command's pending UI state.

`TurnManager` is the core authority for voice lifecycle transitions. A text turn
is committed by the runtime (through `accept_text_turn` when voice is active);
an uncommitted voice turn enters through
capture, VAD and STT, then both use the same model generation, delivery ledger,
cancellation token and speech path. Voice STT `transcript.final` is evidence,
not commitment: only `turn.committed` adds the user utterance to the committed
UI transcript. Typed `transcript.final` carries `source=text` and may commit at
acceptance. The frontend reducer is a single correlated projection of core
state, not a second independent conversation controller. It keeps a tentative
candidate ID separate from the active turn, retires superseded/terminal IDs,
and rejects late turn/generation events. An input pipeline that stops before
commit publishes `stt.cancelled` and IDLE; this is idempotent and does not
cancel an already committed model response. Capture health is reported apart
from generation failure, so speech input loss cannot make a healthy output
turn disappear. Model completion and speech delivery have separate terminal
outcomes: a later synthesis/playback exception emits `tts.failed`, preserving
the committed text and the model's completed result.

Connection epochs reject callbacks from old sockets. A fresh `system.ready`
snapshot carries the core's current turn/generation IDs when a turn is active;
the frontend reattaches only that identity. Core text commands echo their
originating command ID on acceptance or pre-acceptance terminal events. A
correlated lifecycle event can release the pending UI command before its ACK;
even a terminal event discarded as stale for conversation display releases its
own pending command. Late ACK/rejection cannot reopen it. Pending Controls do
not gate a fresh typed request while the core connection and model route remain
available. Rescan changes availability for future
turns but never silently replaces the model already chosen for an active
generation. The UI disables new text submission when no model is active.

V-A validates session identity before any client timer/action side effects.
Same-session correlation retires command bookkeeping even when an older event
cannot change conversation display. Commitment, rejection and precommit terminal
events clear only their matching typed wait; ACK alone does not prove commitment.
New local typed submission takes precedence over old speech/error presence.

On supersession, `SamRuntime` captures the predecessor's generation, turn,
cancellation, terminal, delivery and command identities. It cancels the token
and running task, retires the model terminal and queued speech, then admits the
successor without waiting for a provider or playback adapter to finish. A
pre-start queued generation observes its cancelled token so its terminal path
still runs. The old task may finish later, but its token and generation checks
discard late model output and cannot clear the new generation's active state.
Committed voice handoff checks a monotonic generation epoch after its await;
if typed input arrived meanwhile, the older handoff cannot reclaim authority.
`response_done` signals released conversation ownership; an adapter that
ignores cancellation may still have a detached request until it returns. The
HTTP transport itself binds token cancellation to the request task and closes
its response stream on unwind. Generation and speech-delivery completion remain
separate so interrupted playback does not delete committed assistant text.

Explicit model cancellation uses the same captured-owner retirement as
supersession. It publishes at most one model terminal and releases active
ownership before acknowledging Stop, without joining a noncooperative adapter.
`TurnManager.on_model_cancelled` returns matching active inference to IDLE and
disposes its provisional interruption candidate. The typed response monitor
waits for logical `response_done`, including capture-error cleanup. Stop speaking
still targets delivery alone. Late inventory/health results recheck cancellation
before installing a model or dispatching inference.

Delivery retirement also covers the asynchronous gap after completed model text
and before the first TTS event/playback ID. Stop speaking can retire that completed
response's delivery owner, but cannot cancel live inference. A correlated
`tts.cancelled` preserves the completed model terminal/text and settles pending
delivery to IDLE; canceled work rechecks its token before beginning TTS. Repeated
Stop cannot emit another delivery terminal or relaunch synthesis after late unwind.

Rescan/owner-disconnect cancellation waits at most 250 ms for the previous model
operation. A noncooperative task remains tracked and serialized; no replacement
external operation starts while it is retiring. Its old epoch cannot activate a
route or publish a late failure over a new operation. Report failed/retiring,
retain the selected identity, and require a fresh Rescan before asserting Active.
Completion callbacks are registered once per operation and cannot clear a newer
scan. This is a cancellation grace, not a longer provider/model timeout or retry.

Capture endpoint waits are owned by `TurnManager`/`VoiceInputPipeline`, including
the bounded candidate-duration path. Provider adapters own model stream and
first-useful-content deadlines; the frontend owns a 30-second command ACK
bound. There is no new universal STT/TTS/playback deadline in this pass.
Deterministic tests prove state and correlation behavior; physical devices,
actual provider timing, and real speech latency remain integration gates.

Post-0.2.3 physical beta exposed a playback/listening ownership gap. Playback
PCM is available after output gain, and capture PCM is available before VAD/STT,
but independent PortAudio streams do not supply aligned render/capture timing
or AEC. The current text-reference echo guard cannot make a prompt acoustic
human-origin decision. On `dev`, TTS completion no longer promotes an
unverified candidate, and a candidate monitor retains its playback generation
for later text-reference screening after the active pointer clears. Rejection
after playback returns to IDLE; monitor teardown retires unresolved candidates
against the monitor's original turn manager. These are safety/identity
corrections, not
acoustic source separation. The proposed audio boundary and remaining
candidate rules are in [post-0.2.3 beta diagnosis](POST_0.2.3_BETA_PLAN.md).
No acoustic processor or early barge-in claim is implemented yet.

An optional [offline AEC3 probe](AEC_PROTOTYPE_2026-09-30.md) now tests fixed
16 kHz/10 ms capture-render pairs, latency-corrected separation and full reset.
The selected extraction binding failed the integration gate. It is not imported
by runtime audio, and no live reference buffer or early-interruption path exists.

The [Windows filter-mode probe](AEC_WINDOWS_FILTER_PROBE_2026-10-01.md) uses an
optional authored C++/COM shim and the installed OS DSP, not PortAudio replacement.
Its near-end gate passes, but echo reduction fails; it remains outside runtime.
The [full upstream M153 APM comparison](AEC_FULL_APM_GATE_2026-10-07.md) uses
a separate hash-pinned Windows library and Sam-authored C ABI. Processed output
fails near-end onset preservation; initial linear output fails changed-delay recovery.
[IV-B](AEC_APM_DIAGNOSIS_2026-10-07.md) repairs known external-delay alignment,
but public-statistics readiness plus linear VAD fails unannounced delay changes,
and additional render spectra fail rejection. No ownership engine is selected.
It remains optional offline tooling, with no imports/dependencies in production
voice. A passing engine and reproducible owned build still precede integration.

[Sam Visual Engine v1](VISUAL_ENGINE_V1.md) remains the authoritative shell-neutral
renderer, audio/state and visual-settings specification. `dev` implements its
Stages A-D: a typed envelope-only adapter and isolated WebGL2 spheroid with bounded
continuous state/audio motion, batched lifted membrane fragments, analytic lights
and sparse environmental particles, with Canvas/CSS fallback. It also implements direct pointer/touch rotation,
damped inertia, persisted typed visual settings, profile-capped mobile emulation and
measured quality adaptation. Spectral extraction, prosodic mapping and human visual
acceptance remain pending. The WebGL body and membrane share a deterministic
object-space field. [Visual Identity II](VISUAL_IDENTITY_II.md) replaces the previous
domes with six attached curled sheets, immutable carrier derivatives and actual
geometric flex. Coordinated receptive/working/speech response uses existing state
and measured envelopes. Nine Low/Medium draws or ten High draws include bounded
sheet ordering and High opaque-core depth priming; fine satin normals and denser
sampling refine High. Fallback, pixel/cadence/profile caps and audio authority
separation remain. [Identity III](VISUAL_IDENTITY_III.md) adds shared-film optics,
bounded High ambient-contact shading from the same seeded sheet/curl descriptors,
and one world-space crest over body/skin/near particles using the existing ripple
clock. No new renderer pass, signal authority or resource owner is introduced.
[Palette/readiness](LIVING_PALETTE_AND_READINESS.md) uses three cyclic color banks
with the existing independent palette clocks and quieter film. A pure frontend
projection of correlated discovery/lifecycle state supplies persistent status,
scoped elapsed waiting and optional typed provider visual cues. Confirmed unloaded
is retained as a frontend fact, not parsed from reason text. Stale reconnect remains
last-known until fresh readiness. Provider work never becomes Thinking, speech or
turn authority; provider control/admission/ownership and wire events are unchanged.
Engine-owned elapsed-time clocks separately advance orientation,
relief, material shears, palette evolution, lighting and particles; pointer ownership
temporarily reduces the material rate without resetting phase. The existing quality
tiers retain the same broad field, with optional fine samples only on higher tiers.
A visual-only AmbientReactivity layer smooths existing reported envelopes into
bounded perturbations of those autonomous systems; it carries no microphone,
speech or conversational authority. [Sam Orb visual direction](VISUAL_DIRECTION.md)
records remaining artistic work. The compiled static bundle uses the real event decoder
and reducer.

## Native shell boundary

The thin Tauri 2 executable owns only a native window, single-instance focus,
native identity, one trusted supervisor child, and close coordination. React still
owns presentation and speaks protocol-v1 over the localhost WebSocket. The Python
companion still owns supervision, core/runtime behavior, models, voice, policy,
tools, persistence, and updates. Tauri exposes no general filesystem, shell, or
process capability to the frontend.

```mermaid
flowchart TD
    Tauri[Tauri executable] --> React[React UI]
    Browser[Browser / app-window fallback] --> React
    React <--> WS[localhost WebSocket]
    WS <--> Companion[Python companion]
    Companion --> Supervisor[Supervisor]
    Supervisor --> Core[Core runtime]
    Core --> Models[Models]
    Core --> Voice[Voice]
    Core --> Policy[Policy and tools]
```

Development mode starts the trusted checkout command with `--no-ui`; release-mode
source resolves only `companion/sam-supervisor[.exe]` under Tauri's resource
directory and passes a writable per-user application-data root. A frozen supervisor
may launch only fixed sibling `sam-core` and `sam-ui` executables. Normal native
close emits a fixed event into React, which opens Sam's existing Quit confirmation;
only acknowledged runtime shutdown enables the window to close. A bounded native
exit fallback terminates only the supervisor child it created.

The source tree includes the companion/resource layout and guarded Windows NSIS
assembly path, but packaging, signing, antivirus review, and installer acceptance
are separate release gates. Browser and Chromium app-window modes remain supported.

## Configuration and readiness

Core Experience V adds `control.model.unload` at the authenticated local-control
boundary, naming the exact idle route. LM Studio reuses inventory-verified unload;
the runtime fences generation until terminal, preserves desired identity and reports
unloading/unloaded independently from active. Reload uses existing exact selection.
An explicit owner unload never grants service/process ownership; conditional Quit
cleanup retains its existing rule. No named profile or automatic swapping is added.

`control.recognition_language.set` saves the authenticated owner's Auto/en/es
choice in runtime SQLite metadata. It replaces only idle capture; active utterance
or response blocks it. Ready and acknowledged state expose the actual next-stream
mode separately from readiness/effective voice. A saved owner choice overrides the
startup language default; other configured codes remain supported.
`visual.surface_flow` uses the existing full visual-settings command/persistence
path. Missing legacy keys inherit Motion speed; independent transport clocks feed
both renderer backends, while light/palette/body clocks keep Motion speed.

`SamSettings` is the validated, versioned user-intent boundary. Standard-library
TOML loading merges safe defaults, per-user and workspace files, bounded `SAM_*`
environment overrides, then options explicitly present on the CLI. The same
resolved values feed supervisor launch specifications and direct runtime/doctor
commands. Unknown fields fail closed. Credentials are adapter environment/service
configuration, and learned last-good provider/model data remains operational
SQLite state; neither is written into user TOML.

Doctor probes existing adapters and produces bounded facts. A pure readiness
classifier maps them to stable user/action categories, providing the shared seam
for a future installer without giving installer logic separate dependency rules.
It does not install applications or download models.

## Voice and providers

### Inference route and future spoken controls

LM Studio inventory distinguishes successful available/empty from timeout, CLI
failure, unavailable executable and malformed response. Bounded complete stdout
reads never turn failed discovery into an empty inventory. The refresh owner makes
at most four transient attempts (0.5/1/2 s backoff); a cold timeout is retryable,
generic CLI failure requires observed service life. Successful empty/permanent
failure ends recovery. Refresh epochs, cancellation and disconnect retire attempts;
late results cannot adopt a route. Runtime retains latest exact desired identity
separately from requested/loading/confirmed active. Actual bootstrap publishes
loading only when load begins; readiness follows endpoint confirmation. Failed
inventory preserves an existing valid route. See [cold recovery](COLD_PROVIDER_RECOVERY.md).

The configured provider/model pair is currently spread across `ProviderSettings`,
CLI discovery arguments, `SamRuntime.provider`/`_model`, and the selected provider
adapter. `ProviderSettings.base_url` and `local_compatible_url` identify at most
one configured endpoint each; there is no named connection/server/API profile
catalog. The runtime's immutable `CommittedInferenceTarget` is a per-turn snapshot
of the provider instance, router, model and availability reason. Both text and
committed voice turns capture it before asynchronous generation. Every model and
tool round routes explicitly through that snapshot. The selected provider/model
may change only for later turns. Discovery adopts provider/router/model together
without yielding; a scan completing during an active turn rejects the new route
and preserves the current one. A blocked or unavailable explicit selection cannot
fall back to another provider/model. Startup's existing sole-model auto-selection
is separate from an explicit switch.

Future routing identity needs `(configured profile id, provider id, model id)`.
The profile should resolve a preconfigured endpoint and credential reference
outside conversation text. URLs may be configuration values, but secrets, API
keys and authorization headers must never be route identity, protocol payload or
diagnostic data. A trusted atomic switch must validate a complete target against
its own catalog, then publish accepted, unavailable, ambiguous, discovery-needed
or failed status. It must not show a newly selected route before the next turn
can actually use it. An ordinary switch requested during generation or speech
is blocked and never mutates a committed generation's route. A recognized
control from ordinary STT can execute before model commitment. Active-response
barge-in control policy is deferred.

Voice-controlled switching is explicit product direction, alongside other future
voice-operable controls. Core now has a small typed `LocalControlIntent` and
`LocalControlResult` boundary for exact provider/model selection and Stop speaking.
The UI's existing control commands enter this boundary. A model-selection command
acknowledges that discovery started without holding the command dispatcher; the
terminal `provider.discovery` and `local.control` events report the final result.
An active response blocks selection. Explicit unavailable or failed selections
keep the previous valid provider/model, and a returned provider/model that does
not match the exact request is rejected. Provider, router and model are adopted
together before any later turn can snapshot them; no silent fallback occurs.
The ordinary `VoiceInputPipeline` has an optional synchronous typed recognizer
injected by trusted core code. After final STT and before `turn.committed`, it
executes recognized controls locally and retires the uncommitted input; other
transcripts follow the existing commitment path. Tests use synthetic typed
intents, not phrase parsing. The separate active-response barge-in path has no
control interception yet. Natural-language recognition, spoken acknowledgement
and real provider switching remain deferred. Bounded diagnostics record kind,
outcome and route IDs without credentials or the full utterance.

### Audio ownership checkpoint

Core owns operational audio health at the operation that observes it. Capture
reports `voice_input` on the first frame or capture failure; STT reports `stt`
after stream creation or on a typed recognition failure; synthesis reports
`synthesis` on first PCM or producer failure; output reports `playback` after
playback or on consumer failure. Each `component.health` update changes only
that subsystem's frontend health fact. Configured STT/TTS backend names and
microphone/output enable switches remain separate from attempted-operation
health; an unattempted path is not claimed healthy. The frontend projects these
facts into status and bounded diagnostics without inferring another subsystem's
health. Failure retires the matching input/output activity source. Capture/STT
failure does not change model eligibility, while synthesis/playback failure
preserves committed answer text and ends only delivery with `tts.failed`.
Recoverable capture retries remain bounded; a terminal input failure can be
restarted by enabling the microphone again. A later successful operation clears
its own degraded health. This behavior is covered with fake failures; real
device absence, permissions, service startup, output loss and recovery timing
still require physical integration validation.

The audio producer/consumer boundary is deliberately pull-based. One
`SoundDeviceCapture.frames` iterator reads a fixed 20 ms PortAudio block only
after `VoiceInputPipeline` has finished processing/pushing the preceding block.
Its pre-roll is a duration/timestamp-bounded 200 ms deque (64-frame cap; normally
ten 20 ms frames). Older pre-roll frames are
discarded only before a speech candidate opens. Once STT opens, each frame is
awaited at `push_audio`, so a slow STT consumer stalls capture rather than
growing a Python frame queue. Real-time PortAudio input may then overflow; the
adapter raises `AudioInputOverflow` and aborts that utterance, never silently
submits discontinuous speech. The whisper.cpp adapter copies PCM into one
per-stream bytearray capped at 120 seconds, clears it after WAV encoding and on
all terminal paths, and caps the HTTP result. This adapter does not stream partial
STT results yet. `AudioFrame` holds immutable bytes copied from the input
stream; gain creates a new frame except at unity.

System TTS currently synthesizes one bounded WAV (32 MiB maximum) before
yielding immutable PCM frames; it is not a live streaming synthesizer. The
runtime scales one yielded frame at a time, and playback awaits each
PortAudio write before requesting the next. There is no PCM-frame queue between
synthesis and playback. Playback failure or cancellation now explicitly closes
the metering iterator and nested TTS iterator, releasing any retained WAV/PCM
buffer. PortAudio output underflow is counted and playback continues; cancelled
output aborts and closes its stream. The separate `BoundedSpeechQueue` holds at
most eight text chunks, not PCM frames. `enqueue` backpressures; the delivery
ledger separately caps generations, chunks and generated characters. Cancelling
a generation removes its queued/in-flight chunks; no old text or PCM is eligible
for a newer generation. The event bus caps each subscriber at 64 by default,
coalesces/drops lossy audio level events, and backpressures durable events.

For visual reactivity, the capture pipeline and barge-in monitor measure input
RMS/peak (and VAD probability) from gained PCM as `voice.level`. The runtime
measures output RMS/peak from volume-scaled PCM after the blocking output write
accepts each at-most-20-ms block (`tts.level`, source `playback_write`). No
synthesis-only sample can light the Orb. This observes device submission, not
sound emitted by a physical speaker; PortAudio/device buffering remains a timing
uncertainty. Delivery completion waits for `stream.stop()` to drain. A trusted
optional observer failure cannot abort speech; cancellation/retired identities
reject late observations. These are source-specific protocol events, not a new
semantic or shader channel. The frontend reducer rejects stale turn/generation
events and retains a separate playback generation through tentative input and
model completion; `VisualInputAdapter` carries separate input/output samples, retires
them on cancellation/failure, and expires them after missing updates or a long
suspension. It owns freshness, while `AmbientReactivity` owns the visual
attack/release and bounded modulation. No audio-side visual smoothing was added.
Physical queue timing, device behavior, acoustic output and waveform feature
quality remain unverified.

`SamRuntime._voice_loop` creates a `VoiceInputPipeline` for ordinary capture;
`_monitor_barge_in` independently creates a capture iterator while a response
is active. `SoundDeviceCapture.frames` opens a PortAudio input stream per iterator,
binds its cancellation token to abort, yields copied PCM frames, and closes the
stream in `finally`. The ordinary pipeline owns its STT stream from VAD opening
through finalization/cancellation; an interruption candidate has its own token,
turn ID and STT stream. The whisper.cpp stream checks its original token and
context cancellation ID, stops accepting frames after finalization, bounds its
audio buffer and cancels the HTTP task on token cancellation. Retired candidate
finals are checked against current turn/candidate identity before publication.

V-B seals a recognition stream before its first finalize await. Concurrent
finalizers and writes after sealing are rejected without additional worker tasks
or waiting locks. Active-original-token cached success is idempotent; failed or
canceled streams cannot retry. Recognition/context checks at the pipeline and
adapter reject late callbacks before evidence publication or commitment. Polling
remains provisional; explicit finalization must return final evidence. Supporting
confirmed-language updates use request epochs, never forced-decoding evidence.
Common locales normalize to primary selectors (`es-ES` → `es`, `en-GB` → `en`);
no dialect/code-switch detection is implied. Error bodies and reflected exception
details cannot enter routine STT operational tracebacks.

`_deliver_assistant` owns one generation's speech queue entry, TTS iterator and
`AudioOutput.play` call. System TTS owns its synthesis subprocess and PCM buffer
until its iterator finishes or cancels; it kills/waits for subprocesses in
`finally`. Playback owns a separate PortAudio output stream and closes it on
completion/failure/cancellation. Generation/cancellation IDs guard delivery
events and cancellation, while the speech queue/ledger track generated, queued
and spoken text. These stages have separate resources but synthesis and playback
share one generation token and run in one delivery task. The source audit found
no demonstrated late audio callback that can revive a retired turn; device and
real timing behavior remain unverified.

`audio_settings.input_gain` is applied to `SoundDeviceCapture.set_gain` and read
per yielded capture frame, so a setting change affects the active stream's next
frame. `output_gain` is read when each synthesized PCM frame passes through
`_metered_tts_frames`, before metering and playback, so it affects later frames
in active playback. Both are bounded to 0–2 and persisted. Neither changes the
OS device gain. The later full audio pass owns queue/backpressure and PCM buffer
lifetime, device availability/shutdown/reconnect, audio-derived visual features,
and real STT/TTS timing; this checkpoint does not validate those paths.

Bounded PCM frames connect sounddevice, WebRTC VAD, the loopback whisper.cpp
final-STT adapter, the turn state machine, and system TTS. Interruption first
becomes a candidate. During playback, VAD alone cannot commit it: final candidate
text must be credible and probable overlap with current assistant output is rejected
before it becomes a user turn. Shared cancellation IDs reach model/TTS/tools. A delivery ledger records
generated, queued, and spoken chunks. Real hardware AEC remains future work.

Each interruption candidate owns one STT stream. Finalization removes that stream
from the capture path before awaiting its result; final/rejected/cancelled streams
cannot receive further frames. Confirmations pass through the interruption controller
before event publication. Capture, STT, synthesis and playback operational health
use distinct `component.health` identities, independently of model state. Input failure disposes only
tentative candidates; it cannot force a healthy response's playback OFFLINE.

TTS keeps the existing `synthesize(text, voice, language, cancellation)` PCM-frame
iterator. Each frame carries format/sample-rate metadata; synthesis may buffer
internally (System.Speech) or stream, while playback remains a separate adapter.
Optional immutable `SpeechCapabilities`, `SpeechVoice`, `VoiceSelection` and
`list_voices()` expose provider identity/selection without vendor concepts in core.
Response-language detection runs locally off the event loop; short/ambiguous text
uses confirmed STT or recent response/configured language. Installed Windows voices
resolve exact locale, same language, then configured/system fallback. eSpeak
receives a language selector and resolves installed voices externally.
Network speech is currently refused by the runtime even when cloud LLM routing is
enabled. A future network speech adapter requires separate explicit trusted
opt-in and external credential configuration. Rich prosody/style can later extend
adapter options when a real backend needs it; no vendor SDK or unused emotion
schema is present. New adapters must retain cancellation and PCM-format contracts.

At startup, bounded discovery checks explicit local configuration, Ollama's
configured/default endpoint, LM Studio's conventional or CLI-reported local port,
and an additional explicitly configured compatible endpoint. Selection requires,
in order, a valid explicit model, a valid last-successful local model stored in
SQLite, or exactly one installed local conversational model. Several candidates
remain blocked for owner choice; explicit choices are never silently replaced.
LM Studio uses its published [status CLI](https://lmstudio.ai/docs/cli/serve/server-status)
and model inventory/API boundaries: `lms ls` identifies installed models while
serving/native metadata identifies models actually loaded. Compatible-only servers supply their
advertised model IDs, excluding declared/named embeddings; Ollama models must
declare completion capability. Diagnostics stay read-only. Application startup
can run structured `ollama serve` / `lms server start` with short readiness bounds.
LM model loading is a separate cancellable 180-second phase; only an explicit,
remembered, or sole installed chat model is auto-loaded. Multiple candidates
require owner selection, and no downloads occur. The UI connects before this
potentially long load, receives truthful lifecycle events, and can request a
fresh bounded discovery through the trusted control boundary. Existing services
are never claimed merely because discovery finds them. Successful Sam start/load
actions establish independent service/model provenance; model selection alone
establishes neither. Direct Ollama process handles remain process-local. LM Studio
service/model provenance may cross a managed core Restart only under the supervisor's
random application-lifetime identity; the same SQLite record is inert for a later Sam launch.
Graceful Quit defaults to keeping both. An explicit owner preference may first unload
a Sam-loaded LM Studio model through bounded structured `lms` argv, then stop a
service only when Sam started it.
Selecting either conditional preference does not grant authority over a provider
or model already running before Sam. The current service/model eligibility is
reported in Controls and Quit confirmation. Cleanup merges discovery snapshots,
unloads each Sam-loaded model at most once, then stops each Sam-started service
at most once. Results distinguish success, unsupported, failure and ownership
skips; cleanup failure never blocks Sam exit. LM Studio uses `lms unload MODEL`
and `lms server stop`; the latter stops serving, not the desktop app.
Core retirement gives non-cooperative response tasks a two-second grace period
before detaching them; token cancellation and stale-generation guards still
prevent late output from claiming a new turn. Exit cleanup has an 18-second
overall bound inside the supervisor's 24-second core-stop window.
I1-C4 acceptance found that the managed stop
implementation excluded stdin drain and post-escalation reap from that configured
window. The isolated I1-C5 repair gives each
admitted managed process one retained stop owner and monotonic deadline covering
all caller waits. It reserves up to one second inside the existing budget for
escalation/reap observation; a request or timeout never proves reaping. Typed
outcomes distinguish native exit, pipe closure, own resource release and the
child's separate cleanup report. Pending/failed cleanup blocks replacement.
The manager attempts independent component stops together under one overall
deadline and retains unresolved process/monitor ownership. Its CLI emits bounded
instance-correlated SAM_SUPERVISOR_CLEANUP and code 3 when orderly exit cannot
confirm cleanup; live-loop observers are never claimed durable after process exit.
Pre-managed spawn/bootstrap remains a separate launcher-owned boundary, reported
unresolved if its monitor outlives shutdown. No limit was raised. Real native and
full application acceptance remain separate from fake/synthetic Windows proof.
The isolated I1-C3 cleanup candidate retains one
system-TTS operation through native exit, pipe closure and task/file cleanup.
Revocation fences delivery immediately; bounded close callers receive completed,
pending_quarantined or failed evidence, never an inferred native-reaping claim.
Runtime attempts independent component closes within a four-second caller wait
(including the existing response grace), retaining pending operations. The core
CLI rechecks after external cleanup and reports unresolved ownership through a
bounded instance-correlated SAM_CLEANUP record before abnormal exit code 3, avoiding
blanket asyncio task cancellation of transport futures. The supervisor preserves
that disposition separately from the core process stopping. Library embeddings
must retain the owner/loop or provide their own explicit unresolved-exit boundary.
Explicit diagnostic speech probes use the same unresolved-exit guard; they do not
discard a quarantined adapter while proceeding to unrelated diagnostics.
Ollama has no model-unload claim in this layer; compatible/remote providers report
unsupported. Restart, Emergency Stop, rescans, and future launches do not acquire or
apply exit-cleanup authority. Cleanup failures are logged and cannot block shutdown.
Because provider APIs do not expose a universal resource-incarnation token, Sam never
reconstructs service ownership from a PID. If the external world replaces a same-ID
LM Studio model within one supervisor lifetime, Sam can verify only its current ID,
not an unavailable incarnation token; this is a documented adapter limitation. No
authority or settings are granted by model-generated content.
Ollama and OpenAI-compatible adapters retain the existing provider interface.
Endpoint protocol support, not a conventional port, determines compatibility;
discovery names describe probe routes rather than authenticated vendor identity.
Transparent local inference routers such as NVIDIA PAIR are a future compatible
backend direction through these endpoints, not an implemented PAIR integration.

## Capability policy

An explicit immutable registry declares schema, risk, platform, timeout, and
side effects. Runtime code validates scope and invocation-specific approvals.
Authorized paths reject traversal and resolved symlink/junction escapes.
Bounded process argv uses `shell=False`; execution still has owner OS permissions.
Global revoke advances the authority epoch, invalidates approvals/leases, and
cancels compatible work. Tool schemas and invocation arguments are recursively
immutable after trusted construction. The model cannot authorize itself or restore
authority.

## Persistence and updates

SQLite stores committed text, security epoch, component state, a bounded crash
journal, and update transactions. Raw audio and in-flight work are not restored.
Versioned artifacts remain separate from live code; trusted validation precedes
atomic `active.json` replacement. The stable launcher resolves and re-hashes the
active core's fixed entry point on each restart. Candidates become last-known-good
only after health observation. Failure restores the previous version; double
failure enters safe mode. Candidate content is re-hashed after observation and the
rollback target must retain its persisted trusted hash. Supervisor self-update
requires a later trusted bootstrap.

## External adapters

Models, STT, TTS, and platform capabilities are replaceable adapters. Sam now has
a bounded MCP stdio client for trusted configured local capability servers. It
implements current per-request metadata/server discovery, paginated tools/list,
tools/call, cancellation, and stdio
shutdown without a new SDK dependency. Streamable HTTP is a future transport;
legacy SSE is intentionally excluded.

```mermaid
flowchart TD
    Model[Model / planner] --> Policy[Sam policy + exact approval]
    Policy --> Adapter[External capability adapter]
    Adapter --> MCP[MCP client / stdio transport]
    MCP --> Server[Configured local MCP server]
    Server --> Backend[OS / application backend]
```

Discovery creates recursively immutable, collision-safe Sam descriptors. All
external tools are approval-required external side effects. Sam checks a catalog
fingerprint again before execution; results remain untrusted bounded data. Existing
lease epochs, Emergency Stop, cancellation, stale-generation, and audit rules stay
authoritative. Models and workspace config cannot supply server launch details.

Deskwright remains a future Linux GNOME/Wayland server launched as a trusted local
command below this boundary. Semantic actions and headless/private desktop sessions
are backend behavior, never a policy bypass. Delegated workers are also future;
none owns supervisor/update authority.

## Release assurance

Local scripts remain authoritative for development. GitHub Actions repeats the
deterministic Python and frontend quality gates on Windows/Linux, then builds the
wheel/source distribution and installs the wheel for a CLI/metadata smoke check.
Live provider/audio checks and publishing are deliberately human-controlled.

## Diagnostic launch boundary

[Diagnostic mode](DIAGNOSTIC_LAUNCH.md) reuses normal supervisor/owner launch.
The supervisor alone rotates operational JSONL; supervised children send filtered
records on existing stdout. No transcript/audio/proof recording or new authority.
The shared supervisor parser owns composable verbosity, console and explicit-log
options; `Diagnose Sam.cmd` tail-delegates as a preset. Python holds successful
interactive sessions when requested, while the CMD wrapper retains bootstrap/runtime
failures once. Verbose records use the same positive privacy schema, not raw DEBUG
messages. Only the parent writes a chosen log; per-file OS locks prevent shared
path rotation races across workspaces. Session retention flags affect only final
owned-resource cleanup, never settings. Provider retention does not imply model
retention; model retention implies keeping the endpoint. No UI/auth/native authority
or external process-ownership change is introduced.

Conversation instrumentation projects authoritative EventBus events synchronously
without adding subscriber backpressure. Projection failures do not fail events or
commands. Runtime-owned bounded timers correlate commands, generation-local HTTP
headers, first tokens, STT and delivery. No diagnostic timer alters turn ownership
or grants authority; raw payloads and transcript/model text are excluded.


### S5 internal desktop mode experiments

The ordinary WebGL backend accepts a validated constructor-only mode, default
living-connected. Gold substitutes material response; Wireframe shares the body
vertex buffer/deformation and adds static deduplicated edge indices plus depth/
line sequencing. They reuse the resource ledger and clocks, remain GPU-unverified,
and are absent from public preferences/protocol. See S5_GOLD_WIREFRAME_CONTRACTS.md.


### S6 material experiments and lifecycle hardening

The same constructor-scoped mode now admits Lava/Synthwave, with an optional
explicit family or uint32 palette seed for those two only. Curated selection is
resolved at setup; it adds no setting, protocol, data store, clock or GPU resource
family. Material source modules reuse existing field/lighting/tone-map contracts.
Disposed backends permanently reject further GL work; successful fresh construction
clears only the retired initialization diagnostic. See S6_VISUAL_MATERIAL_AND_RESOURCE_CONTRACTS.md.


### S7 read-only saved history

The existing authenticated Conversation dispatcher now handles bounded history reads.
SQLite supplies signed session/revision/high-water keyset pages over existing records;
no schema migration or second database. Private results use a direct requester reply,
not event broadcast. A snapshot feature flag avoids unsupported calls to older cores.
Client/reducer hold one bounded read projection separately from live transcript and
composer; selection is inert and Resume alone activates sessions. See the S7 protocol
matrix for authorization, cursor, retention and ephemeral dedup bounds.


S10 keeps beta identity/configuration preview in the offline release checker, not
in a privileged UI/protocol path. It rejects live-path overlap and inherited
overrides, but neither launches nor creates the proposed profile. The historical
infographic is not a complete release-state or isolation acceptance diagram.

## Owner review and appearance controls

Owner review, cancellation and authorization remain scoped to the current connection and authority. The console keeps a short recent list with selected observations within reach. A model recommendation consumes its input only when the core confirms the one-use handoff. Browser failures are presented as fixed user-facing outcomes. The diagnostic record uses a bounded request fingerprint, capability and terminal state.

Suspended films reuse the preview body and longitudinal film charts. The optional particle optics comparison preserves count and motion and changes only size and opacity in High WebGL.
