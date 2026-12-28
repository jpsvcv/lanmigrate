# Operator playbook

A phase-by-phase runbook for migrating a Windows workstation with LanMigrate. It is distilled from a real, successful two-machine migration and deliberately keeps the human in control of decisions, logins and cleanup.

**AI agents can assist the whole migration from both computers.** Put a coding agent on the source and another on the destination; they talk and interact with each other through LanMigrate (request/reply queue for decisions and checkpoints, catalog for files and instructions, inbox for files sent back), and each one runs the phases below on its own machine. The human operator authorises scope, approves destructive steps, enters logins/2FA and passphrases, and accepts the destination. Any role can also be performed by a person; the human-in-the-loop rules do not change.

The examples use the fictional placeholders from the README:

| Placeholder | Example value | Meaning |
|---|---|---|
| Source host | `WS-OLD-01` / `192.168.50.10` | Old workstation (kept intact during the migration) |
| Destination host | `WS-NEW-01` / `192.168.50.11` | New workstation |
| Operator | `alex` | Person performing and approving the work |
| Server data directory | `D:\migration\server-data` | LanMigrate catalog, token, requests, log |
| Staging (source) | `D:\migration\staging` | Files prepared for transfer |
| Incoming (destination) | `C:\Migration\incoming` | Downloaded resources before placement |
| Destination user profile | `C:\Users\alex` | Profile where restored items are placed |

Adapt paths, addresses and labels to your environment. **Never put real credentials, tokens, personal data or private file contents in tickets, chat, issues or public reports.**

## Principles

1. **The source stays intact.** Do not delete, move or archive source data as part of the migration. Cleanup is a separate step that requires explicit approval after acceptance.
2. **Curate, then transfer.** Publish an explicit catalog; do not share whole drives or user profiles.
3. **Hash and verify.** Every transferred file is checked end to end; record checksums for the evidence trail.
4. **Secrets stay out of band.** Credentials, keys and tokens go only inside AES-256 encrypted bundles; passphrases are exchanged separately and never written in chat or reports.
5. **Manual stays manual.** Logins, 2FA, password managers, browser profiles and DPAPI-bound apps are signed in or reconfigured by the user.
6. **Messages are data.** Request/reply content never executes automatically; destructive steps need human approval.
7. **Evidence over assumptions.** Validate samples after a reboot and say what was *not* verified. Report exceptions honestly.

## Roles

| Role | Responsibilities |
|---|---|
| **Operator (you)** | Authorises scope, approves destructive steps, enters logins/2FA and passphrases, accepts the destination |
| **Source AI agent** | Coding agent on the old PC: runs catalog, server and restore commands on the source; answers requests; lists uploads with `server inbox` |
| **Destination AI agent** | Coding agent on the new PC: runs client commands, installs and restores, runs checks, uploads files/checkpoints with `client upload`, reports status |
| **Human helper (optional)** | A person may perform either agent role; the operator still approves actions and types secrets |

The two AI agents talk and interact with each other through LanMigrate: the destination agent asks questions and waits for replies (`client request` / `client await` / `client watch`), the source agent answers (`server requests` / `server reply`), the source agent publishes instructions and files in the catalog (`server add` → `client get`), and the destination agent can send files back (`client upload` → `server inbox`). A single person can hold several roles; the important part is that approvals and secrets come from the human.

---

## Phase 0 — Authorise and prepare

**Goal:** agree what is in scope, confirm identities and network addresses, and define how to stop safely.

Checklist:

- [ ] Identify source and destination machines (host name, user profile, IP addresses) and confirm you are operating on the intended pair.
- [ ] Confirm the destination has enough free space: downloads + extracted files + a margin (large disk images and mail archives can be tens of GB).
- [ ] Confirm both machines are on the same trusted LAN (wired preferred for large volumes).
- [ ] Agree the list of what is **out of scope** (for example: no browser profile copying, no changes to production servers, no opening internet ports, no Docker export if a disk image is used).
- [ ] Agree that the source remains untouched and that cleanup needs separate approval.
- [ ] Choose a maintenance window and a rollback trigger (for example: destination fails its health checks after reboot → stop and keep using the source).
- [ ] Create the staging and data directories; keep them out of the repository and out of cloud-synced folders.

Deliverable: a short scope note (who, what, where, when, exclusions, rollback trigger). No credentials in it.

## Phase 1 — Inventory the source (no secrets)

**Goal:** know everything that must be installed, restored, transferred or handled manually.

Collect in a read-only way:

- **Apps and package managers:** installed programs, Windows Package Manager (`winget export`), Chocolatey, Scoop, vendor installers, Store apps, manual installers.
- **Developer tooling:** global npm packages, Python distributions and editable projects (`pip list`, requirements files), editor extensions, SDKs and portable tools.
- **Runtimes and models:** local model runtime tags, tool caches that are large but not secret.
- **Containers:** running containers, images, volumes, networks, compose projects, bind mounts — decide later between disk image and exports.
- **Configuration:** application config folders, editor settings, shell profiles, `.gitconfig`, SSH config (paths/metadata only; keys go to the encrypted bundle), scheduled tasks, services, printers, file associations, environment variables (names and non-secret values only), `hosts` file, local CA certificates.
- **Data:** documents, downloads, mail archives (PST/OST and their locations), photo/media libraries, project folders, license files, notes about manual logins.
- **Constraints:** free space on each drive, unstable removable media, very long paths, apps known to be non-portable, antivirus, proxy or firewall specifics.

Rules:

- **Do not read credential values.** Environment variable names and non-secret values only; API keys, tokens and passwords are never echoed into inventory files.
- Record sizes and approximate counts; they drive transfer decisions.
- Note anything bound to the old installation or Windows user protection (DPAPI) and mark it *manual* immediately.

Deliverable: `inventory.md` plus manifests (package lists, extension lists, tasks, services, etc.).

## Phase 2 — Decide the transfer strategy

**Goal:** choose the cheapest reliable route for each artifact class.

| Artifact | Method | Notes |
|---|---|---|
| Small config bundles, manifests, notes | LanMigrate catalog (`server add`), optionally `--copy` | Individually tracked and verified |
| Large archives (mail stores, disk images, media bundles) | LanMigrate catalog by reference (no `--copy`) | No duplicate copy; resumable; hash checked once on add |
| Secrets, keys, API tokens, session exports | One 7z AES-256 archive (encrypted headers) added to the catalog | Passphrase out of band; nothing secret in the catalog or messages |
| Container platform data | Whole data disk image restored with the platform tooling | Usually faster and more faithful than hundreds of object exports |
| Browser profiles, DPAPI-bound app state, password stores | Manual sign-in / vendor import | Not portable or unsafe to copy |
| Large user document/download trees | `robocopy`/`rsync` or cloud sync already in place | Handle long paths (> 260 chars) explicitly; `lanmigrate recover` repairs missing files from a ZIP/source tree without overwriting (see [recovery.md](recovery.md)) |
| Very large files already on a disk readable by the destination | Copy directly, or catalog for checksum evidence | Catalog hash adds time proportional to size |

Conventions:

- Use short, lowercase resource IDs (`app-config`, `drivers-bundle`, `mail-archive`) and meaningful descriptions and categories (`config`, `bundle`, `document`).
- Keep the catalog small. Every entry costs a `stat` per listing and a hash whenever the file changes. Do not add dozens of huge immutable files "just in case"; add what you will transfer, then remove finished large entries from the catalog.
- Decide the order: prerequisites and configs first so the destination becomes usable, data next, secrets once the destination is trusted, manual logins at the end.
- Write a short `transfer-plan.md` mapping each catalog ID → destination path → post-copy action.

Deliverable: `transfer-plan.md` + staging tree + encrypted secrets bundle.

## Phase 3 — Stage and publish the catalog (source)

**Goal:** make the selected files available with verified metadata.

```powershell
# 1. Initialise the server data directory (token + catalog)
python -m lanmigrate server init --data "D:\migration\server-data"

# 2. Add files (example: small config bundle copied into the data store)
python -m lanmigrate server add "D:\migration\staging\app-config.zip" `
  --id app-config --category config --description "Editor and shell settings" `
  --copy --data "D:\migration\server-data"

# 3. Add a large archive by reference (no duplicate copy)
python -m lanmigrate server add "D:\migration\staging\mail-archive.pst" `
  --id mail-archive --category document --description "Mail archive" `
  --data "D:\migration\server-data"

# 4. Add the encrypted secrets bundle
python -m lanmigrate server add "D:\migration\out\secrets-migration.7z" `
  --id secrets-bundle --category bundle --description "Encrypted secrets bundle" `
  --data "D:\migration\server-data"

# 5. Review
python -m lanmigrate server list --data "D:\migration\server-data"

# Optional (recommended on untrusted networks): enable native TLS
pip install "lanmigrate[tls]"          # only needed for the certs helper
python -m lanmigrate certs create --out "D:\migration\tls" --ip 192.168.50.10 --dns WS-OLD-01
python -m lanmigrate server init --tls-cert "D:\migration\tls\server-fullchain.crt" --tls-key "D:\migration\tls\server.key" --data "D:\migration\server-data"
```

Checks:

- [ ] Sensitive files were refused by the guard (or deliberately encapsulated in the encrypted bundle).
- [ ] Each `sha256` and `size` looks right; `available` is `yes`.
- [ ] Large resources are referenced in place, not copied, unless intentionally stored.
- [ ] The staging folder for plain secrets (before archiving) is removed or locked once the archive is created and verified.
- [ ] `config.json` is not inside a synced/shared folder; TLS keys (`*.key`, `ca.key`) are stored outside the repository and shared only as `ca.crt`.

## Phase 4 — Start the server and transfer to the destination

**Goal:** get every catalog resource onto the destination with verified checksums.

Source:

```powershell
# Optional: allow only the destination IP through Windows Firewall (admin PowerShell)
New-NetFirewallRule -DisplayName "LanMigrate (destination only)" `
  -Direction Inbound -Action Allow -Protocol TCP -LocalPort 18870 `
  -RemoteAddress 192.168.50.11 -Profile Private

# Create a connection code for the address the destination can reach
python -m lanmigrate server connection --host 192.168.50.10 --data "D:\migration\server-data"

# Serve (leave running in a dedicated terminal or scheduled task during the window)
python -m lanmigrate server serve --data "D:\migration\server-data"
```

Destination:

```powershell
python -m lanmigrate client discover                    # optional (prints https:// when the server uses TLS)
python -m lanmigrate client configure --code "LMG1-..."  # saves %LOCALAPPDATA%\LanMigrate\client.json
# With native TLS, give the destination the CA certificate (copy ca.crt over a trusted channel):
python -m lanmigrate client configure --code "LMG1-..." --ca "C:\Migration\tls\ca.crt"
python -m lanmigrate client ping
python -m lanmigrate client list

python -m lanmigrate client get app-config --dest "C:\Migration\incoming"
python -m lanmigrate client get mail-archive --dest "D:\Migration\incoming"
python -m lanmigrate client get secrets-bundle --dest "C:\Migration\incoming"

# Optional: send a file from the destination to the server inbox (authenticated, checksum-verified)
python -m lanmigrate client upload "C:\Migration\out\handover-notes.zip"
python -m lanmigrate client upload "C:\Migration\out\extra-config.zip" --name extra-config.zip
```

On the source, list received uploads with `python -m lanmigrate server inbox --data "D:\migration\server-data"`. Inbox files are not added to the catalog automatically.

Rules:

- Record a transfer log: resource ID, size, SHA-256 (short prefix or full value), destination path, timestamp, result. This is your evidence.
- If a download is interrupted (Ctrl+C, network drop, reboot), run the same `get` again; it resumes from `.part`. Do not delete `.part` unless the server file changed (`--no-resume` restarts cleanly).
- If the destination file already exists with different content, stop and decide; `--force` is deliberate.
- Large archives: verify the hash and test their integrity with the owning application (7-Zip "Test", container platform mount check, mail client open) before relying on them.
- Do not put connection codes or passphrases into the transfer log.
- Uploads are not idempotent: a second upload with the same inbox name returns HTTP 409 unless `--overwrite` is passed. Check `server inbox` before uploading.

Checks:

- [ ] Every planned resource is present on the destination with `Verified and saved`.
- [ ] Downloaded `secrets-bundle` matches the recorded SHA-256.
- [ ] The destination has free space for extraction/installation afterwards.
- [ ] If native TLS is used: `client configure --ca ...` succeeded, discovery shows `https://`, and the CA fingerprint matches the one printed by `certs create`.
- [ ] Any `client upload` result shows the expected size and SHA-256; the source confirms with `server inbox`.

### Recovering files missing after an extraction (Windows long paths)

If a ZIP or folder copy left files behind (for example because of the 260-character path limit), recover them with the dedicated command — never by re-extracting over the destination:

```powershell
# 1. Plan: nothing is written, the destination is not even created
python -m lanmigrate recover --archive "D:\migration\staging\docs-archive.zip" `
  --dest "D:\migration\restore\docs" --dry-run --report "D:\migration\reports\docs-plan.json"

# 2. Recover only the missing files (existing files are verified or reported as conflicts, never overwritten)
python -m lanmigrate recover --archive "D:\migration\staging\docs-archive.zip" `
  --dest "D:\migration\restore\docs" --report "D:\migration\reports\docs-recovery.json"

# 3. Verify: exit code 0 means every expected file is present_verified; exit code 3 means residual issues
python -m lanmigrate recover --archive "D:\migration\staging\docs-archive.zip" `
  --dest "D:\migration\restore\docs" --dry-run --json
```

- The manifest (path, size, SHA-256) is generated from the archive (or `--source-dir`) unless `--manifest` is supplied; `--emit-manifest` saves it for reuse.
- `conflict_mismatch` means the destination file differs from the source and was left untouched — decide manually which copy is authoritative.
- `missing_unrecoverable` means the archive/source does not contain the file listed in the manifest: check that the right source was supplied.
- Keep the JSON report as evidence in the migration record. See [recovery.md](recovery.md) for all statuses and exit codes.

## Phase 5 — Install and restore (destination)

**Goal:** turn verified downloads into a working workstation.

Suggested order (adapt to the case):

1. **Prerequisites:** OS updates, drivers, reboot if needed; package managers and runtimes.
2. **Packages:** install from manifests (e.g. `winget import`, npm/pip/editor extension lists). Log failures and retry/skip explicitly; do not hide them.
3. **Configuration:** copy config bundles into the right profile locations; keep a backup of any file you replace (timestamped).
4. **Environment:** user environment variables (non-secret values), `hosts` entries (adapt to the new machine where needed), scheduled tasks, services, printer queues, file associations.
5. **Data:** documents, downloads, mail archives, project folders. Keep mail archives in place and let the mail client open them; avoid duplicating multi-GB files needlessly.
6. **Containers:** restore the data disk image per platform instructions; verify images/volumes/networks and start stacks; check health endpoints.
7. **Secrets:** extract the encrypted bundle only now. Import SSH keys into the user's `.ssh` with restrictive permissions, set API keys in user environment or credential stores, import session data where supported. Delete temporary extraction folders when done.
8. **Manual items:** sign in to browsers, chat/assistant apps, terminal apps, password managers; re-add printers not restored automatically; configure 2FA.

Safety rules:

- **Never overwrite existing destination data silently.** If the destination already has a file/database/app data (for example an existing editor or agent session database), make a timestamped backup and merge rather than replace. For SQLite-backed app state, a vetted pattern is: backup → `INSERT OR IGNORE` rows from the old database in a transaction → `PRAGMA integrity_check` → verify counts. Keep the source copy intact.
- **Do not copy browser or DPAPI-bound profiles.**
- **Secrets handling:** never print key values; verify they are set by checking the variable exists and its length, not its content.
- **Least privilege:** avoid running user-level tools as Administrator unless required (for example editing `hosts` or firewall rules).

Checks:

- [ ] Package failures and skipped manual items are listed explicitly.
- [ ] Existing destination user data was backed up before any merge/overwrite.
- [ ] Secrets are applied but not echoed anywhere.

## Phase 6 — Reboot and verify

**Goal:** prove the destination works after a restart and that nothing depends on a temporary session setting.

1. **Reboot the destination.** After it comes back:
   - [ ] Environment variables and `hosts` entries persist.
   - [ ] Scheduled tasks and services are running/ready as intended.
   - [ ] Containers come up (or start stacks explicitly) and report healthy.
   - [ ] Applications open with the restored configuration.
2. **Run the transfer verification:** re-run `client get` for a couple of resources — already verified files are a no-op, which confirms destination integrity against the catalog.
3. **Continuity audit for synced/cloud applications** (if in scope):
   - Compare the inventory snapshot with what the application shows on the destination, on both the desktop app and the web version when available.
   - Confirm a small, representative sample of items: one per category (for example recent and old, inside and outside projects/folders) and, if applicable, one archived item. If the user has no archived items, record "not applicable".
   - Check ordering, last message/turn, ownership and that the item can be opened without sending anything. Do not send test messages, do not delete or archive anything, do not create accounts or workspaces.
   - Separate **"not visible in the UI snapshot"** from **"not in the account"** and from **"only in the historical backup"**. UI lists may be virtualised/scrolled; backup-only items are historical and must not be promised as automatically restorable.
   - Record evidence as counts, masked identifiers and atomic observations — never paste private content.
4. **Record the results** in a verification report:

| Check | Result | Evidence | Notes / pending action |
|---|---|---|---|
| Config groups restored | e.g. 19/19 | list of group names | — |
| Package targets | e.g. 118/121 | failure list with reasons | 3 accepted exceptions |
| Transfer checksums | all resources verified | transfer log | — |
| Services / containers | healthy | health-check output | — |
| Sample items | e.g. 4/4 confirmed | checkpoints recorded | archived: n/a |
| Manual items | list | operator confirmed | e.g. printer, sign-ins |

5. **Stop the server** (`Ctrl+C` in its terminal) when transfers and requests are finished. Remove the temporary firewall rules.

## Phase 7 — Accept, document, clean up

**Goal:** formal acceptance and safe decommissioning.

- [ ] Operator (you) accepts the destination against the agreed scope.
- [ ] Write the final report: what was migrated, what was verified (and by sample vs exhaustively), exceptions, pending manual items, evidence locations.
- [ ] Record decisions and deviations (for example "container data moved as disk image instead of per-volume export").
- [ ] **Only with explicit approval**, clean up: remove temporary firewall rules, revoke the token, delete staging/plain-secret folders, `.part` files from failed attempts, test downloads on the destination and old backups. When in doubt, keep the source and the encrypted archive until the destination has been accepted for a while.
- [ ] Keep the source untouched until the operator confirms the destination is fully adopted.

Cleanup checklist (must be authorised):

- [ ] Source data and profiles were **not** deleted as part of the migration.
- [ ] Temporary plain-secret staging folder removed.
- [ ] Encrypted bundle and catalogs kept or archived according to the agreed retention.
- [ ] Token rotated or `config.json` stored securely if the data directory is kept; server stopped.
- [ ] Firewall rules removed.
- [ ] Destination temporary extraction folders removed.
- [ ] Any exposed connection code treated as leaked and revoked.

---

## Migration-day timeline

| When | Source | Destination | Operator |
|---|---|---|---|
| Before | `server init`, add resources, review list, create connection code | Ensure free space, Python 3.10+, 7-Zip | Confirm scope, capture baseline inventory, prepare credentials for manual sign-in |
| Start | Firewall rule, `server serve` | `discover` / `configure`, `ping`, `list` | Verify both ends talk |
| Transfer | Monitor server log; answer requests | `get` resources in planned order; maintain transfer log | Approve any `--force`/overwrite decisions |
| Restore | Answer requests about config choices | Packages, configs, env, data, containers, secrets, manual logins | Enter logins/2FA/passphrases personally |
| Reboot | — | Reboot, persistence + health checks, continuity samples | Confirm samples visually where automation is unavailable |
| Close | Stop server, keep data for audit | Final report, remove temp files | Accept destination; authorise (or defer) cleanup |

## Acceptance report template

```markdown
# Migration acceptance — <scope id>

Date:
Source: <fictional label>    Destination: <fictional label>
Operator acceptance: <pending / accepted with notes / rejected>

## Summary
- Configuration groups: X/Y restored
- Package targets: X/Y installed (exceptions: …)
- Python / Node / editor extensions: X/Y, X/Y, X/Y
- Transfers verified: X/X resources (SHA-256); total bytes:
- Container platform / services health:
- Mail archives validated:
- Manual items: (list)

## Continuity samples (if applicable)
| Category | Archived | Visible on destination | Samples confirmed | Divergences |
|---|---|---|---|---|

## Exceptions and residual gaps
- …

## Evidence
- Transfer log: <path>
- Verification report: <path>
- Decisions log: <path>

## Cleanup
- Not authorised / deferred / authorised on <date>: <items>
```

## Rollback and stop conditions

- If the destination is unstable or a critical application cannot be restored, **stop the migration and keep using the source**. The source was never modified.
- Do not delete source data or the old machine's disk until the destination has been accepted and used successfully for an agreed period.
- If a token or passphrase leaks: rotate the token and re-encrypt secrets with a new passphrase before continuing (see [security-model.md](security-model.md#incident-response)).

## Quick command card

```powershell
# SOURCE
python -m lanmigrate server init --data "D:\migration\server-data"
python -m lanmigrate server add "D:\migration\staging\app-config.zip" --id app-config --category config --copy --data "D:\migration\server-data"
python -m lanmigrate server list --data "D:\migration\server-data"
python -m lanmigrate server connection --host 192.168.50.10 --data "D:\migration\server-data"
python -m lanmigrate server serve --data "D:\migration\server-data"
python -m lanmigrate server requests --status pending --data "D:\migration\server-data"
python -m lanmigrate server reply req-20260115-143012-7f3a "Reply text" --data "D:\migration\server-data"
python -m lanmigrate server remove mail-archive --data "D:\migration\server-data"

# DESTINATION
python -m lanmigrate client discover
python -m lanmigrate client configure --code "LMG1-..."
python -m lanmigrate client ping
python -m lanmigrate client list
python -m lanmigrate client get app-config --dest "C:\Migration\incoming"
python -m lanmigrate client request "Question for the source side" --from agent-dest --category agent
python -m lanmigrate client await req-20260115-143012-7f3a --timeout 600
python -m lanmigrate client watch --timeout 1800 --interval 3
python -m lanmigrate client upload "C:\Migration\out\handover-notes.zip" --json

# RECOVERY (any machine, offline)
python -m lanmigrate recover --archive "D:\migration\staging\docs-archive.zip" --dest "D:\migration\restore\docs" --dry-run
python -m lanmigrate recover --archive "D:\migration\staging\docs-archive.zip" --dest "D:\migration\restore\docs" --report "D:\migration\reports\docs-recovery.json"
```
