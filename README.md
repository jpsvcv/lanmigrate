# LanMigrate

**Auditable, offline-first workstation migration over your local network.**

LanMigrate is a small, dependency-free toolkit for moving selected files, configuration bundles and large archives from one Windows workstation to another over a trusted LAN — with a curated catalog, SHA-256 verification, resumable downloads, a simple request/reply channel for operator or agent hand-offs, and a migration playbook distilled from a real two-machine migration.

Nothing leaves your network. There is no cloud service, no account, no telemetry and no third-party Python package.

---

## Table of contents

- [Why LanMigrate exists](#why-lanmigrate-exists)
- [Proven in a real migration](#proven-in-a-real-migration)
- [Features](#features)
- [How it works](#how-it-works)
- [Requirements](#requirements)
- [Installation](#installation)
- [Quick start](#quick-start)
  - [0. Prepare the network and the firewall](#0-prepare-the-network-and-the-firewall)
  - [1. On the source workstation: build the catalog and start serving](#1-on-the-source-workstation-build-the-catalog-and-start-serving)
  - [2. On the destination workstation: connect, list and download](#2-on-the-destination-workstation-connect-list-and-download)
  - [3. Operator / agent hand-offs with requests and replies](#3-operator--agent-hand-offs-with-requests-and-replies)
  - [4. Secrets: encrypted bundles only](#4-secrets-encrypted-bundles-only)
  - [5. Verify and close](#5-verify-and-close)
- [Command reference](#command-reference)
- [How verification works](#how-verification-works)
- [Security model at a glance](#security-model-at-a-glance)
- [What LanMigrate deliberately does not do](#what-lanmigrate-deliberately-does-not-do)
- [The migration playbook](#the-migration-playbook)
- [Case study: what worked, what did not](#case-study-what-worked-what-did-not)
- [Repository layout](#repository-layout)
- [Testing](#testing)
- [Documentation](#documentation)
- [FAQ](#faq)
- [Contributing and security](#contributing-and-security)
- [License](#license)

---

## Why LanMigrate exists

Moving to a new PC is rarely a single operation. It is a mix of:

- small configuration bundles, package manifests and setup notes;
- a few very large archives (mail stores, disk images, media);
- secrets that must not be copied casually;
- application profiles that simply cannot be copied (DPAPI-bound profiles, browser cookies, tokens);
- manual steps that need a human at the destination (logins, 2FA, printer setup);
- and a need to *prove* that everything arrived intact.

Whole-disk cloning is too heavy and often illegal or impractical across different hardware and Windows installations. Cloud sync is not always allowed for the data involved, and it turns a LAN transfer into a third-party upload. USB drives are simple until one disconnects halfway through a large copy.

LanMigrate occupies the middle ground: **a curated, authenticated, resumable HTTP catalog served from the old PC over the LAN, driven by a CLI on both ends, with checksums as the source of truth.** A lightweight request queue lets the destination operator (or a coding agent working with the operator) pause and ask the source side for a decision, and receive the answer in an auditable file.

The project was extracted from a real, full migration of two Windows 11 workstations, then sanitized, generalized and packaged so others can reuse the transfer and coordination layer without inheriting any personal data or site-specific scripts.

## Proven in a real migration

The architecture in this repository is the generalized version of the transport and coordination layer used in a real workstation migration carried out in 2026. All names, accounts, paths and identifiers from that project have been removed; only aggregate results are published.

| Area | Verified result |
|---|---|
| Configuration groups | **19 / 19** restored and verified on the destination |
| Windows package targets | **118 / 121** (97.5%); the 3 exceptions were documented (one superseded by a newer runtime already installed, one package no longer available upstream, one vendor checksum mismatch) |
| Python environment | **206 / 206** distributions plus 4 editable local checkouts |
| Global npm packages | **2 / 2** |
| Editor extensions | **87 / 93** (93.5%) |
| Local model runtime | **2 / 2** model tags validated |
| Container platform | Whole data-disk image (~84 GiB) restored in one piece; **51 containers, 77 images, 43 volumes and 30 networks** preserved; 12 containers came back after boot; an application stack with database, API and web tiers reported healthy |
| Mail archives | **35.9 GB** and **27.6 MB** archives validated by size and SHA-256 |
| Files | **737** downloaded files transferred; long paths (> 260 characters) surfaced as the main residual gap (~170 Markdown documents needed special handling) |
| Secrets | SSH keys, terminal-profile exports, editor/agent session data and API keys packed in a **74.9 MB 7z AES-256 archive** (encrypted headers); passphrase kept off the catalog and out of chat |
| Assistant session merge | Source database had **8 projects / 12 sessions / 2,529 messages / 5,295 parts**; merged into the destination database with `INSERT OR IGNORE` after a backup → **11 projects / 14 sessions / 2,866 messages / 5,876 parts**, integrity check `ok` |
| AI-assistant continuity audit | Read-only archive: **1,076 conversations, 45 projects**. Destination app showed **43 projects**; **4 sample conversations** confirmed; 2 archive-only projects classified as historical. No messages sent; no cookies, tokens or AppData copied |
| Agent hand-offs | **11** numbered status checkpoints exchanged through the request queue; the catalog was kept under ~20 small resources so listings answered in about **0.1 s** |
| Cloud exposure | **Zero** inbound ports opened to the internet, zero cloud relay, zero telemetry |

The full anonymized narrative, including what failed and why, is in [docs/case-study.md](docs/case-study.md).

## Features

- **Curated catalog** — only files you explicitly add are exposed. Every resource gets an ID, display name, category, description, size and SHA-256.
- **Lazy integrity refresh** — sizes and hashes are recomputed only when the file actually changed on disk; large immutable files are not rehashed on every listing.
- **Authenticated HTTP API** — every `/api/*` request requires a bearer token generated on first run. Token comparisons are constant-time.
- **Resumable, checksum-verified downloads** — partial transfers live in `<file>.part`; interrupted downloads resume with HTTP `Range` requests. A download is only promoted to its final name after size and SHA-256 match.
- **Idempotent client** — asking again for an already verified file is a no-op; an existing file with different content is refused unless `--force` is given.
- **Zero-configuration discovery** — an optional UDP responder answers LAN broadcast probes so the destination can find the server URL.
- **Request/reply hand-off queue** — the destination can create a request and wait for an answer; the source lists pending requests and replies. A `watch` command prints new requests exactly once, with local deduplication.
- **Sensitive-name guard** — files whose names look like credentials (`id_rsa`, `.env`, `Cookies`, `Login Data`, `token`, `*.kdbx`, `*.pem`, …) are refused by the catalog unless explicitly overridden. Secrets are meant to travel inside an AES-256 encrypted archive.
- **Single-file connection code** — `LMG1-...` carries the server URL and token for a one-step client setup (and is treated as a secret).
- **Standard library only** — Python 3.10+, no pip dependencies, no build step, no service to install.
- **Cross-platform CLI, Windows-first** — works on Windows, macOS and Linux; defaults keep server data and client configuration outside the repository.

## How it works

```mermaid
flowchart LR
    subgraph SRC["Source workstation (old PC)"]
        A["server CLI<br/>init · add · connection · reply"]
        C[("catalog.json")]
        R[("requests/")]
        H["HTTP API :18870<br/>Bearer token · Range"]
        U["UDP responder :18871"]
        F[("Curated files<br/>in place or copied")]
        A --> C
        A --> R
        H --> C
        H --> R
        H --> F
        U -. "answers HTTP port" .-> H
    end

    subgraph DST["Destination workstation (new PC)"]
        B["client CLI<br/>configure · ping · list · get"]
        W["client watch / await<br/>operator or agent loop"]
        O[("downloads/<br/>.part → verified file")]
        B --> O
    end

    B -- "HTTP over trusted LAN" --> H
    W -- "requests / replies" --> H
    W -. "UDP broadcast probe" .-> U
```

1. **Curate (source).** Files are added to a catalog stored in a data directory owned by the source host. The file is hashed once when added. By default the catalog references the file where it lives (`--copy` stores a copy inside the data directory instead).
2. **Serve (source).** `server serve` exposes a small JSON API and the download endpoint, plus an optional UDP discovery responder. A token generated on first run protects every API call.
3. **Connect (destination).** The operator generates an `LMG1-...` connection code on the source and enters it on the destination (or passes the URL and token separately via the code). The client configuration is stored outside the repository.
4. **Transfer (destination).** `client get` downloads into a `.part` file, resumes from the current offset when one exists, and renames the file only after size and SHA-256 match the catalog.
5. **Coordinate.** When a decision or a manual step is needed, the destination creates a request, and the source operator or agent answers it. `client await` waits for the reply; `client watch` prints new pending requests once each.

The wire protocol is documented in [docs/protocol.md](docs/protocol.md); design decisions and data layout are in [docs/architecture.md](docs/architecture.md).

## Requirements

- **Python 3.10 or newer** on both workstations (tested on Python 3.12 / Windows 11).
- **A trusted local network** both machines can reach (same subnet or routed LAN). Discovery requires broadcast on UDP port 18871; direct connection by IP does not.
- Optional: **7-Zip 23+** on both ends if you stage secrets in AES-256 archives (recommended, not bundled).
- No administrator rights are needed for LanMigrate itself. Allowing the port through Windows Firewall is a separate, optional administrator step.

## Installation

LanMigrate is a pure-Python package with no runtime dependencies.

```powershell
git clone <this-repository-url> lanmigrate
cd lanmigrate

# Option A - run directly from the checkout (no installation):
python -m lanmigrate --version

# Option B - install the `lanmigrate` command in an isolated environment:
pipx install .        # or: py -m pip install --user .
lanmigrate --version
```

The examples below use `python -m lanmigrate` so they work from a fresh checkout. If you installed the package, replace it with `lanmigrate`.

No data is written inside the repository. Defaults:

| Item | Windows default | Linux / macOS default | Override |
|---|---|---|---|
| Server data directory | `%LOCALAPPDATA%\LanMigrate\server` | `~/.local/share/lanmigrate/server` | `--data` or `LANMIGRATE_DATA` |
| Client configuration | `%LOCALAPPDATA%\LanMigrate\client.json` | `~/.config/lanmigrate/client.json` | `--config` or `LANMIGRATE_CLIENT_CONFIG` |
| Watch state | next to the client configuration (`watch-state.json`) | same | `--state` |

## Quick start

The walkthrough uses fictional machines and data:

| Role | Host | User | Address |
|---|---|---|---|
| Source (old PC) | `WS-OLD-01` | `alex` | `192.168.50.10` |
| Destination (new PC) | `WS-NEW-01` | `alex` | `192.168.50.11` |

The files are also fictional (`app-config.zip`, `drivers-bundle.7z`, `mail-archive.pst`). Adapt the paths and addresses to your environment.

### 0. Prepare the network and the firewall

Use an isolated or trusted LAN (wired gigabit is ideal for large transfers). Do **not** configure router port forwarding, DMZ or UPnP rules for LanMigrate; it is designed for LAN use, not for exposure to the internet.

By default the server binds `0.0.0.0` on TCP 18870 and answers UDP discovery on 18871. On Windows, allow only the destination address through the private firewall profile (PowerShell **as Administrator**, on the source):

```powershell
New-NetFirewallRule -DisplayName "LanMigrate (destination only)" `
  -Direction Inbound -Action Allow -Protocol TCP -LocalPort 18870 `
  -RemoteAddress 192.168.50.11 -Profile Private
```

Add a second rule for `-Protocol UDP -LocalPort 18871` only if you want UDP discovery. If you prefer not to open an inbound port at all, run the server bound to loopback (`--host 127.0.0.1`) and forward the port through an SSH tunnel or VPN you control; for a direct LAN transfer, the scoped rule above (or an equivalent one added by your endpoint management tooling) is required. Remove the rules after the migration:

```powershell
Remove-NetFirewallRule -DisplayName "LanMigrate (destination only)"
```

> On the source workstation you can also bind explicitly to the LAN interface with `--host 192.168.50.10` when starting the server.

### 1. On the source workstation: build the catalog and start serving

All server data lives in a directory you choose (here `D:\migration\server-data`). It contains `config.json` (token), `catalog.json`, `requests/`, `files/` and `log/`.

```powershell
# Create the data directory, catalog and access token
python -m lanmigrate server init --data "D:\migration\server-data"

# Add curated resources (hashed immediately)
python -m lanmigrate server add "D:\migration\staging\app-config.zip" `
  --id app-config --category config `
  --description "Editor and shell settings" --data "D:\migration\server-data"

python -m lanmigrate server add "D:\migration\staging\drivers-bundle.7z" `
  --id drivers-bundle --category bundle `
  --description "Vendor driver and firmware bundle" --copy `
  --data "D:\migration\server-data"

python -m lanmigrate server add "D:\migration\staging\mail-archive.pst" `
  --id mail-archive --category document `
  --description "Mail archive (handle as private data)" `
  --data "D:\migration\server-data"

# Inspect the catalog
python -m lanmigrate server list --data "D:\migration\server-data"
```

Example output:

```text
ID             CATEGORY  SIZE       AVAIL  NAME
--------------  --------  ---------  -----  ----------------------------------
app-config      config    1.4 MiB    yes    app-config
drivers-bundle  bundle    812.0 MiB  yes    drivers-bundle
mail-archive    document  27.6 MiB   yes    mail-archive
```

Create a connection code that encodes the URL the **destination** can reach. The code embeds the token, so handle it like a password and share it only over a trusted channel:

```powershell
python -m lanmigrate server connection --host 192.168.50.10 --data "D:\migration\server-data"
# -> LMG1-... (one line on stdout; a warning is printed on stderr)
```

Start the server and leave it running during the migration:

```powershell
python -m lanmigrate server serve --data "D:\migration\server-data"
# LanMigrate 1.0.0 serving D:\migration\server-data
#   HTTP API:  http://0.0.0.0:18870
#   Discovery: UDP 18871 (LAN broadcast)
```

Useful options: `--port 18870` (override the port stored by `init`), `--host 192.168.50.10` (bind one interface), `--no-discovery` (disable UDP), `--discovery-port 18871`.

### 2. On the destination workstation: connect, list and download

```powershell
# Optional: find servers on the LAN (UDP broadcast; exits with code 3 if none reply)
python -m lanmigrate client discover

# Save the connection code as a local configuration (tests the connection first)
python -m lanmigrate client configure --code "LMG1-..."

# Check connectivity again at any time
python -m lanmigrate client ping

# See what is available
python -m lanmigrate client list
```

`configure` verifies the token with a ping before writing anything. To avoid putting the code in shell history, set an environment variable and omit `--code`:

```powershell
$env:LANMIGRATE_CODE = "LMG1-..."
python -m lanmigrate client configure
Remove-Item Env:\LANMIGRATE_CODE
```

Download resources into a staging directory on the destination:

```powershell
python -m lanmigrate client get app-config --dest "C:\Migration\incoming"
python -m lanmigrate client get drivers-bundle --dest "C:\Migration\incoming"
python -m lanmigrate client get mail-archive --dest "D:\Migration\incoming"
```

What happens during `get`:

1. The client asks for the resource metadata (size, SHA-256, availability).
2. If the destination file already exists with the expected hash, nothing is downloaded.
3. If an existing destination file has *different* content, the client refuses; use `--force` to replace it deliberately.
4. Data is written to `<output>.part`. If a `.part` file is present (for example after Ctrl+C, a reboot or a network drop), the client sends `Range: bytes=<offset>-` and appends the remainder.
5. After the stream ends, size and SHA-256 are verified. Only then is `.part` renamed to the final file. On mismatch the partial file is deleted and the command fails.

If the transfer is interrupted, simply run the same command again:

```powershell
python -m lanmigrate client get mail-archive --dest "D:\Migration\incoming"
# resumes from the existing .part file
```

The final path is printed on stdout, so scripts can capture it:

```powershell
$file = python -m lanmigrate client get app-config --dest "C:\Migration\incoming" --quiet
```

Useful options: `--output <path>` (exact destination file), `--no-resume` (discard any `.part` and start over), `--force` (replace a conflicting destination file), `--quiet` (no progress output).

### 3. Operator / agent hand-offs with requests and replies

Some steps need a decision or a manual action at one end while the other end keeps working. The request queue is a small, durable message channel for that. Messages are plain data: never include passwords, tokens, recovery codes or private keys.

**On the destination** — create a request and wait for the reply:

```powershell
python -m lanmigrate client request `
  "Driver bundle is downloaded and verified. Should the print queue be recreated before the reboot?" `
  --from agent-dest --category agent
# Created request req-20260115-143012-7f3a
# Wait for a reply with: lanmigrate client await req-20260115-143012-7f3a

python -m lanmigrate client await req-20260115-143012-7f3a --timeout 600 --interval 3
```

`await` returns as soon as the request is answered (exit code 0), or exits with code **3** when the timeout expires. `--timeout 0` waits indefinitely.

**On the source** — list pending requests and answer:

```powershell
python -m lanmigrate server requests --status pending --data "D:\migration\server-data"
python -m lanmigrate server reply req-20260115-143012-7f3a `
  "Yes: recreate the queue from 'Queue settings.txt', then reboot." `
  --data "D:\migration\server-data"
```

**A watcher on either side** — `client watch` prints each new pending request once and remembers seen IDs locally, so restarts do not replay old messages:

```powershell
python -m lanmigrate client watch --timeout 1800 --interval 3
# ... prints "=== Pending request req-... ===" blocks as they arrive ...
# exit code 0 if at least one new request was printed, 3 if the timeout expired with none
```

Use `--once` to print unseen pending requests and exit immediately, or `--timeout 0` to watch forever. Exit code 3 with no output means "nothing new before the timeout", which is useful in a loop.

A complete worked example, including how to structure status checkpoints and how a destination agent should treat request text as untrusted data, is in [docs/agent-workflow.md](docs/agent-workflow.md).

### 4. Secrets: encrypted bundles only

LanMigrate deliberately refuses to catalog files whose names look like credentials. The recommended pattern is:

1. Collect secrets into a dedicated staging folder on the source.
2. Create a **7z archive with AES-256 and encrypted headers** using 7-Zip, letting it prompt for a passphrase (omit the value after `-p` so the passphrase does not land in shell history):

   ```powershell
   7z a -t7z -mhe=on -mx=5 -p "D:\migration\staging\secrets-migration.7z" "D:\migration\staging\secrets\*"
   ```

3. Add only the encrypted archive to the catalog and transfer it like any other resource:

   ```powershell
   python -m lanmigrate server add "D:\migration\staging\secrets-migration.7z" `
     --id secrets-bundle --category bundle `
     --description "AES-256 encrypted secrets bundle" `
     --data "D:\migration\server-data"
   ```

4. On the destination, verify the archive's hash, then extract it interactively after the download completes.

Keep the passphrase out of the catalog, out of request messages, out of shell history and out of any chat or issue tracker. A passphrase typed into a local terminal prompt is fine; one pasted into a shared log is not. See [docs/security-model.md](docs/security-model.md) for the full model and a list of material that should never be bulk-copied (browser cookies/profiles, DPAPI-bound application data, OS credential stores).

### 5. Verify and close

- Every `client get` already verifies size and SHA-256; the output line `Verified and saved: <path>` is your evidence.
- Run the migration's own acceptance checks (application health checks, a reboot, opening a sample project or conversation, checking a few restored settings).
- Stop the server with `Ctrl+C` when finished. The catalog and request history remain on disk for audit.
- Remove any firewall rules you added for the transfer.
- Do not delete the source files or old machine data until the destination has been accepted and the operator explicitly approves cleanup. LanMigrate never deletes anything outside its own data directory.

To revoke access (for example if a connection code was exposed):

```powershell
# Stop the server, then:
Remove-Item "D:\migration\server-data\config.json"
python -m lanmigrate server init --data "D:\migration\server-data" --port 18870
python -m lanmigrate server connection --host 192.168.50.10 --data "D:\migration\server-data"
```

The catalog and requests are kept; a new token is generated and every client must be configured again with the new connection code. Old tokens receive HTTP 401.

## Command reference

Every command supports `-h` / `--help`. `python -m lanmigrate` can be replaced by `lanmigrate` after installation.

### Server commands (source workstation)

| Command | Purpose | Key options |
|---|---|---|
| `server init` | Create the data directory, catalog and access token | `--data DIR`, `--port N` |
| `server connection` | Print an `LMG1-...` connection code (contains the token) | `--host ADDR` (required), `--data DIR` |
| `server serve` | Start the HTTP API and UDP discovery responder | `--host ADDR` (default `0.0.0.0`), `--port N`, `--discovery-port N`, `--no-discovery`, `--data DIR` |
| `server add PATH` | Hash and add a file to the catalog | `--id ID`, `--name TEXT`, `--description TEXT`, `--category LABEL`, `--copy`, `--allow-sensitive`, `--json`, `--data DIR` |
| `server list` | List catalog resources; refreshes size/hash when files changed | `--no-refresh`, `--json`, `--data DIR` |
| `server remove ID` | Remove a resource from the catalog | `--delete-copied`, `--data DIR` |
| `server requests` | List requests, oldest first | `--status pending\|answered\|all`, `--json`, `--data DIR` |
| `server reply REQUEST_ID MESSAGE` | Answer a request | `--json`, `--data DIR` |

### Client commands (destination workstation)

| Command | Purpose | Key options |
|---|---|---|
| `client configure` | Validate and save the connection code as a local config | `--code LMG1-...` (or env `LANMIGRATE_CODE`), `--url URL` (override embedded URL), `--no-test`, `--config FILE` |
| `client ping` | Check reachability and token validity | `--json`, `--config FILE` |
| `client list` | List the server catalog | `--json`, `--config FILE` |
| `client get ID` | Download, resume and verify a resource | `--dest DIR` (default `downloads`), `--output PATH`, `--no-resume`, `--force`, `--quiet`, `--config FILE` |
| `client request MESSAGE` | Create a pending request | `--from LABEL` / `--sender LABEL`, `--category LABEL`, `--json`, `--config FILE` |
| `client await REQUEST_ID` | Wait for a request to be answered | `--timeout SECONDS` (default 600; 0 = forever), `--interval SECONDS` (default 3), `--json`, `--config FILE` |
| `client watch` | Print new pending requests once each | `--interval SECONDS`, `--timeout SECONDS` (default 1800; 0 = forever), `--once`, `--state FILE`, `--config FILE` |
| `client discover` | Find servers via UDP broadcast/unicast | `--timeout SECONDS` (default 3), `--port N`, `--target ADDR`, `--json` |

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | Handled error (authentication failure, checksum mismatch, conflicting file, validation error, unreachable server…) |
| `2` | Invalid command-line usage (from argparse) |
| `3` | Timeout or empty result: `client await` timed out, `client watch` saw no new requests before its timeout, `client discover` got no replies |
| `130` | Interrupted with Ctrl+C |

### Environment variables

| Variable | Used by | Effect |
|---|---|---|
| `LANMIGRATE_DATA` | server | Default server data directory |
| `LANMIGRATE_CLIENT_CONFIG` | client | Default client configuration path |
| `LANMIGRATE_CODE` | `client configure` | Connection code when `--code` is omitted |

## How verification works

- **At publish time (`server add`)** the file is hashed with SHA-256 (1 MiB chunks) and its size and nanosecond modification time are stored in `catalog.json`.
- **On refresh (`list`, API catalog call, download)** the server stats the file. The hash is recomputed only when size or modification time changed; if the file disappeared, the entry becomes `available: false` with an explanatory error and downloads return HTTP 404.
- **In transit** every download response carries `ETag`, `X-Checksum-Sha256`, `Accept-Ranges: bytes` and `Content-Length`. Byte ranges are single-range only (`bytes=start-end`, `bytes=start-`, `bytes=-suffix`); invalid ranges receive HTTP 416 with `Content-Range: bytes */<size>`.
- **On the destination** the client writes to `.part`, compares final size and SHA-256 against the metadata, removes bad partial files and only then renames the result. A second `get` for a verified file is a no-op; a conflicting file is refused unless `--force` is used.
- **Request queue** files are written atomically (`write temp → os.replace`) under per-store locks, so a crash cannot leave half-written JSON.

## Security model at a glance

- **Trust boundary:** LanMigrate is designed for a trusted private LAN. HTTP is used **without TLS**; the bearer token and file contents are not encrypted in transit. If your network is not trusted, run LanMigrate over a VPN, an isolated VLAN or a TLS-terminating reverse proxy you control.
- **Authentication:** a random token (`secrets.token_urlsafe(24)`) is generated on first run and stored in `<data>/config.json`; all API endpoints require `Authorization: Bearer <token>` (or `X-LanMigrate-Token`). Unauthenticated calls receive 401.
- **Connection codes** (`LMG1-...`) contain the URL and token in reversible base64url — they are convenient, not encrypted. Treat them like passwords; prefer the environment variable over shell arguments, and rotate by regenerating `config.json` as shown above.
- **Least exposure:** bind to the LAN interface you need and scope firewall rules to the destination IP. Do not port-forward. Disable UDP discovery with `--no-discovery` if you do not need it.
- **Secrets stay out of the catalog:** the sensitive-name guard blocks likely credential files; use AES-256 7z bundles with encrypted headers and out-of-band passphrases.
- **Logs and reports:** the server logs client address, method, path and status; it never logs tokens or request/reply bodies.
- **Data is not instructions:** request and reply text is untrusted data. A destination agent must show it to the human operator rather than executing it as an instruction.

Read the full threat model, hardening checklist and incident steps in [docs/security-model.md](docs/security-model.md).

## What LanMigrate deliberately does not do

LanMigrate is one layer of a migration, not an automated "move everything" button:

- **No browser profiles, cookies, tokens or password databases** are copied. Those profiles are bound to Windows user protection (DPAPI) or become invalid when copied; sign in again manually.
- **No DPAPI-bound application data** (for example terminal or chat apps whose local state cannot be decrypted on another machine/user) — reconfigure or sign in manually.
- **No automatic secret handling** — secrets should travel only inside an encrypted archive with a passphrase exchanged out of band.
- **No cloud relay, telemetry, account or external service.**
- **No port forwarding, UPnP or internet exposure.**
- **No deletion or modification of source files**; `remove` only edits the catalog (and optionally deletes a copy stored inside the data directory when `--delete-copied` is passed).
- **No whole-disk cloning** — for disk images (for example a container platform's data disk) add the image file as one resource and restore it with the platform's own tooling.
- **No execution of request messages** — the request queue is a message channel, not a remote shell.

## The migration playbook

The operator runbook distilled from the real migration has seven phases. Full checklists, decision matrices and acceptance templates are in [docs/operator-playbook.md](docs/operator-playbook.md).

| Phase | Goal | Key output |
|---|---|---|
| 0. Prepare | Authorize the work, confirm both machines and the network, agree what is out of scope | Signed-off scope and rollback plan |
| 1. Inventory | Collect apps, package managers, extensions, environment variables, services, tasks, printers, file associations, `hosts`, config folders, data locations — **without secrets** | Sanitized inventory and manifests |
| 2. Stage & curate | Copy small artifacts to staging; create encrypted secrets bundle; decide transfer method per artifact | Curated catalog + encrypted bundle |
| 3. Transfer | Configure client, download with resume/checksum, transfer large images by direct reference | Verified files on destination + checksum log |
| 4. Install & restore | Install packages, restore configs, import data, start services; keep manual steps manual | Restored system |
| 5. Reboot & verify | Reboot, confirm persistence (hosts, env, tasks, mounts, containers), run health checks | Verification report |
| 6. Continuity audit | Validate sample items (projects, conversations, files) in the primary application, on app and web if applicable | Sample-based continuity table |
| 7. Accept & hand over | Operator accepts the destination; only then discuss cleanup with explicit approval; keep original intact | Final report and decisions log |

**Choosing the transfer method** (the central lesson of the case study):

| Artifact | Recommended method | Why |
|---|---|---|
| Small config bundles, manifests, scripts | LanMigrate catalog (`server add` + `client get`) | Fast, hashed, individually tracked |
| Large archives (mail stores, disk images) | LanMigrate catalog by reference (no `--copy`) | No duplicate copy; resumable download; hash verified |
| Secrets, keys, API tokens | AES-256 7z bundle added as one catalog resource | Single encrypted artifact; passphrase out of band |
| Container platform data | Whole data disk image restored by the platform | Avoids slow/error-prone per-container, per-volume export |
| Browser profiles, DPAPI-bound app state | Manual sign-in/reconfiguration | Copies do not survive or are security risks |
| Downloaded files, media trees | Bulk copy (robocopy/rsync) or catalog for notable bundles | Long paths and sheer count need dedicated tools |

## Case study: what worked, what did not

The full anonymized case study is in [docs/case-study.md](docs/case-study.md). Highlights:

**What worked well**

- Separating *curated transfer* from *whole-system restore*: 19/19 config groups, 118/121 Windows package targets, 206/206 Python distributions and 87/93 editor extensions restored, while container data moved as a single 84 GiB disk image instead of hundreds of exports.
- Hash verification everywhere: large mail archives and the encrypted secrets bundle were validated before use; the 74.9 MB secrets archive was applied only after its checksum matched.
- Keeping large finished resources out of the catalog after transfer: rehashing an 84 GiB image or a 36 GB mail archive on every listing was slow, so the catalog was trimmed to under ~20 small resources and listings dropped to about 0.1 s.
- The request queue for agent hand-offs: 11 status checkpoints kept a human in the loop for logins, reboots and decisions without blocking the work on either side.
- A sample-based continuity audit for a cloud-synced AI assistant: 4 conversations across projects and general space were confirmed on the destination app, and the app retained projects after a close/reopen cycle. Counts of visible projects were treated as UI snapshots, not definitive deletion evidence.

**What did not work, and what changed**

- **Copying application-bound profiles** (terminal app, classic mail client): local state was tied to the old installation/user and did not sync. These moved to the manual checklist.
- **Per-object container exports** were abandoned in favour of a single disk image restore.
- **Rehashing huge files on every catalog refresh** caused timeouts; lazy refresh by size/mtime and removing finished large entries fixed it.
- **Long Windows paths (> 260 characters)** caused about 170 Markdown files to need special handling; the playbook now calls this out as a planned step.
- **Package churn**: one package target was superseded by a newer runtime, one had disappeared upstream, one vendor download had a changed checksum. The report records exceptions instead of hiding them.
- **Discovery tooling**: an automation browser was unavailable on the destination, so the web continuity check was recorded as a manual confirmation by the operator rather than reported as automated.

## Repository layout

```text
lanmigrate/
├── README.md
├── LICENSE
├── SECURITY.md
├── CONTRIBUTING.md
├── CHANGELOG.md
├── pyproject.toml
├── .gitignore
├── .gitattributes
├── lanmigrate/
│   ├── __init__.py
│   ├── __main__.py
│   ├── common.py       # constants, JSON helpers, hashing, connection codes, guards
│   ├── server.py       # catalog, HTTP API, request queue, UDP discovery responder
│   ├── client.py       # config, API client, resumable verified download, discovery
│   └── cli.py          # argparse CLI
├── tests/
│   └── test_lanmigrate.py
└── docs/
    ├── architecture.md
    ├── protocol.md
    ├── security-model.md
    ├── operator-playbook.md
    ├── agent-workflow.md
    ├── case-study.md
    └── troubleshooting.md
```

## Testing

The test suite uses only the standard library and starts real servers on ephemeral loopback ports (no external network access needed):

```powershell
python -m unittest discover -s tests -v
```

The 36 tests cover: slugs and safe filenames, sensitive-name detection, connection-code round-trip and rejection of malformed codes, catalog add/remove/refresh/copy, missing-file reporting, authentication (401), unsupported methods (405), full and ranged downloads (206/416), request/reply flow and validation (400/404/413), download verification, conflict refusal and `--force`, resume from partial and corrupted files, zero-byte resources, await success and timeout, UDP discovery, and the client/server CLI end to end.

## Documentation

| Document | What you will find |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, data directory layout, lifecycle, design decisions and trade-offs |
| [docs/protocol.md](docs/protocol.md) | HTTP API reference, JSON schemas, ranges, connection code format, UDP discovery, error codes |
| [docs/security-model.md](docs/security-model.md) | Trust boundary, token handling, connection codes, secret bundles, firewall, incident response |
| [docs/operator-playbook.md](docs/operator-playbook.md) | Phase-by-phase migration runbook with checklists, decision matrix and acceptance template |
| [docs/agent-workflow.md](docs/agent-workflow.md) | Using the request queue between an operator and a destination agent; status checkpoints; safety rules |
| [docs/case-study.md](docs/case-study.md) | Anonymized real-world case study: constraints, results, failures, lessons |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common errors and fixes (401, 404, 416, checksum mismatch, firewall, discovery, long paths, port conflicts) |

## FAQ

**Is LanMigrate encrypted?**
No. It authenticates API calls and verifies file integrity, but it does not encrypt traffic or files. Run it on a trusted LAN (or VPN) and put secrets in an AES-256 encrypted archive before adding them to the catalog.

**Why HTTP instead of HTTPS?**
Zero setup on a fresh Windows machine: no certificates to issue or trust. TLS would add protection against LAN eavesdropping; if you need it, tunnel LanMigrate over a VPN or place it behind a TLS reverse proxy you control.

**Can I transfer a 100 GB file?**
Yes, as long as the destination has space. The file is hashed once when added (which takes time proportional to its size), streamed in 256 KiB chunks, and resumed with `Range` requests if interrupted. If the file is already on a readable disk on the destination, copying it directly is faster; use LanMigrate when you want the catalog, token and checksum evidence.

**Does the destination need Python too?**
Yes, the CLI runs on both machines. Python 3.10+ is the only requirement; no packages are installed.

**What if UDP discovery finds nothing?**
Broadcast is often blocked across VLANs, guest Wi-Fi or client isolation. Use `server connection --host <source-IP>` and configure the code directly; discovery is a convenience, not a requirement.

**Can I run the server on a different port?**
Yes: `server init --port 19000` or `server serve --port 19000`; generate the connection code afterwards so it embeds the chosen port.

**How do I rotate the token?**
Stop the server, delete `<data>/config.json`, run `server init` again and generate a new connection code; then reconfigure each client. Catalog and requests are preserved.

**Does LanMigrate work on Linux/macOS?**
The code is pure Python and has no Windows-specific dependencies; defaults adapt to `~/.local/share` and `~/.config`. It is tested on Windows 11 and expected to work anywhere Python 3.10+ runs.

## Contributing and security

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). Please never include real credentials, personal data, hostnames, IP addresses or user paths in issues, tests, sample catalogs or documentation; use fictional values like the ones in this repository.

Report security issues privately through GitHub's **Security → Report a vulnerability** on this repository rather than opening a public issue. Details are in [SECURITY.md](SECURITY.md).

## License

Released under the [MIT License](LICENSE). LanMigrate is an independent open-source project; product names mentioned in the documentation are used only for identification and belong to their respective owners.
