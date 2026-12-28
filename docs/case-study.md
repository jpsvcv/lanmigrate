# Case study: a real two-workstation migration

> **Anonymization note.** All names, accounts, host names, IP addresses, directory paths, application project names, conversation titles, message contents and credentials from the original project have been removed. Only aggregate counts, technical observations and lessons are published. Tools and platforms named below (Windows, Python, Docker, 7-Zip, …) are public products used for identification only.

## Abstract

In 2026, a pair of Windows 11 workstations was migrated in one day: the old PC was inventoried and kept intact, the new PC received applications, configurations, development environments, container data, mail archives, documents, secrets and AI-assistant session state, and then passed a reboot-and-sample verification. **The migration was assisted end to end by AI agents running on both computers, which talked and interacted with each other through LanMigrate's request/reply channel and catalog**, while a human operator handled authorisations, logins, passphrases and approvals. The work combined curated file transfers over the LAN with hashing, a single AES-256 encrypted secrets bundle, a whole-disk container data restore, a database merge that preserved existing destination state, and an 11-checkpoint request/reply channel between the two agents. The migration was a success: most areas were restored in full, a handful of failures were documented rather than hidden, and a few application-bound profiles were classified as manual.

LanMigrate is the generalized, sanitized open-source extraction of the transfer and coordination layer used for that migration.

## 1. Context and constraints

- Two Windows 11 workstations on the same trusted LAN, with different hardware and fresh Windows installations on the destination.
- A **system drive with very little free space** on the source (under 1 GB at the end) — staging and archives had to live on another drive and be kept small.
- An **unstable removable drive** that intermittently disappeared — the catalog and transfer working files were kept on fixed disks so no step depended on it.
- **Large data**: a container platform data disk image of about 84 GiB, a mail archive of about 35.9 GB and a second of 27.6 MB.
- **Many package ecosystems**: Windows package manager, npm, Python, editor extensions, a local model runtime, plus portable tools.
- **Secrets** scattered across SSH keys, terminal-profile exports, editor/agent session data, environment API keys and browser-independent stores.
- **Existing user data on the destination** for a couple of synced folders and for the AI-assistant local database — replacement was not an option; merges had to preserve what was already there.
- **An official desktop AI assistant app** whose history lives in the cloud account, used to check continuity across devices alongside the web version.
- **Human-in-the-loop requirements**: the user alone would enter logins, 2FA codes and archive passphrases; nothing was to be deleted on the source; no internet ports were to be opened; no browser or Windows profile copies.

## 2. Scope and principles

In scope: applications and runtimes; configurations; environment and `hosts`; developer tooling; containers and their data; documents and downloaded files; mail archives; secrets inside an encrypted bundle; SSH configuration; editor/assistant session databases; and a post-migration continuity audit of the AI assistant.

Out of scope or explicitly manual: copying browser profiles, cookies or tokens; copying DPAPI-bound application state; silently overwriting destination data; cleaning up either machine without explicit approval; exposing services to the internet.

Guiding rules:

1. The source stays intact until acceptance and explicit cleanup approval.
2. Curate files into a hashed catalog; do not share whole disks.
3. Verify checksums; record evidence.
4. Secrets travel only inside an AES-256 7z archive; passphrases never enter the catalog, request messages or reports.
5. Automate the hand-offs (requests and status checkpoints), not the human decisions.
6. Report exceptions and residual gaps.

## 3. Timeline at a glance

| Phase | What happened | Outcome |
|---|---|---|
| 0. Prepare | Confirmed the machine pair, network reachability and constraints (disk space, removable drive) | Scope and working directories fixed |
| 1. Inventory | Collected apps, package manifests, extensions, configurations, environment, containers, data locations and manual items | Sanitized inventory and manifests |
| 2. Transfer layer | Built a LAN catalog server/client with token, hashing, resumable Range downloads, UDP discovery and a request queue; prepared an AES-256 secrets archive | Working catalog + encrypted bundle |
| 3. Main restore | Restored 19 config groups, package targets, tooling, runtimes, containers and data | Core system usable; exceptions logged |
| 4. Extras | Applied secrets, SSH, downloads, container data image, bind mounts, `hosts`, environment keys, mail archives | Destination feature-complete for the scope |
| 5. Session merge & audit | Merged an assistant session database without replacing the destination one; audited AI-assistant continuity across the app and web | Database integrity OK; 4 samples confirmed |
| 6. Reboot & verify | Rebooted, confirmed persistence, health checks, container recovery, app reopen and sample re-openings | Acceptance evidence collected |
| 7. Close | Final report and decisions log; cleanup deferred pending authorisation; source untouched | Source still intact at publication time |

## 4. Results

### 4.1 Migration results

| Area | Reference / target | Verified result | Notes |
|---|---|---|---|
| Configuration groups | 19 | **19 / 19** | Restored and verified |
| Windows package targets | 121 | **118 / 121** (97.5%) | 1 superseded by a newer runtime already installed; 1 package no longer available upstream; 1 vendor checksum mismatch |
| Python distributions | 206 | **206 / 206** | Plus 4 editable local checkouts reinstalled |
| Global npm packages | 2 | **2 / 2** | — |
| Editor extensions | 93 | **87 / 93** (93.5%) | Remaining failures accepted and listed |
| Local model runtime | 2 model tags | **2 / 2** | Validated after restore |
| Container platform data | Whole data disk image (~84 GiB) | Restored in one piece | 51 containers, 77 images, 43 volumes, 30 networks preserved; 12 containers running after boot; an application stack with database, API and web tiers healthy |
| Mail archives | 2 PST files | Validated | 35.9 GB and 27.6 MB; size and SHA-256 checked |
| Downloaded files | Bulk set | **737 files** | Transferred and counted |
| Long-path documents | Local Markdown archive | Residual gap | About 170 Markdown files required special handling because of the 260-character path limit |
| Secrets bundle | 1 archive | 74.9 MB 7z AES-256 with encrypted headers | SSH keys, terminal-profile export, editor/agent session data, API keys; applied after checksum verification |
| Environment keys | 2 API keys | Set as user environment variables | Values verified by presence/length only, never printed |
| Hosts file | Custom entries | Adapted for the new host and applied with elevation | Persisted after reboot; timestamped backup kept |
| Assistant session database | Source DB: 8 projects, 12 sessions, 2,529 messages, 5,295 parts | Merged into destination DB | Result: 11 projects, 14 sessions, 2,866 messages, 5,876 parts; `integrity_check` = ok |
| Container bind mounts / local paths | 4 local mappings | Applied (1 partial) | One archive path had long-path failures (~170 `.md`); others applied |
| Junction / compatibility path | 1 | Created and verified | Let legacy paths resolve to the new user profile |

### 4.2 AI-assistant continuity audit

A read-only audit compared a local archive snapshot with what the official desktop application and web version showed on the destination:

| Item | Value |
|---|---|
| Archive capture | 1,076 conversations, 45 projects (latest snapshot; previous snapshot: 972 conversations, 38 projects) |
| Archive scope split | 239 project conversations, 837 general (by tag); coverage partial: 2 conversations returned HTTP 404 in the archive |
| Destination app visible projects (accessibility snapshot) | 43 after expanding and scrolling the sidebar |
| Source app visible projects (accessibility snapshot) | 42 (sidebar virtualised; not exhaustive) |
| Projects in both destination and archive | 43 (29 also in the source accessibility list, 14 only seen on the destination) |
| Archive-only projects absent from the destination app | 2 — classified as historical/backup-only |
| Sample conversations confirmed by the user | 4 (2 in projects, 2 general; recent and old) |
| Archived conversations | Not applicable — the user confirmed none existed |
| Messages sent during validation | 0 |
| Credentials/AppData/cookies copied | 0 |

Method: the operator visually confirmed each sample in the app (title, project, ordering, last answer). One project and one old conversation were re-opened after closing and relaunching the app: 40 projects appeared immediately and 43 after scrolling; the workspace/project references were intact. The web version was logged in manually by the user; browser automation was unavailable on the destination, so the web check was recorded as a manual confirmation rather than an automated result. No conversation was deleted, archived, moved, shared or duplicated.

## 5. Deep dives

### 5.1 Catalog engineering

An early version of the catalog kept every resource — including the 84 GiB disk image and multi-GB mail archives — permanently listed with metadata refresh. Listing then rehashed or stalled on huge files, and some client timeouts followed. Three changes fixed it:

1. **Lazy hashing:** refresh hashes only when file size or nanosecond modification time changed.
2. **Remove finished large resources from the catalog:** after an image or archive is verified on the destination, remove its catalog entry (`server remove`). Large files are served directly by reference while needed (`server add` without `--copy`).
3. **Keep the active catalog small:** it stabilised at around 19 small resources for instructions and configuration bundles, with listings answering in about 0.1 s.

### 5.2 Secrets in a single encrypted archive

Secrets were collected into a staging folder on the source, archived with 7-Zip using AES-256 and encrypted headers (`-t7z -mhe=on`), and only the archive (74.9 MB) was published in the catalog. The passphrase was kept by the user and never placed in the catalog, messages or reports. On the destination the archive checksum was verified before extraction; afterwards keys were placed with restrictive permissions, API keys were set as user environment variables, and the temporary extraction folder was kept out of any repository. The plain staging folder on the source was handled separately under the cleanup approval rule.

### 5.3 Containers: one disk image instead of hundreds of exports

Per-container and per-volume export was evaluated and rejected: it is slow, loses some runtime metadata and requires a running daemon per object. Instead the platform's whole data disk image (~84 GiB) was transferred as a single file by direct reference, verified, and restored on the destination with the original image kept as a backup. Result: 51 containers, 77 images, 43 volumes and 30 networks preserved; the application stack restarted with healthy database, API and web tiers. An FTPS share restricted to the destination IP was prepared as a fallback for very large files, while the catalog served them by reference.

### 5.4 Merging assistant session state without replacing destination data

The destination already had a local session database for an open-source terminal AI coding assistant. Replacing it would have lost destination projects, so the merge used:

1. a timestamped backup of the destination database;
2. a Python script importing the source rows with `INSERT OR IGNORE` inside a transaction (projects, sessions, messages, parts);
3. `PRAGMA integrity_check` to confirm the result;
4. count comparison: source 8 projects / 12 sessions / 2,529 messages / 5,295 parts; destination after merge 11 projects / 14 sessions / 2,866 messages / 5,876 parts.

The destination kept its own projects (some already existed via cloud sync) and gained the source sessions. After an application restart the session counts grew slightly as the app wrote new activity; integrity remained OK.

### 5.5 AI-assistant continuity: samples, not assumptions

Cloud-synced applications usually restore history by signing in, not by copying local files. The validation therefore focused on whether the destination account actually showed the expected content:

- **No credentials copied.** The user signed in manually in the app and in the browser; workspace/app data folders were not copied.
- **Two views compared.** The accessibility snapshot of the desktop app (43 project names after scrolling) was compared against the archive (45) and the source list (42); differences were classified instead of treated as deletion.
- **Four representative samples** covered recent/old and inside/outside projects. The user confirmed each visually.
- **Persistence check:** closing and relaunching the app kept the projects and conversations; a project and an old conversation re-opened with expected content.
- **Limits stated:** sample-based validation does not prove the entire history; two archive-only projects are historical and not promised as restorable.
- **Automation limits recorded:** the browser automation channel was unavailable on the destination, so the web check is marked manual.

### 5.6 Agent hand-offs

The source and destination were worked by two AI agents — one on each computer, talking and interacting with each other through LanMigrate — coordinated through the request queue and a catalog of numbered instruction documents:

- 11 numbered status checkpoints (`STATE-1` … `STATE-11`) were exchanged; each had a fixed shape (app/version, account/workspace masked, projects verified, sample results, divergences, pending items, no secrets).
- Instructions lived as catalog documents (`instruction-01.md`, `instruction-02.md`, …) added by the source and fetched by the destination; short requests pointed to each new instruction.
- The destination side ran a watcher loop (`client watch`) that printed new pending requests once; the source replied with `server reply`.
- The source side also received long-running status by having the destination create a request with the checkpoint text; the source answered with the next step. No message ever contained tokens, passwords or personal content.
- Human decisions (login/2FA, passphrase entry, sample visual confirmations, cleanup) were requested explicitly and never simulated.

## 6. What did not work, and how it was handled

| Issue | Impact | Resolution / lesson |
|---|---|---|
| Terminal-app profile copy was bound to the old installation/user (DPAPI) and did not sync (no sync available) | Hosts could not be transferred; app opened with empty state | Classified as manual: import SSH config and recreate the host entries by hand |
| Classic mail client configuration could not be migrated automatically | Mail client setup manual | PST archives validated and left intact; account setup manual |
| Per-object container export was impractical | Hours of export, metadata risks | Switched to whole data disk image restore |
| Rehashing huge resources on every listing | Timeouts / slow API | Lazy refresh by size+mtime; remove finished large resources from the catalog |
| Long Windows paths (> 260 chars) in one archive | About 170 Markdown documents failed to extract | Closed in v1.1.0 by `lanmigrate recover` (see [recovery.md](recovery.md)): identifies missing files, uses extended-length paths, extracts only what is missing without overwriting and verifies SHA-256; see section 9 |
| Package churn: one target superseded, one removed upstream, one vendor hash changed | 3 of 121 targets not installed | Recorded as accepted exceptions with reasons; do not force unverified installers |
| Browser automation unavailable on the destination | Web sample check could not be automated | Recorded as a manual confirmation by the user; app samples confirmed visually |
| Accessibility snapshots of project sidebars are virtualised | Visible counts differ between runs (42 vs 43) | Treat UIA lists as partial snapshots; scroll/expand before counting and verify via search |
| Archive snapshot coverage was partial (2 conversations HTTP 404) | Two conversations not in the archive | Stated in the report; live account remained the authority for current content |
| Source system drive nearly full | Staging copies risked failing | Use another drive, reference large files in place, avoid `--copy` for large artifacts |

## 7. Lessons

1. **Separate curated transfer from whole-system restore.** Files that benefit from per-item tracking go in the catalog; container disks and huge archives are better moved as whole artefacts by reference.
2. **Hash once on add, refresh lazily, trim the catalog.** Integrity evidence is cheap when metadata is cached; rehashing 84 GiB for a listing is not.
3. **Treat secrets as a single encrypted artefact** and keep the passphrase out of every written channel. Refuse credential-like filenames by default.
4. **Merge, never blindly replace, pre-existing destination data.** Backup → `INSERT OR IGNORE` → `integrity_check` → count verification is a safe, auditable pattern for SQLite-backed app state.
5. **Manual is a valid migration strategy** for browser profiles and DPAPI-bound apps. Trying to copy them wastes time and creates security risk.
6. **Validate continuity with representative samples and a reopen test.** State clearly that samples are not the whole history, and classify "not visible", "not in account" and "backup-only".
7. **Automate hand-offs, not decisions.** Numbered checkpoints and a request queue kept two agents and a human aligned with no shared clipboard or cloud relay.
8. **Record exceptions as evidence.** Three package failures, DPAPI-bound profiles and long-path documents were reported, not hidden.
9. **Leave cleanup for a separate, explicit approval.** The old machine remained untouched after acceptance; deleting source data or backups is never part of the migration script.

## 8. Limitations and reproducibility

- These results come from **one migration** of two Windows 11 workstations; aggregate numbers illustrate what the approach achieved, not a benchmark or a guarantee.
- The production run used site-specific orchestration scripts (inventory collection, package installation, configuration restore, health checks). This repository publishes the generalized transfer and coordination layer, the playbook and the test suite; it does not include site-specific scripts or any user data.
- Names of specific commercial packages, workspaces, conversations and project folders are intentionally omitted; results are reproducible in structure, not in exact content.
- The original environment remains the operator's property; cleanup was pending explicit authorisation when this repository was published.

## 9. Follow-up: long-path recovery (v1.1.0)

The v1.0.0 write-up recorded one residual gap: about 170 Markdown documents failed to extract because of the 260-character Windows path limit. The 1.1.0 release closes that gap with a dedicated command, `lanmigrate recover`, documented in [recovery.md](recovery.md):

- **Identify** which expected files are verified, missing, conflicting, unrecoverable or unsafe (manifest of path, size and SHA-256; `--dry-run` for a plan that writes nothing).
- **Reach long paths** with the Windows extended-length prefix (`\\?\`, `\\?\UNC\` for network shares) on every filesystem call, without requiring the `LongPathsEnabled` policy.
- **Recover selectively** — only files missing from the destination are extracted, from the original ZIP archive or a plain source directory — and **never overwrite** existing files (existing different content is reported as a conflict).
- **Verify** each recovered file against the manifest (size and SHA-256) before and after it is promoted atomically into place, removing temporary or mismatched output.
- **Report** the outcome as JSON (`--report`, `--json`): summary counts plus one entry per expected file, with exit code `3` when residual issues remain.

**Validation and evidence.** The utility is validated by the automated tests in `tests/test_v110.py`, using fictional archives whose member paths exceed 260 characters, plus a synthetic long-path CLI smoke check performed during development. On a real archive and destination the workflow is: `--dry-run` first, to list exactly which files are missing versus verified without writing anything; then the real run, which recovers only the missing files; then the JSON report, which records `present_verified`, `missing_recovered`, conflicts and any residual issue as auditable evidence. Real migration data is not part of this repository and no site-specific paths or file contents are published. Earlier sections of this case study are left as originally recorded so the history stays accurate.
