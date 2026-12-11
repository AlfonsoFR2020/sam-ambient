# Using Sam

Install and start the published v0.2.5 source alpha using the [Windows quick start](../README.md#try-the-published-alpha-on-windows). The private guide describes unreleased controls and the current build provenance. [Current status](STATE.md)

## Current private development guide

### v0.3.0 candidate use

Use a verified v0.3.0 frontend with v0.3.0 source or its verified wheel. An older
frontend can still be present during source-only preparation. Use a disposable
profile for acceptance and preserve a pre-upgrade snapshot before opening older
Memory in a schema-3 build. [Candidate setup](GETTING_STARTED.md#v030-source-candidate)

The **Living Surface preview** selector includes Ordinary Living Surface,
Thin membrane, Living atmosphere, Rooted films, Seamed films and Suspended films.
The experimental particle visibility control applies in High WebGL and resets
on reload. **Reduced motion → On** permits deliberate orb rotation.

For typed replies, activate a healthy exact local route and choose **Reply
language** in Conversation settings. Speech readiness is tracked separately.
Review Console suggestions before submitting individual steps. Saved History,
reviewed Memory and backups remain local plaintext.

In S32 source, **Connection profiles** can save a numeric loopback Ollama, LM Studio or OpenAI-compatible endpoint. Save is offline. Activate it explicitly to check its exact model. LM Studio exposes generation overrides for a confirmed loaded chat route. Generic compatible profiles inherit backend generation defaults. With workspace proposals enabled, review an observed search match directly, or select up to three completed reads for a comparison on the displayed local route. Multi-read sends include up to 320 characters per excerpt within one 4 KiB budget and use no tools or automatic History or Memory.

From current development source, whole drafts such as **Responde en castellano**, **Use a warmer tone** or **Da más detalles** offer a preference review. Load preferences to see the current effective value and its source. Prepare the change, then use **Save preferences** to apply it to future responses. Startup overrides are read-only here. The draft can still be sent as ordinary chat.

The private conversation panel also accepts an optional **Assistant conversational name** and **How Sam should address you**. Use **Load preferences**, edit the fields and choose **Save preferences**. Blank uses the default, and **Clear saved overrides** restores inherited settings. Both fields are local-model presentation guidance. The application remains Sam and its permissions stay independent. The trusted `[conversation]` TOML keys are `assistant_name` and `preferred_address`. Use a separate profile with older builds after saving the new settings.

**Personal instructions** uses the existing `persona` setting. Write up to 1,000 characters about your usual terminology, style or interests, then choose **Save preferences**. The next admitted turn can receive the instructions as quoted local guidance. It cannot change permissions, Memory settings or sharing boundaries. **Reset personal instructions only** clears that saved override while keeping other preferences. An instruction supplied at startup remains read-only in the app.

Under the private `--workspace-proposals` opt-in, open the Console after a completed model answer and choose **Review workspace proposal from Sam**. Each approved operation is submitted separately. For an eligible completed file read, **Select observed excerpt** prepares the excerpt for conversation or local inspection suggestions and identifies the local destination. A submitted excerpt is one-use, enables no tools for that request and retires on route or owner changes. The attached answer remains readable in History and is excluded from later automatic prompt history. These controls were exercised on the S46 private build with a disposable profile and fake inference. [Owner authority](OWNER_AUTHORITY.md)

| Goal | Controls and behavior |
| --- | --- |
| Talk by typing | Use **Text request** in the authenticated owner window. Check the local model state in **Controls → System**. **Quit Sam** or **Ctrl+Q** requests shutdown. After reconnect or a timeout, inspect committed History before manually repeating an uncertain request. |
| Follow a conversation | Use **History** and **Latest messages**. Inspect saved History read-only, or explicitly resume a retained session. Unsent drafts are outside durable history. Completed answers stay saved if speech stops. |
| Recover or change a local route | In **Controls → System → Connection profiles**, save a confirmed provider/model pair, rename or delete it, or choose **Activate profile**. Activation checks current local inventory. Select explicitly after restart. An unavailable profile cannot silently replace the current route, and an active turn prevents switching. [Local setup and recovery](TROUBLESHOOTING.md#private-candidate-recovery) |
| Choose language and voice | Set **Recognition language** separately from **Reply language** and **Preferred speech voice**. Recognition chooses automatic, English or Spanish decoding. Reply and voice preferences affect the next admitted turn. In S27 source, open **Reply language, speech voice and persona** and use **Refresh local voices** while idle. Failed refresh can leave a stale inventory. Settings precedence |
| Review Memory | Inspect proposals before approval. Use Saved records to review provenance and make revision-checked corrections or deletions. Future recall reflects edits or deletion. In S28 source, expand **Memory supplied to this response** in saved History to see the prompt inclusion count and surviving revision references. Match them in expanded Saved Memory details. These references reflect the last History refresh and expire at runtime shutdown. |
| Inspect a workspace | S27 source adds **Search workspace text**, **Inspect file or directory** and bounded line reads. In S28, choose **Review inspection plan** after a completed search. Submit or skip each step. A changed file stops the plan and requires a new search. Git status currently uses simulation on trusted opt-in routes. Ordinary tabs and plan text grant no authority. [Owner authority](OWNER_AUTHORITY.md) |
| Explore the Orb | **Controls → Appearance → Living Surface preview** offers **Living Surface**, **Thin membrane (evolving preview)**, **Living atmosphere (evolving preview)**, **Rooted films (experiment)** and **Seamed films (experiment)**. Preview settings are window-local. Atmosphere requires High quality. Use Reduced Motion and Audio Reactivity for separate motion and sound effects. Visual evidence and remaining gates |

## Earlier guides and checkpoint notes

Language, style and persona saves apply to subsequently admitted turns. The current turn keeps its captured settings. If speech input is unavailable, its readiness summary in Diagnostics can guide recovery while typed interaction remains usable. Conversation preferences explains the authenticated Controls panel, TOML precedence and private drafts. Long-reply speech explains segments, interruption and adapter-level status.

Conversation presentation documents optional owner TOML preferences for concise replies, language and persona. Saved replies preserve code, links and Markdown while speech uses a prepared copy.

A saved answer remains readable after speech stops or fails. On reconnect, wait for a fresh local session and inspect history before deliberately sending an uncertain draft again. Diagnostics shows live correlation without turning technical events into messages. See status and recovery.

In the S13 candidate, use the persistent Conversation actions strip for typed requests, microphone and Stop Speaking. Detailed audio settings stay in Controls. Disconnected command state is unavailable.

S12 beta guidance distinguishes offline Quit from closing the private owner window and explains typed-first launch and input modality.


The local S8 source/Python candidate is unreleased,
not protected dev/main despite its unchanged preflight version. Assistant history
must be recorded before completion is reported. If saving the assistant answer
fails after the request was committed, that request remains in saved history;
completion/speech do not falsely succeed, and typed recovery is
available. Inspect history/status before deciding to send again; nothing is resent
automatically. Successful text remains available if later speech delivery fails.
The durability guarantee applies when operational SQLite storage is available;
existing transient mode cannot promise restart recovery and disables retained-session
controls. The candidate does not silently create another store or overwrite a damaged one.
Historical false/noise/self-playback turns, accent accuracy and unexplained stalls
remain experimental limitations, not solved acoustic or model performance claims.


S7 saved-history access is integrated: select retained metadata and **Inspect** to
read committed pages without changing the active conversation, model or draft.
**Older/Newer/Latest** in the saved view fetch bounded pages through authenticated
private replies. Return closes inspection; **Resume** is a separate owner action.
Disconnected pages are last known; refresh deliberately after reconnection. The
latest restored 50 messages are a window, not the complete retained database;
default global retention remains 500 committed records. No search/export/deletion
or unsent-draft persistence is added. Use the disposable beta procedure
for future evaluation; ordinary --root alone does not isolate Memory/configuration.

The inherited R6 desktop work keeps
retained Controls unavailable after reconnect until a fresh core snapshot arrives.
Startup speech availability is explicitly last known while disconnected. No action
is replayed automatically; mounted drafts/history retain the R5 recovery rules.
Graphical/owner acceptance is still pending; no device or speech default changed.

The inherited R4 Controls work puts typed
requests and saved conversations first. **Model controls** opens the existing System
section without switching or unloading a route. **Listening** groups capture,
recognition and input gain; **Spoken replies** groups output, Stop and volume.
Unavailable gain/policy controls explain why. Rejected local gain/visual previews
return to confirmed settings. Device shows the requested quality and configured
starting budget; actual renderer quality is in Diagnostics. No default or permission
changes, private draft persistence or R4 graphical acceptance are implied.

The historical R3 Windows work keeps New/Resume usable
in text-only sessions when capture is unavailable, while preserving busy/capture
guards. Enter during composition leaves the draft unsubmitted; deliberately submit
after composition ends. Narrow Controls and disabled-action help remain accessible.
These are local unreleased changes, with no voice/Orb default or authority change.

The inherited R1 work consolidates existing
desktop behavior. Recovery no longer duplicates its global notice, ambiguous
control failures advise checking status before a deliberate repeat, and policy
controls wait for a fresh snapshot after reconnect. No setting, model permission,
voice/Orb default or published feature list changes. Graphical acceptance is open.

Integrated CONV-08 session policy: Controls → Conversation offers **Interruption during
responses (this Sam run)**. Mute input and finish response/model work before
choosing **Explicit controls only during responses**. This suspends response-time
recognition monitoring, not idle voice input or PTT. Typed requests, Stop and
Emergency Stop retain their existing authority. Stop requests do not establish
physical silence. Default behavior is unchanged; the choice resets on core restart,
not transport reconnect. No new acoustic sensitivity guarantee or always-listening
capture is added. Implementation and limits.

The isolated M1 candidate combines the experience and
cleanup candidates. Controls distinguishes model activity/failure from an ongoing
conversation; a rescan blocked by a response retains a still-confirmed route.
Escape used by IME composition or already handled by an editor leaves its panel
open. This is unreleased integration work, with graphical/native acceptance open.

V-G1 integration note: the isolated experience branch adds shared Console/Memory
buttons/panel headers, compact startup information and truthful model-loading
headings. Existing owner commands and Memory review semantics remain; these
changes are not yet merged into dev or released. See
integration evidence and limits.

This guide covers the published [v0.2.5 Python/source alpha](RELEASE_NOTES_0.2.5.md)
and explicitly labelled unreleased changes on `dev`. Start with typed interaction
on Windows, the principal validated runtime path. Hosted Linux checks do not
establish Linux desktop/physical voice acceptance. No public installer is available.

## Isolated P1 candidate: local model setup and recovery

In `feature/p1-local-model-onboarding`, open **Controls → Conversation** when a
local model is unavailable. Model setup remains here even after startup information
is dismissed. If no local service is detected, open your installed provider and
rescan. If its inventory is empty, install a conversational model through that
provider, then rescan. Sam adds no model download facility in this candidate.
Choose the exact provider/model and use **Load selected model**. These are the
existing owner commands and managed-service rules; selection acknowledgment is
not readiness. Wait for confirmed readiness before sending. Recovery may fail;
Console remains available for technical detail and Memory keeps its existing
review/consent boundaries.

The candidate retains a submitted draft until the core commits that user turn.
A rejection or connection loss leaves it available; recovery never automatically
resends it. New edits survive an older commitment. After an ambiguous disconnect,
inspect restored history before deliberately retrying, since restored entries may
lack the original command identity. Draft retention covers panel changes and
transport reconnect in the open UI, not browser reload or application restart.
This branch is unmerged and has not received graphical/owner acceptance.
Implementation and offline evidence.

## Unreleased integrated candidate: history and deliberate recovery

Controls → Conversation identifies the **Current conversation**, or labels it last
confirmed while disconnected. Expand **Conversation details** for the full immutable
ID. Retained options use numbered labels, saved-message counts and UTC activity;
numbers distinguish this list snapshot, not permanent titles. The selected full
ID is also available in details. No titles are inferred from private message text. Choosing an option only selects metadata; **Resume selected
conversation** deliberately activates it after the core confirms the change.
**Inspect current history** reveals the keyboard-scrollable history region.
Paging controls appear when useful. Empty history keeps its heading and truthful
waiting/empty/disconnected guidance. Earlier/Newer/Latest navigate received text; they do not retrieve
older text absent from the bounded restored snapshot. No saved turn is replayed.

Send or **Clear draft** before New/Resume. Clear removes composer text only; it
does not cancel a submitted request. If another event changes the conversation,
**Use draft in current conversation** explicitly reviews the mounted text for the
new session, without sending. Acknowledgment is not commitment. After ambiguous
delivery, inspect history and current status before deciding to send again; Sam
does not automatically retry. Unsubmitted text is not saved across reload/restart.
Generated-but-unsaved snapshot responses are explicitly labeled. S4 presentation changes are offline-tested; they still require a later Windows
visual check. S3 browser acceptance is historical, not a new S4 run. Limits and evidence.

## Unreleased development: conversation sessions

On `dev`, Controls → Conversation offers **New conversation**, **Resume selected
conversation** and **On a new Sam launch**. Resume is the default. New separates
model context while retaining prior saved text; Resume keeps the currently selected
model. UI reload/reconnect and core recovery reattach. Mute ordinary input and finish
or stop current work before switching; busy operations explain why they are blocked.
Saved text is restored without replaying inference or speech. The recent-session
window and existing storage retention are explicit. This is separate from reviewed
Memory below. [Session behavior and limits](CONVERSATION_SESSIONS.md).

## Isolated C-UX1 candidate: Console action results

In `feature/console-cux1-action-lifecycle`, Console distinguishes **Submitted**,
**Accepted — awaiting result**, **Running** (only when reported by the core),
and confirmed terminal outcomes. **Outcome not confirmed** after timeout or
connection loss is not proof of cancellation or failure. Inspect the effect before
deliberately repeating an action; Sam never retries automatically. A cancellation
button requests cancellation but cannot undo side effects or promise immediate
completion. Completed output is bounded, inert text. Rejections/failures use safe
messages rather than raw diagnostic payloads. This remains an unmerged candidate
without graphical acceptance. Contract/evidence.

In S44 source, open **Conversation readiness and context** in Console to view
the current model and response status and the character counts of the latest
initial request prepared for this conversation. The result lists counts for your
request, recent conversation, reviewed Memory and workspace observations. It
does not display their text. Counts describe what Sam prepared. The diagnostic distinguishes the current request
from the last completed, cancelled or failed response.

With workspace proposals enabled, select one to three current Console read excerpts
and choose **Request suggestions**. Add an investigation objective or use the current
plan's objective. Sam sends the excerpts once to the indicated local model. Review the
suggested workspace searches, metadata checks or bounded reads and submit each step
yourself. If an excerpt expired or changed, read it again before requesting suggestions.

## Personal memory

In the private build, **Create private Memory backup** is available when a trusted user or explicit
configuration sets `[memory] backup_directory` to an existing private local directory
outside the workspace. The action creates a plaintext snapshot of the Memory database,
including its personal and workspace records, proposals and archives. Keep the directory
private. Sam shows the generated filename and checksum. Conversation history and workspace
files are outside this export. These controls are in the verified S46 private build.

In current source, **Verify latest Memory backup** checks the latest known snapshot
against its saved receipt and inspects SQLite schema and integrity in read-only mode.
Verification works after restart with the same private runtime state, Memory owner,
configured destination and original backup file. In S44 source, expand **SHA-256 checksum** to copy
the digest explicitly. A disposable S44 recovery test reopened a verified
snapshot and checked revisions, supersession, proposals and recall. The app
currently offers backup creation and verification. Recovery still happens
outside the app.

S42 also supports opt-in `[memory.embedding]` configuration on a trusted numeric-loopback
Ollama route. Pin an exact local model alias, full digest and output dimensions. Use
**Refresh local semantic index** in Memory to start indexing. Keyword recall remains
available when the index is unbuilt or unavailable. See the [configuration example](../config/sam.example.toml).

Open **Memory** in Sam's authenticated owner window to deliberately store a fact,
preference or project context. Inspect its source/review state, correct it, approve
a proposed claim or permanently delete it. In current source, compare two saved
claims and choose **Mark comparison unresolved**. Both claims remain eligible for
recall, with an uncertainty label on any retrieved claim. Inspect either saved claim
to reopen a linked comparison or clear the mark. Correcting, deleting or superseding
either claim clears the relationship. Only confirming supersession archives a claim. Memory is separate from chat history.
Use Personal scope across workspaces, or This workspace for project context.
Stored credentials are prohibited. The plaintext local database is
`%LOCALAPPDATA%/Sam/memory.sqlite3` on Windows; back it up only according to your
privacy needs. Deletion removes live content, not external backups/provider copies.
Sam selectively recalls reviewed Personal/current-workspace entries for relevant
local questions; it does not dump every entry into each prompt. A model's proposal
first asks permission to hold an **unreviewed** candidate; use **Approve claim** or
correct it in Memory before recall may use it. Rejected/unreviewed claims do not
become personal facts. Question-level cloud opt-in does not export stored memory.
Memory uses lexical matching, so paraphrases may not find a relevant entry yet.
### Prepare for the Memory schema 3 upgrade

1. Quit Sam and confirm the old instance has stopped. Identify the exact Memory
   database used by that profile. A workspace change by itself does not isolate
   the profile.
2. Keep the older executable or checkout and a verified pre-upgrade SQLite
   snapshot in a private local folder outside the workspace. Use the existing
   Memory backup workflow if available, or have the maintainer use the offline
   Memory-scoped SQLite backup verifier. Keep the expected SHA-256 separately
   and check that the snapshot opens in the older release on a disposable copy.
3. Exercise the new build on a separate profile or a copy first. Check reviewed
   records, proposals, scope and supersession. The database is plaintext.
4. To roll back, quit the newer build and start the older build against a
   separate copy of the verified pre-upgrade snapshot. Preserve the migrated
   database for recovery. Changes after the snapshot remain in the migrated database.
   S41 rejects schema 3. Sam does not perform an automatic downgrade.

If storage fails, text remains usable. Repair/restore the database without deleting
it automatically, then **Search / refresh** retries opening it. `sam runtime
--no-memory` disables it for a standalone core session; `--memory-db PATH` supplies
an isolated development/test store. Use expected revisions/refresh after a conflict.
See [memory semantics and limits](MEMORY_FOUNDATION_I.md).

Start with [Getting started](GETTING_STARTED.md). On Windows, double-click
[`Start Sam.cmd`](../Start%20Sam.cmd) in a prepared checkout. For terminal/debug
use, run `uv run --no-sync sam-ambient`. The dedicated Sam window proves owner
authority through its private supervisor binding; an ordinary browser tab cannot
authenticate or read private core state.
The prepared source launcher uses the compiled frontend in this checkout. IV-D
integrates the connected skin, responsive presence and quieter controls there;
editing frontend source alone does not update it. Development build/provenance
instructions are in [the UI readme](../ui/README.md). Graphical and owner acceptance
of this experimental candidate remain open; no additional beta is requested.
The integrated, unreleased Tauri source provides an owned native window with the
same React UI and protocol. Closing that window invokes the same in-app Quit
confirmation; it does not bypass supervisor shutdown or capability revocation.
Future packaged Windows builds use the bundled Python companion boundary and will
not require user Python or a checkout. The development owner window uses installed
Edge/Chrome; ordinary browser mode is an unauthenticated debugging surface.
Provider/model and speech prerequisites remain external and are reported through
the existing readiness experience. Native
packaging, signing, security-software review, and combined human acceptance remain
release gates; do not bypass security alerts to run unsigned native artifacts.

## Owner Console and bounded page inspection

The S25 development source can enable **Simulate Git status** with the supervisor flag `--console-git-status-preview`. Open Console, choose the preview, review the displayed operation, workspace and arguments, then approve, reject or cancel it. The result uses sample data and identifies itself as a simulation. The default Console offers the existing bounded read-only actions.

In the S25 Memory workspace, use **Saved** to browse reviewed records and **Proposals** to inspect items awaiting your decision. Search by keyword and filter by scope. Open the full record before approving or correcting it. Save changes or confirm deletion, then use the visible result to confirm the operation.

Open **Console** in the authenticated Sam window. Choose directory listing,
bounded text-file reading or system information. Paths are relative to Sam's
configured workspace; absolute paths and escapes are rejected. This surface does
not run PowerShell, accept executable commands or write files. It displays action
identity, progress/terminal status, cancellation and independent scrolling output.
Completed output stays separate from conversation history. At most four actions
run concurrently; the last 64 entries remain visible without evicting active work.

**Open public HTTPS page** takes an exact public URL. It creates a separate,
temporary, scripts-disabled browser context: no personal cookies/profile, owner
binding, downloads, forms, uploads or arbitrary JavaScript. **Read current browser
page** returns bounded title/URL/text; **Close owned browser** releases its process.
Private/local addresses and cross-origin redirects are blocked. Script-heavy sites
may not work. This is page inspection, not a general autonomous browser agent.

Models can propose registered structured tools. Workspace reads use the existing
owner read policy; model-requested navigation requires exact owner approval. The
owner's manual navigation action supplies that approval itself. Model prose and
returned file/web content never grant permission or become executable commands.
Cancellation stops delivery of retired action results; tool failure does not block
a new typed conversation. See [capabilities](AGENCY_CAPABILITIES.md) and
[browser boundaries](OWNED_BROWSER.md) for policy, privacy and output limits.

## Five-minute Windows path

1. Install Python 3.12+, uv, and LM Studio. In LM Studio, download a conversational
   chat/instruct model that fits your machine; embedding models cannot answer. If it
   is not already ready, load it and start the localhost server from **Developer**, or
   follow the UI/CLI procedure in [Getting started](GETTING_STARTED.md).
2. Use a clean checkout pinned to `v0.2.5` for the published alpha; see the exact
   [setup commands](GETTING_STARTED.md#first-launch). Run `uv sync --locked` once,
   then `Start Sam.cmd --no-voice --no-tts` for a typed first session. The launcher
   does not install dependencies. A `dev` checkout serves unreleased code/assets.
3. Let Sam use a valid remembered model or the sole installed conversational model.
   If the startup picker appears, choose a model. Use **Rescan** after changing LM
   Studio. Sam may load an existing model but never downloads one.
4. Open **Controls → Conversation**. Type in **Text request** and press **Send**.
   After separate speech setup, restart without `--no-voice --no-tts`, then enable
   **Microphone** and **Voice** (development: **Spoken replies**) independently.
   Wait for the model to finish loading: a requested/pending model is not an
   available inference route. Missing speech leaves typed conversation available.
5. Adjust Sam input/output gain and basic visual/profile settings in Controls.
   Use **Reload interface** for the UI only, **Restart Sam** for managed components,
   and **Quit Sam → Confirm quit** to stop. The safe exit defaults keep local models
   and services available.

Rust, Cargo, Tauri, Node, MSVC Build Tools, and the Windows SDK are development/build
requirements only. End users will not need them merely to run a packaged Sam build.

## Conversation and status

Current development shows provider/model preparation below the Sam status header,
even after startup information is dismissed. Loading names the requested model
and can take a minute or more. **Waiting** is elapsed time observed by this window,
not a countdown or completion estimate; **Model ready** requires core confirmation.
During unload/replacement, Controls and Quit remain accessible. Rescan explains
when another operation must finish first. On reconnect, old model details remain
last-known until a fresh snapshot. The Orb has restrained preparation/settling
lighting separate from response generation and speech; Reduced Motion is respected.

Open **Controls** for text input and settings. Type into **Text request** and
press Send once the local service reports an active conversational model. Send
stays unavailable while the service/model is unavailable; a current response
is not silently redirected to a different model during Rescan. Recent committed
turns survive reconnects/restarts. Transcript is
optional; final speech recognition remains provisional until Sam commits the
user turn. Interrupted assistant
content is marked rather than pretending all generated text was heard.

The discreet state label distinguishes Listening, Transcribing, Thinking and
Speaking. **Microphone** controls recognition input; **Voice** (development:
**Spoken replies**) controls speech output while keeping text answers. System-default devices
are used; voice requires the external speech dependencies described in Getting
started. Cancelling capture returns the listening state to idle; a speech-input
failure can be retried from **Conversation → Retry speech input** while an
already-running text response remains available. Real speaker-mode recognition and interruption reliability remain under
validation. Text mode remains useful when voice is unavailable.

Speech follows the assistant response language where there is enough text to
identify it; short ambiguous replies retain recent language context. Windows uses
installed voices only. The automatic persona prefers the installed gender with
the widest language coverage, then a matching locale/region. Explicit `tts_voice`
preferences are honored in their supported language and guide persona elsewhere;
missing persona/language fallbacks are reported. Missing language voices may use a different
language voice; nothing is installed automatically. INFO logs report the requested
language, selected voice/locale and fallback reason. eSpeak receives the requested
language; no cloud TTS service is connected.

Unreleased CONV-07 source experiment can synthesize
an already committed answer in bounded chunks. It is disabled by default and has
no Controls toggle or saved setting. Normal source launches keep whole-answer
delivery. Synthetic timing does not establish real audible latency or prosody;
completed text remains available if experimental speech is interrupted or fails.

**Conversation → Recognition language** saves Automatic / English / Spanish
locally. Change it while idle; an utterance or response in progress blocks changes.
The saved owner choice takes precedence over the launch default on later sessions.
Other language codes remain available through source configuration.
Recognition is independently configured: `[voice] stt_language = "es"` or `"en"`
forces that language through supervisor, capture/STT context and whisper.cpp.
The equivalent source-launch option is `--stt-language es`; `SAM_STT_LANGUAGE`
is available for session configuration. Default `"auto"` detects language;
`preferred_languages` only guides uncertain automatic decoding and is **not**
a hard language selection. This does not improve the capacity of the installed
base Whisper model or establish real Spanish transcription quality.

**Unreleased V-B recognition increment:** configuration and stream contexts also
accept common locale selectors (`en-GB`, `es-ES`, `es_ES`) and normalize them to
`en` / `es`. This preserves deliberate language selection; it does not infer a
change of language mid-utterance, promise Castilian acoustic specialization or
replace the installed recognizer. Cancelled/retired recognition cannot commit a
new turn; one sealed utterance cannot be finalized twice concurrently. A failure
leaves typed requests available. See [recognition evidence](SPEECH_RECOGNITION_VB.md).

Open **Controls → System** for provider/model and STT/TTS status.
Speech health, recognition mode and the actual most recent voice are also shown
in **Conversation**. Enabled microphone/voice preferences do not prove that a
device/backend is working; degraded health is reported separately. Disconnected
status is explicitly last known.

Successful local
responses remember the provider/model in
`<root>/.sam/state.db`. Explicit CLI options override this preference; stale
preferences fall back deterministically. There is no model download or automatic
cloud switch. **Rescan providers/models** refreshes installed and loaded inventory
and can adopt a newly available configured/remembered model without restarting.
If several models are viable, the startup card asks for a provider/model choice
and can remember it after successful local use.
During Rescan, Sam shows that it is checking and temporarily disables another
Rescan. An empty or failed scan leaves the interface usable and offers a retry;
it does not silently keep a disappeared model selected. After disconnect, any
previously shown provider or model is labeled last known until the local service
reports fresh status.
Before core readiness, the main view says **Starting Sam**; after a core restart it
says **Reconnecting**. In the IV-C/IV-D development frontend, startup is a compact summary;
**Details and model controls** reveals service, provider, model and speech facts.
Required model choices and recovery remain available. The main view presents one
plain-language explanation; raw connection and setup errors are under **Technical
details** or **Diagnostics**. A render failure leaves a visible **Reload interface**
button. **System** keeps provider/model, speech, selected voice and privacy details.

## Configuration and readiness

The supported TOML locations and precedence are documented in
[Getting started](GETTING_STARTED.md); CLI options win over environment,
workspace, user, and built-in values. Keep secrets out of TOML. Configuration is
user intent, while `.sam/state.db` contains learned last-good selection and
operational state. Run `sam doctor --root .` first when setup changes. READY means
usable now, AVAILABLE means Sam can use or start an existing local component,
and ACTION NEEDED identifies a concrete prerequisite. Voice failures may leave
text conversation usable, which doctor reports as degraded rather than fatal.

## Controls and safety

This section describes the verified private S46 build. Named earlier candidates elsewhere in this guide are historical; see S46 runtime evidence for what was exercised.

The warm light field is the main view. Listening opens its shape; transcription
gathers it; thinking uses folded motion; speaking responds to output amplitude.
The discreet text label remains the authoritative accessible state indication.
Controls recede at the lower edge but remain visible and focusable; Escape closes
the panel and returns focus. The three principal groups are **Conversation**, **Appearance** and **System**. System also provides operational status and diagnostics. Transcript content scrolls within a bounded readable
region rather than covering the whole view. Expand provider details in **System**
for readiness and the last reported speech voice/locale, when core supplies it.
Reduced motion respects the OS preference (including changes while running) or the
local control. It freezes continuous geometry motion, retaining state/light feedback.

On narrow windows, opening Controls bounds it below the separately scrolling
conversation history. Closing Controls restores the ordinary composition and
reading position. Wide diagnostics/history retain separate regions.
Development builds prefer a dedicated app window, separate from normal browsing.
Quit Sam or closing that dedicated window stops the application gracefully. On
other platforms or browser refusal, close the stopped page yourself. Closing a
normal `--ui-mode browser` tab does not stop Sam.

- **Microphone** controls listening; text input remains available while muted.
- **Spoken replies** controls current/future speech output; text responses remain
  visible. The microphone and recognition are controlled separately. Released
  v0.2.5 assets label this output control **Voice**.
- **Stop speaking** is available during current speech and cancels only
  queued/current speech and playback.
- **Emergency stop** cancels current model, tools, queued speech and playback.
- **Disable all capabilities** revokes computer-action authority and pending
  approvals, preventing new tool execution. The model cannot restore authority.
- **Rescan providers/models** reruns bounded local discovery and model readiness.
  If LM Studio is running but its inventory temporarily fails, Sam makes at most
  four attempts with short backoff. Controls says it is waiting, rather than claiming
  no model is installed. Rescan can replace that recovery; Quit is always available.
  A successfully empty inventory is not retried automatically. A requested model
  becomes active only after the serving endpoint confirms it is loaded.
- **Restart Sam** asks for confirmation, revokes/cancels active work, and restarts
  managed Sam components without stopping externally owned model services.
- **Quit** in the development footer, **Quit Sam** in Controls, or Ctrl+Q asks for confirmation, then shuts down
  the application. Cancel/Escape backs out; keyboard focus starts on Cancel.
  After acknowledgement development source says **Shutdown requested** and does
  not reconnect; owned-resource cleanup may still be finishing. Presentation does
  not delay shutdown. The persistent Memory/Console buttons open functional,
  mutually exclusive panels; Escape closes a panel and returns keyboard focus.
  Closing a fallback browser tab alone leaves Sam running; Ctrl+C stops it.
- **Transcript**, **Reduced motion**, **Intensity**, and fullscreen are local
  presentation preferences, not permissions for the model.

**Appearance** provides motion, Surface Flow, visual intensity, audio reactivity, particle amount,
reduced motion, quality and fullscreen. The current WebGL particle populations are capped at **12 Low**, **24 Medium** and **88 High**. The particle control changes the visible share within the resolved tier. The Canvas fallback has no particles. The balanced-density comparison uses those same caps and remains fixture-only.
The Motion speed upper range is faster while its default is unchanged. It scales
several autonomous motions; Sam internally slows surface circulation while you
drag the Orb and eases it back afterward. **Surface Flow** separately moves and
deforms pigment territories; zero pauses transport while breathing, lights and
rotation continue. Default 60 retains the previous default circulation. Old saved
settings inherit their prior Motion speed once; reduced motion freezes both.
**2020 smartphone** deliberately
uses Sam's low-power mobile budget even on a desktop; **Auto** starts conservatively
and adapts only from measured render cost. These owner preferences survive interface
reload and Sam restart, while automatic quality decisions do not. Drag the orb with
a mouse or one finger to reorient it; reduced motion keeps direct reorientation but
suppresses inertial and autonomous movement.

In current development source, manage LM Studio model unload and server stop in
LM Studio. Sam cannot verify an exact load or serving process from a model alias
or port alone, so it leaves the model, server and desktop application running.
Quit can still request retirement of an Ollama process whose handle Sam owns.
**Rescan** retains normal bootstrap behavior and may reload the desired installed
model. Verify readiness before sending a request.

The **Conversation** controls include **Microphone gain** and
**Output volume**, each from 0-200% with 100% as the default. They adjust Sam's
application PCM signal, not the operating-system microphone or master-volume mixer.
Changes are committed when a pointer drag or keyboard adjustment finishes and persist
across interface reload and Sam restart.

In the isolated R2 development candidate, **System → Choose model** reopens the
existing exact-model picker even when a model is already ready. This does not load
anything until you deliberately use **Load selected model**. During a response,
loading, discovery or a lost connection the action explains its unavailable state.
The interruption-policy section offers **Mute input to change policy** when input
must first be muted; muting does not select a policy or automatically unmute later.
Neither change alters the published v0.2.5 feature set.

Memory distinguishes waiting for its first read from a confirmed empty page. A
timed-out action may already have taken effect: refresh before deliberately repeating
a mutation. Losing owner authority clears cached Memory results; closing Memory or
disconnecting retains its existing view/editor redaction. Unsent conversation drafts
remain in the mounted interface across navigation and reconnect, but are not silently
saved to disk or restored after an application/UI restart.

Graceful Quit defaults to **Keep** for model and provider resources. Sam leaves
LM Studio's model, endpoint and desktop application running even when a conditional
cleanup setting is selected. Manage those resources directly in LM Studio. The stop
option can request retirement of an Ollama process whose handle Sam owns. Restart and
Emergency Stop keep provider resources. Historical development recipes that mention
conditional LM Studio unload or stop describe an earlier policy.

Recognition language has a full-width keyboard-accessible selector. Controls tabs
remain at the top while scrolling. In the source owner app, Appearance fullscreen
uses the browser fullscreen API and the scene follows actual window resizing.

**Unreleased development: keyboard push-to-talk.** In **Controls → Conversation →
Voice input method**, select **Keyboard push-to-talk** deliberately. The microphone
must also be enabled. Focus the PTT keyboard area or a non-editable part of Sam,
hold **F8** and release it to finish. Arming does not open the capture device;
the status distinguishes starting, confirmed capturing and final recognition.
Release before capture confirmation cancels. Escape, focus/visibility loss, mode
changes, mute and Emergency Stop discard unfinished input. PTT is blocked during
generation/playback; text remains available. There is no global hotkey or AEC
guarantee. Input gain changes amplitude, not interruption policy. The mode is saved
by the core; a reconnect never resumes a held key. See [PTT details](KEYBOARD_PTT.md).

Keyboard: **Ctrl+M** toggles the microphone outside text fields;
**Ctrl+Shift+X** performs Emergency stop even while a text field is focused;
**Ctrl+Q** opens quit confirmation even while a text field is focused; **Ctrl+R**
reloads only the interface and reconnects to the running core; **Escape** closes
the current Controls/dialog surface or exits fullscreen, never Sam. Reload does
not restart Sam or its model provider.

**Controls → Diagnostics** opens a scrollable status panel with the current core
connection, reported provider/model/STT/TTS/microphone state, speech-input health,
active turn/generation identity, renderer, quality,
frame estimate, visual phases, audio envelopes and recent events. Current health
and errors appear first; conversation and voice details follow, with renderer
details and the bounded event history available in disclosure sections. On wide
windows the history and diagnostics use separate independently scrolling regions;
on narrow windows diagnostics remains an overlay. It has a Close button and
closes when Controls opens. Ctrl+Alt+V is an
optional desktop shortcut. Missing readings are shown as unreported; this panel
does not measure server health, model memory or detailed audio spectra. When open,
meaningful events also appear in the browser/shell console without per-frame logs.

File access is constrained to authorized roots (`--root` selects the workspace).
Writes additionally need `--allow-workspace-write` and approval. Process requests
require approval and are **not an OS sandbox**. Review the tool, target/command,
working directory and risk before Allow; Deny/no response never authorizes it.
Configured local MCP tools follow the same rule: their server is an executor,
not an authority, and returned content is untrusted data. Emergency Stop and
capability revocation cancel or block external calls just like native tools.
See [Security](../SECURITY.md). Capabilities remain revoked after crash recovery
or safe mode; model text cannot override this.

## When something fails

Read the startup console or run `uv run sam doctor --root .`. For more detail,
launch with `--verbose`. Missing voice dependencies leave text input/output;
missing a usable model prevents answers but not the UI and diagnostics.
See [Troubleshooting](TROUBLESHOOTING.md). Do not post sensitive conversation,
configuration or runtime database contents in public bug reports.

## Unified normal and diagnostic launch

Double-click **Start Sam.cmd** for the established normal experience. Successful
exit closes the launch console; saved settings and ownership rules are unchanged.
**Diagnose Sam.cmd** is the same launch path with the `--diagnostic` preset: default
rotating JSONL plus an interactive console hold. It is not another application.

From PowerShell, compose options in any order:

```powershell
& ".\Start Sam.cmd" --verbose --keep-console
& ".\Start Sam.cmd" --keep-model --verbose --log-file ".sam\diagnostics\session.jsonl"
& ".\Start Sam.cmd" --keep-provider --keep-console
& ".\Start Sam.cmd" --log-file "logs with spaces\my session.jsonl"
& ".\Diagnose Sam.cmd" --verbose --keep-provider
& ".\Start Sam.cmd" --diagnostic --no-keep-console
& ".\Start Sam.cmd" --help
```

- **Verbose** adds operational metadata without raw private message dumps or a file.
- **Keep console** is independent of verbosity/logging; noninteractive input never hangs.
- **Log file** enables bounded JSONL at the specified file; relative paths use the
  effective Sam root. The exact path is printed at startup/completion. Without it,
  diagnostic mode uses `<root>/.sam/diagnostics/session.jsonl`; normal/verbose-only
  modes do not create a persistent diagnostic log. Logs rotate at 1 MiB with three
  backups. A second writer to the same path is rejected.
- **Keep model** skips final Sam-owned model cleanup and retains its endpoint.
  **Keep provider** alone retains serving but leaves model cleanup to current
  preferences. Neither controls the LM Studio desktop app or changes external ownership.
- All retention flags are **session-only**, applied after current saved/live cleanup
  preferences; files are not rewritten. They do not prevent an explicit model unload
  during the session. No flag downloads models or installs dependencies.

Explicit console/path choices override the diagnostic preset. Existing settings
precedence remains CLI > environment > explicit TOML > project TOML > user TOML >
defaults; the new launcher switches have no saved/environment counterparts. Windows
launch failures always remain open for inspection, even with `--no-keep-console`.
See [full semantics, privacy, precedence and validation](DIAGNOSTIC_LAUNCH.md).


## Unreleased S7 candidate: inspect saved conversations without resuming

On an S7-capable core, **Inspect saved history beyond this window** opens a
read-only view of retained committed records. Choose a retained conversation in
Controls, then **Inspect selected saved conversation** to read it without changing
the active conversation, model or mounted draft. This is separate from **Resume**.
The inspected exact ID remains available in details. New/Resume still require the
existing explicit review and confirmation; inspection never sends a message.

Older/Newer saved navigation reads bounded pages from local SQLite. Latest/Refresh
starts a fresh read; Return to live conversation returns to the active transcript.
Pages do not automatically merge new live messages. Disconnected pages are last
received data; reconnect and refresh deliberately. A failed read does not imply a
missing conversation or cancel server work, and no request is automatically replayed.

This reads existing retention (normally500 saved messages across conversations),
not deleted text. Original write-time stored excerpts remain labeled. Unsent drafts
remain mounted-only; no draft recovery store, export, search or Memory action is
introduced. These source/component checks are not new Windows graphical acceptance.


### Controls and Living Surface previews

Controls groups Conversation and voice, Appearance and performance, and System.
Open status and diagnostics from System. The Appearance preview selector applies
to this window and survives reload. Choose **Living Surface** to return to the default. The other four options require WebGL2. Living atmosphere, Rooted films and Seamed films need High quality for mist. Preview tuning resets on reload, while this window retains its selected preview.
Diagnostics shows the renderer reported by the browser when available and labels
browser processor availability separately from graphics quality.

Historically, S24B Thin membrane and Living atmosphere introduced rooted films
and travelling body relief. With High WebGL active, **Atmosphere density** adjusts
mist opacity and **Atmosphere diffusion** changes how far the mist spreads between
and around the films. Density at 0% hides the mist. Matched S46 visual results and the remaining artistic questions are in the visual acceptance record.

### Recent interface and appearance changes

History can be closed from its panel. A close returns keyboard focus to the History button. In Reduced Motion the orb can still be turned by dragging; it stays still on release. Performance profile caps the effective tier. Diagnostics shows the active renderer and detail.

**Suspended films (experiment)** lifts both flanks from a short attachment. **More visible particles (experiment)** increases visible point size and opacity in High WebGL. The particle experiment resets on reload. Living Surface remains the default.

Console keeps selected observations accessible while newer results arrive. The core confirms consumption of one-use observations for recommendations. If status copy is unavailable, expand **View status text for manual copy**.
