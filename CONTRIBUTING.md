# Contributing

Coordinate substantial changes with the maintainers and the active roadmap. The public release is v0.2.5. Check the [release checklist](docs/RELEASE_CHECKLIST.md) for source and asset provenance requirements before preparing a candidate.
Original Sam contributions are covered by the Apache-2.0 license in LICENSE.

Windows is the principal validated development/runtime path. Linux remains an
important target with hosted Python/frontend/package coverage; passing CI is not
desktop or physical-audio acceptance. Do not advertise a public signed/native
installer until the distribution gates are actually met.

Use Python 3.12+ and uv. Run `scripts/bootstrap.sh` (PowerShell:
`scripts/bootstrap.ps1`). For frontend work, install Node 22.12+ and the pnpm
version in `ui/package.json`, then run `pnpm install --frozen-lockfile` in `ui/`.
Native-shell development additionally needs Rust/Cargo and Tauri's platform
compiler prerequisites. Windows requires WebView2, MSVC C++ Build Tools, and a
Windows SDK; Visual Studio IDE is not required.

The optional offline AEC experiment uses `uv sync --locked --group aec-prototype`.
Run `uv run --locked --group aec-prototype python scripts/aec_prototype.py` for
the separation gate and its focused tests as documented in
[AEC probe evidence](docs/AEC_PROTOTYPE_2026-09-30.md). The probe currently exits
1 because separation fails; passing measurement tests do not authorize runtime
integration. Normal startup does not install or enable this experimental group.

Before submitting a change:

For current source changes, quality CI builds the frontend and runs
`scripts/check_frontend_assets.py` before Python owner-window tests. Local artifact
preflight can use `uv build --offline --out-dir .sam/dist` with cached build tools,
then `python scripts/check_release.py --dist --dist-dir .sam/dist`. This verifies
version and packaged static bytes without installing or launching Sam. Follow the
current machine-use authorization; do not download missing build tools implicitly.

For the isolated CONV-07 candidate, use the
focused fake-driven `test_incremental_speech.py` / `test_incremental_delivery.py`
checks and `scripts/conv07_acceptance.py` from a source checkout. The latter has
no live mode. The candidate is constructor-injected only and remains disabled in
ordinary startup; no frontend build or physical speech follows from these checks.
On an occupied PC use existing tools, one bounded low-priority process at a time,
workspace-local temporary files and only the specifically authorized adjacent tests.

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
# From ui/ when frontend code changes:
pnpm lint
pnpm typecheck
pnpm test
pnpm build
# Native-shell changes additionally:
pnpm exec tauri info
cargo fmt --manifest-path src-tauri/Cargo.toml -- --check
cargo check --manifest-path src-tauri/Cargo.toml
# From the repository root, with a unique empty path outside the checkout:
scripts/package_native.ps1 -BuildRoot PATH -AllowUnsignedDevelopmentBuild
# Before packaging or when changing version metadata:
uv run python scripts/check_release.py
```

Use small changes, typed boundaries, Ruff/Biome formatting, and focused tests
for behavioral or security changes. Tests normally use fakes and temporary
directories; live Ollama checks are opt-in via `SAM_RUN_LIVE_OLLAMA=1`.

Keep model policy separate from trusted runtime policy. Preserve cancellation,
privacy, bounded queues/output, and rollback. Do not commit credentials, runtime
databases, models, logs, or audio. Verify licenses before reuse; GPL/AGPL code
requires explicit owner approval. Update the changelog and relevant user docs,
and THIRD_PARTY.md for dependency/license changes. See AGENTS.md for project rules.
The Windows/Linux GitHub workflow runs the same deterministic checks and a
packaged-wheel smoke test; a separate GitHub-hosted Windows job builds and
executes the controlled companion lifecycle smoke, then assembles the unsigned
NSIS development package without publishing it. Local frozen-executable smoke is
paused on the Norton-protected development host. Native distribution requires
antivirus review and trusted Authenticode signing.
Changes to configuration keys must include validation
tests and update `config/sam.example.toml` plus the relevant setup/user docs.
CI validates releases but never publishes them.

Optional offline Windows acoustic experiments require **already installed** C++
Build Tools/Windows SDK and the existing NumPy fixture environment. The build
helper installs nothing and writes only ignored `.sam` artifacts. See the
[filter probe evidence](docs/AEC_WINDOWS_FILTER_PROBE_2026-10-01.md); its negative
gate must not be mistaken for a runtime feature or production acceptance.
Use the human-controlled [release checklist](docs/RELEASE_CHECKLIST.md) when
preparing an alpha; integrated feature source is not release or acceptance approval.

## Architecture diagrams and public documentation

The original SVG diagrams are generated by the dependency-free
[`scripts/generate_architecture_diagrams.py`](scripts/generate_architecture_diagrams.py).
Edit its labels/layout together, regenerate, and run `--check`; committed SVG text
also remains directly editable. See [diagram maintenance](docs/diagrams/README.md)
for the authority/data conventions, file-only checks and visual-review limit.
No browser, model or audio process is needed for these source checks:

```sh
python scripts/generate_architecture_diagrams.py --check
python -m pytest tests/unit/test_public_documentation.py
```

Keep released capabilities, unreleased implementation and future intent distinct.
A docs-only public update must include its linked assets and preserve release
setup instructions; it must not merge unrelated `dev` implementation. Proposed
About/topics and the controlled publication plan are in
[the V-B documentation report](docs/PUBLIC_DOCUMENTATION_VB.md). No remote settings
are changed by those proposals.
