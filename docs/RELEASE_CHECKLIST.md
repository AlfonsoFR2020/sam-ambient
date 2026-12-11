# Release checklist

Reconstruct the exact intended source from a verified public base and review all changed
files and their dependencies. Build the canonical frontend from that source. Verify packaged
assets, source provenance and version consistency with
[the frontend verifier](../scripts/check_frontend_assets.py) and
[the package verifier](../scripts/check_release.py). Verify native and owner-window
acceptance on the supported operating systems.

Before any publication, review all newly reachable commit and LFS objects, credentials,
license and redistribution obligations, and the final outbound artifacts. Release approval
requires an explicit owner decision. See the [acceptance backlog](BACKLOG.md#active-acceptance-queue).

## Experimental scope

Approved Windows-first source and Python distribution covers authenticated History and preferences, reviewed Memory and backup verification, bounded Console inspection, individually reviewed local recommendations and optional appearance experiments. Validate genuine local conversation and any advertised speech, embedding or recommendation quality separately from fixture results. Preserve a verified pre-upgrade Memory snapshot for schema-3 migrations. Complete the independent hosted, archive and disclosure gates.

## v0.3.0 approved artifact scope

Use plain package version 0.3.0 and GitHub prerelease v0.3.0 after final approval. The approved Windows-first artifacts are source, wheel, source distribution and checksums. Native installation is outside this scope. Before publication verify genuine local bilingual typed turns and exact restart history, Windows and Ubuntu Quality, dependent Package smoke, and all public content and rights gates. Native clipboard, public HTTPS browser, physical speech and genuine embeddings remain deferred.
