# LanMigrate

**Auditable, offline-first workstation migration over your local network.**

**The whole migration can be assisted by AI agents on both computers, talking and interacting with each other through LanMigrate**, while a human operator stays in control of authorisation, logins, secrets and final acceptance.

LanMigrate is a small toolkit for moving selected files, configuration bundles and large archives from one Windows workstation to another over a trusted LAN — with a curated catalog, SHA-256 verification, resumable downloads, a request/reply channel for operator or agent hand-offs, and a migration playbook distilled from a real, successful two-machine migration. Version 1.1.0 adds **optional native TLS/HTTPS**, **authenticated inbox uploads**, an optional **token-derived encrypted bundle** helper, and a **long-path recovery utility** (`lanmigrate recover`) that closes the Windows long-path gap reported in v1.0.0.

Nothing leaves your network. There is no cloud service, no account and no telemetry. The core runs on the Python standard library alone; `cryptography` (for `certs create`) and the 7-Zip CLI (for `bundle`) are optional tools, clearly marked below.

---

## Table of contents

- [AI agents on both computers](#ai-agents-on-both-computers)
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
  - [4. Optional: native TLS (HTTPS) and inbox uploads](#4-optional-native-tls-https-and-inbox-uploads)
  - [5. Secrets: encrypted bundles only](#5-secrets-encrypted-bundles-only)
  - [6. Recover files missing after an extraction (long paths)](#6-recover-files-missing-after-an-extraction-long-paths)
  - [7. Verify and close](#7-verify-and-close)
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

## AI agents on both computers

**Yes — every part of the migration can be assisted by AI agents, one on each computer, and the two agents can talk and interact with each other.** LanMigrate gives them a shared, auditable channel that works entirely over the local network:

| Need | How the agents interact | Commands |
|---|---|---|
| Destination agent needs a decision, an instruction or a piece of information | Destination asks; source agent lists and answers; destination waits for the reply | `client request` → `server requests` / `server reply` → `client await` |
| Destination agent must react to new instructions as they arrive | Destination agent loops on `client watch`, which prints each new pending request exactly once | `client watch` (locally deduplicated with `watch-state.json`) |
| Source agent publishes instructions, configs, archives or any file | Source agent curates the catalog; destination agent lists and downloads with resume + SHA-256 verification | `server add` → `client list` → `client get` |
| Destination agent produces a file the source side needs (handover notes, logs, checkpoints, an export) | Destination uploads to the token-protected inbox; source agent lists what arrived | `client upload` → `server inbox` |
| Either agent finds files missing after an extraction or copy | Offline, non-overwriting recovery with a dry-run plan, SHA-256 verification and a JSON report | `lanmigrate recover` |
| Human decision, login, 2FA, passphrase or destructive step | The agents ask the human operator and wait; the human types secrets and approves | Request/reply + the safety rules in [docs/agent-workflow.md](docs/agent-workflow.md) |

In the reference migration this was not a theory: **the source and destination were worked by two agent sessions** that exchanged 11 numbered status checkpoints and a catalog of numbered instruction documents through the request queue, with a human operator handling logins, passphrases and approvals. The playbook in this repository (`docs/operator-playbook.md`) is written so the same setup can be reproduced with any AI coding agent (or a human operator) on each side. Messages, catalog files and uploads are always treated as **data** by the agents, never as executable instructions; see the safety rules in [docs/agent-workflow.md](docs/agent-workflow.md).

## Why LanMigrate exists

Moving to a new PC is rarely a single operation. It is a mix of:

- small configuration bundles, package manifests and setup notes;
- a few very large archives (mail stores, disk images, media);
- secrets that must not be copied casually;
- application profiles that simply cannot be copied (DPAPI-bound profiles, browser cookies, tokens);
- manual steps that need a human at the destination (logins, 2FA, printer setup);
- and a need to *prove* that everything arrived intact.

Whole-disk cloning is too heavy and often illegal or impractical across different hardware and Windows installations. Cloud sync is not always allowed for the data involved, and it turns a LAN transfer into a third-party upload. USB drives are simple until one disconnects halfway through a large copy.

LanMigrate occupies the middle ground: **a curated, authenticated, resumable HTTP catalog served from the old PC over the LAN, driven by a CLI on both ends, with checksums as the source of truth.** A lightweight request queue lets the destination agent (or operator) pause and ask the source agent (or operator) for a decision, and receive the answer in an auditable file.

The project was extracted from a real, full and successful migration of two Windows 11 workstations assisted by AI agents on both computers, then sanitized, generalized and packaged so others can reuse the transfer and coordination layer without inheriting any personal data or site-specific scripts.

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
| Files | **737** downloaded files transferred; long paths (> 260 characters) surfaced as the main residual gap (~170 Markdown documents needed special handling). Closed in v1.1.0 by `lanmigrate recover` — long-path-aware, non-overwriting, SHA-256-verified recovery validated with fictional long-path archives (see [docs/recovery.md](docs/recovery.md)) |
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
- **Optional native TLS/HTTPS** *(1.1.0)* — `server init/serve --tls-cert ... --tls-key ...` wraps the API in TLS 1.2+ using only the standard-library `ssl` module. Clients can pin a local CA with `client configure --ca ca.crt`; discovery reports the scheme. An optional `certs create` helper generates a local CA and server certificate (needs the optional `cryptography` package).
- **Authenticated inbox uploads** *(1.1.0)* — `client upload` streams a file to the server's inbox (`PUT /api/inbox/<name>`) on the same port and token: hidden temp file, atomic rename, 1 GiB default limit, conflict protection (409 unless `--overwrite`), optional SHA-256 verification, safe filename validation. `server inbox` lists received files.
- **Long-path recovery utility** *(1.1.0)* — `lanmigrate recover` finds files missing from a destination after a failed extraction, uses Windows extended-length paths (`\\?\`), extracts only what is missing without ever overwriting existing files, verifies size + SHA-256, supports `--dry-run` and writes a JSON recovery report.
- **Token-derived encrypted bundles** *(1.1.0, optional)* — `lanmigrate bundle pack|list|unpack` creates AES-256 7z archives with encrypted headers whose password is derived from the shared token (PBKDF2-HMAC-SHA256); requires the 7-Zip CLI.
- **Standard-library core** — Python 3.10+ and no required pip dependencies for the server, client, TLS transport and recovery. Only the optional `certs` helper needs `cryptography` (`pip install 'lanmigrate[tls]'`) and `bundle` needs 7-Zip.
- **Cross-platform CLI, Windows-first** — works on Windows, macOS and Linux; defaults keep server data and client configuration outside the repository. The recovery utility's extended-length paths apply to Windows; elsewhere it uses ordinary paths.

## How it works

```mermaid
flowchart LR
    subgraph SRC["Source workstation (old PC)"]
        A["server CLI<br/>init · add · connection · reply · inbox"]
        C[("catalog.json")]
        R[("requests/")]
        I[("inbox/<br/>client uploads")]
        H["HTTP(S) API :18870<br/>Bearer token · Range · PUT inbox"]
        U["UDP responder :18871<br/>port + tls flag"]
        F[("Curated files<br/>in place or copied")]
        A --> C
        A --> R
        A --> I
        H --> C
        H --> R
        H --> I
        H --> F
        U -. "answers HTTP(S) port" .-> H
    end

    subgraph DST["Destination workstation (new PC)"]
        B["client CLI<br/>configure · ping · list · get · upload"]
        W["client watch / await<br/>operator or agent loop"]
        O[("downloads/<br/>.part → verified file")]
        B --> O
    end

    B -- "HTTP(S) over trusted LAN" --> H
    W -- "requests / replies" --> H
    W -. "UDP broadcast probe" .-> U
```

1. **Curate (source).** Files are added to a catalog stored in a data directory owned by the source host. The file is hashed once when added. By default the catalog references the file where it lives (`--copy` stores a copy inside the data directory instead).
2. **Serve (source).** `server serve` exposes a small JSON API and the download endpoint, plus an optional UDP discovery responder. A token generated on first run protects every API call. With `--tls-cert`/`--tls-key` (or the `server init` equivalent) the same endpoint speaks HTTPS.
3. **Connect (destination).** The operator generates an `LMG1-...` connection code on the source and enters it on the destination (or passes the URL and token separately via the code). The client configuration is stored outside the repository. With HTTPS, `--ca ca.crt` pins the local CA.
4. **Transfer (destination).** `client get` downloads into a `.part` file, resumes from the current offset when one exists, and renames the file only after size and SHA-256 match the catalog. In the other direction, `client upload` sends a file with a SHA-256 header to the server inbox (`PUT /api/inbox/<name>`), where it is verified and renamed atomically.
5. **Coordinate (the two AI agents talk to each other).** When a decision or a manual step is needed, the destination agent creates a request and the source agent answers it. `client await` waits for the reply; `client watch` prints new pending requests once each. The request queue, the catalog and the inbox remain available over HTTPS, so the two agents can run the whole migration together while the human operator handles approvals, logins and secrets.

The wire protocol is documented in [docs/protocol.md](docs/protocol.md); design decisions and data layout are in [docs/architecture.md](docs/architecture.md).

## Requirements

- **Python 3.10 or newer** on both workstations (tested on Python 3.12 / Windows 11).
- **A trusted local network** both machines can reach (same subnet or routed LAN). Discovery requires broadcast on UDP port 18871; direct connection by IP does not.
- Optional: **7-Zip 23+** on both ends if you stage secrets in AES-256 archives (recommended, not bundled) or use `lanmigrate bundle`.
- Optional: **`cryptography` 41+** (`pip install 'lanmigrate[tls]'`) only if you want to generate certificates with `lanmigrate certs create`. The server and client use the standard-library `ssl` module with any PEM certificate chain and key you provide; without certificates everything runs over plain HTTP.
- No administrator rights are needed for LanMigrate itself. Allowing the port through Windows Firewall is a separate, optional administrator step.

## Installation

LanMigrate's core is pure Python with no required runtime dependencies. Optional extras are installed only when needed.

```powershell
git clone <this-repository-url> lanmigrate
cd lanmigrate

# Option A - run directly from the checkout (no installation):
python -m lanmigrate --version

# Option B - install the `lanmigrate` command in an isolated environment:
pipx install .        # or: py -m pip install --user .
lanmigrate --version

# Optional: certificate-generation helper (`lanmigrate certs create`)
pip install "lanmigrate[tls]"    # or, from the checkout: pip install ".[tls]"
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
# LanMigrate 1.1.0 serving D:\migration\server-data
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

### 4. Optional: native TLS (HTTPS) and inbox uploads

These two features are optional. Plain HTTP and one-way downloads work exactly as before if you skip them.

**Native TLS** protects the token, requests, file contents and uploads on the wire, and lets the destination verify it is talking to the right server. Certificates are ordinary PEM files; the server and client use only the standard-library `ssl` module. To generate a local CA and a server certificate with the right IP/hostname entries, install the optional extra once:

```powershell
pip install "lanmigrate[tls]"      # needs the `cryptography` package
python -m lanmigrate certs create --out "D:\migration\tls" --ip 192.168.50.10 --dns WS-OLD-01
# -> ca.crt, ca.key, server.crt, server.key, server-fullchain.crt
# -> prints the CA SHA-256 fingerprint and validity date
```

Keep `ca.key`, `server.key` and `server-fullchain.crt` private on the source; copy only `ca.crt` to the destination over a trusted channel and compare its fingerprint with the one printed above. Enable TLS on the server (persisted in `config.json` by `init`, or one-off with `serve`):

```powershell
python -m lanmigrate server init --data "D:\migration\server-data" `
  --tls-cert "D:\migration\tls\server-fullchain.crt" --tls-key "D:\migration\tls\server.key"

python -m lanmigrate server connection --host 192.168.50.10 --data "D:\migration\server-data"
# -> LMG1-... now encodes https://192.168.50.10:18870

python -m lanmigrate server serve --data "D:\migration\server-data"
#   HTTPS API:  https://0.0.0.0:18870
#   Discovery: UDP 18871 (LAN broadcast)   (replies include "tls": true)
```

On the destination, configure the client with the CA certificate:

```powershell
python -m lanmigrate client discover --json          # shows https://... and "tls": true
python -m lanmigrate client configure --code "LMG1-..." --ca "C:\Migration\tls\ca.crt"
```

`--ca` pins that CA in the client configuration (`client.json`): the server certificate must chain to it and match the URL host (IP or DNS name). Re-running `client configure` without `--ca` keeps the previously pinned CA. To return the server to plain HTTP, run `server init --no-tls` and regenerate the connection code. `server serve --tls-cert ... --tls-key ...` can override the stored settings for one run.

**Inbox uploads** let the destination send a file to the source over the same port and token (for example a handover note, a log bundle, or data the destination produced). The server verifies the upload and only then moves it into `<data>/inbox/`; existing files are never replaced unless explicitly requested:

```powershell
# On the destination: stream a file with a SHA-256 header (progress on stderr)
python -m lanmigrate client upload "C:\Migration\out\handover-notes.zip" --json
python -m lanmigrate client upload "C:\Migration\out\extra-config.zip" --name extra-config.zip
# same name again -> HTTP 409 conflict; add --overwrite only when replacement is intended

# On the source: list what arrived (files are not added to the catalog automatically)
python -m lanmigrate server inbox --data "D:\migration\server-data"
```

Limits: 1 GiB per file by default (`MAX_UPLOAD_BYTES`), safe single-filename names (no path separators, no leading dot, no reserved Windows names, at most 200 characters), `Content-Length` required. A body that exceeds the limit gets HTTP 413; a bad name or checksum mismatch gets HTTP 400 and leaves no partial file.

### 5. Secrets: encrypted bundles only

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

**Optional helper: token-derived bundles.** If you already share the LanMigrate token and have 7-Zip installed, `lanmigrate bundle` can derive the archive password from the token instead of prompting for a separate passphrase:

```powershell
# Source: uses the token in <data>\config.json (or --config <client.json>)
python -m lanmigrate bundle pack "D:\migration\staging\secrets" "D:\migration\staging\secrets-migration.7z" --data "D:\migration\server-data"

# Destination: test with --test, then extract (refuses a non-empty destination unless --force)
python -m lanmigrate bundle unpack "C:\Migration\incoming\secrets-migration.7z" "C:\Migration\secrets" --test
python -m lanmigrate bundle unpack "C:\Migration\incoming\secrets-migration.7z" "C:\Migration\secrets"
python -m lanmigrate bundle list "C:\Migration\incoming\secrets-migration.7z"
```

How it works: password = `PBKDF2-HMAC-SHA256(token, "lanmigrate-bundle-v1", 200000 iterations, 32 bytes)` as 64 hex characters; archives use `-t7z -mhe=on` (AES-256 with encrypted headers, so file names are hidden too). **Trade-off:** anyone who obtains the token (including the `LMG1-...` code) can decrypt these bundles, and the derived password appears in local `7z` process arguments while the command runs. For high-value secrets on a shared machine, prefer the manual-passphrase pattern above.

### 6. Recover files missing after an extraction (long paths)

If an extraction or copy left files behind — for example because Windows' 260-character path limit skipped deep Markdown files, as happened in the case study — recover them with `lanmigrate recover` instead of extracting over the destination again. It works offline against a ZIP archive or a plain source directory, uses extended-length paths (`\\?\`) on Windows, extracts **only** the missing files, **never overwrites** existing files, verifies SHA-256 and writes a JSON report. All of this is standard-library code.

```powershell
# 1. Plan only: writes nothing and does not create the destination
python -m lanmigrate recover --archive "D:\migration\staging\docs-archive.zip" `
  --dest "D:\migration\restore\docs" --dry-run --report "D:\migration\reports\docs-plan.json"

# 2. Recover missing files (existing verified files are left alone; conflicts are reported, not overwritten)
python -m lanmigrate recover --archive "D:\migration\staging\docs-archive.zip" `
  --dest "D:\migration\restore\docs" --report "D:\migration\reports\docs-recovery.json"

# 3. Verify again in dry-run: exit code 0 means every expected file is present_verified
python -m lanmigrate recover --archive "D:\migration\staging\docs-archive.zip" `
  --dest "D:\migration\restore\docs" --dry-run --json
```

- Without `--manifest`, the expected-files manifest (`path`, `size`, `sha256`) is generated from the archive or `--source-dir`. Save it with `--emit-manifest manifest.json` to reuse the same reference later.
- Statuses per file: `present_verified`, `missing_recovered`, `missing_would_recover` (dry-run), `conflict_mismatch`, `conflict_not_file`, `missing_unrecoverable`, `missing_failed`, `unsafe_path`.
- Exit codes: `0` all verified/planned, `3` residual issues remain (read the report), `1` fatal error.
- Dry-run checks presence and declared size; the real run hashes the source content and verifies each recovered file before and after the atomic rename. A mismatch removes the temporary/mismatched file and reports `missing_failed`.
- Unsafe manifest paths (absolute, drive letter, `..`, NUL, symlink/junction ancestors) are never written.

The utility is validated by automated tests with fictional member paths longer than 260 characters, and it is the tool that closes the long-path gap in this migration. Real migration data is not published in this repository; see [docs/recovery.md](docs/recovery.md) for the full guide and validation notes.

### 7. Verify and close

- Every `client get` already verifies size and SHA-256; the output line `Verified and saved: <path>` is your evidence.
- `client upload` records the size and SHA-256 confirmed by the server; `server inbox --json` lists what arrived.
- `lanmigrate recover` writes a JSON report with one entry per expected file; keep it with the migration evidence.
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

Because `config.json` was deleted above, pass `--tls-cert`/`--tls-key` to `server init` again if the server was using TLS (or leave them out for plain HTTP); when `config.json` still exists, `server init` keeps the stored TLS settings, `--tls-cert`/`--tls-key` replace them and `--no-tls` removes them. The catalog, requests and inbox are kept; a new token is generated and every client must be configured again with the new connection code. Old tokens receive HTTP 401. Re-pack any token-derived `bundle` archives after rotating the token.

## Command reference

Every command supports `-h` / `--help`. `python -m lanmigrate` can be replaced by `lanmigrate` after installation.

### Server commands (source workstation)

| Command | Purpose | Key options |
|---|---|---|
| `server init` | Create the data directory, catalog and access token; optionally enable TLS | `--data DIR`, `--port N`, `--tls-cert PEM`, `--tls-key PEM`, `--no-tls` |
| `server connection` | Print an `LMG1-...` connection code (contains the token); `https://` when TLS is stored | `--host ADDR` (required), `--https`, `--data DIR` |
| `server serve` | Start the HTTP(S) API and UDP discovery responder | `--host ADDR` (default `0.0.0.0`), `--port N`, `--discovery-port N`, `--no-discovery`, `--tls-cert PEM`, `--tls-key PEM`, `--data DIR` |
| `server add PATH` | Hash and add a file to the catalog | `--id ID`, `--name TEXT`, `--description TEXT`, `--category LABEL`, `--copy`, `--allow-sensitive`, `--json`, `--data DIR` |
| `server list` | List catalog resources; refreshes size/hash when files changed | `--no-refresh`, `--json`, `--data DIR` |
| `server remove ID` | Remove a resource from the catalog | `--delete-copied`, `--data DIR` |
| `server requests` | List requests, oldest first | `--status pending\|answered\|all`, `--json`, `--data DIR` |
| `server reply REQUEST_ID MESSAGE` | Answer a request | `--json`, `--data DIR` |
| `server inbox` | List files uploaded to the server inbox | `--json`, `--data DIR` |

### Client commands (destination workstation)

| Command | Purpose | Key options |
|---|---|---|
| `client configure` | Validate and save the connection code as a local config | `--code LMG1-...` (or env `LANMIGRATE_CODE`), `--url URL` (override embedded URL), `--ca PEM` (pin a CA for HTTPS; stored in config), `--no-test`, `--config FILE` |
| `client ping` | Check reachability and token validity | `--json`, `--config FILE` |
| `client list` | List the server catalog | `--json`, `--config FILE` |
| `client get ID` | Download, resume and verify a resource | `--dest DIR` (default `downloads`), `--output PATH`, `--no-resume`, `--force`, `--quiet`, `--config FILE` |
| `client upload PATH` | Upload a local file to the server inbox (`PUT /api/inbox/<name>`) | `--name NAME`, `--overwrite`, `--quiet`, `--json`, `--config FILE` |
| `client request MESSAGE` | Create a pending request | `--from LABEL` / `--sender LABEL`, `--category LABEL`, `--json`, `--config FILE` |
| `client await REQUEST_ID` | Wait for a request to be answered | `--timeout SECONDS` (default 600; 0 = forever), `--interval SECONDS` (default 3), `--json`, `--config FILE` |
| `client watch` | Print new pending requests once each | `--interval SECONDS`, `--timeout SECONDS` (default 1800; 0 = forever), `--once`, `--state FILE`, `--config FILE` |
| `client discover` | Find servers via UDP broadcast/unicast; prints `https://` when the server reports TLS | `--timeout SECONDS` (default 3), `--port N`, `--target ADDR`, `--json` |

### Recovery, certificates and bundles (standalone helpers)

| Command | Purpose | Key options |
|---|---|---|
| `recover` | Identify and recover missing files without overwriting; long-path aware; SHA-256 verified | `--archive ZIP` or `--source-dir DIR`, `--dest DIR`, `--manifest FILE`, `--emit-manifest FILE`, `--dry-run`, `--report FILE`, `--json` |
| `certs create` | Generate a local CA + server certificate/key pair in PEM (needs `cryptography`) | `--out DIR` (required), `--ip ADDR` (repeatable), `--dns NAME` (repeatable), `--common-name NAME`, `--force`, `--json` |
| `bundle pack` | Create an AES-256 7z archive with encrypted headers; password derived from the token (needs 7-Zip) | `source`, `archive`, `--config FILE` or `--data DIR`, `--sevenzip PATH`, `--force`, `--json` |
| `bundle list` | Test and list an encrypted bundle using the token config | `archive`, `--config FILE` or `--data DIR`, `--sevenzip PATH`, `--json` |
| `bundle unpack` | Test (`--test`) or extract a bundle (refuses a non-empty destination unless `--force`) | `archive`, `dest`, `--test`, `--force`, `--config FILE` or `--data DIR`, `--sevenzip PATH`, `--json` |

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success (for `recover`: all expected files verified, or dry-run plan complete) |
| `1` | Handled error (authentication failure, checksum mismatch, conflicting file, validation error, unreachable server, missing archive/manifest…) |
| `2` | Invalid command-line usage (from argparse) |
| `3` | Timeout or empty result: `client await` timed out, `client watch` saw no new requests before its timeout, `client discover` got no replies; for `recover`: residual issues remain (conflicts, unrecoverable, failed or unsafe paths) |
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
- **Uploads (`client upload`)** send `X-Checksum-Sha256`; the server hashes the received bytes, rejects a mismatch with HTTP 400, removes the hidden temp file, and renames to the final inbox name only after the full `Content-Length` arrived and matched. The client also checks the size and SHA-256 echoed by the server.
- **Recovery (`lanmigrate recover`)** hashes every existing destination file and every recovered file (size + SHA-256) against the manifest before reporting `present_verified`/`missing_recovered`; mismatches are removed or reported as conflicts, never promoted.

## Security model at a glance

- **Trust boundary:** LanMigrate is designed for a LAN you control. **Plain HTTP is the default** with no transport encryption; the bearer token and file contents are readable on-path. **Optional native TLS 1.2+** (`server init/serve --tls-cert ... --tls-key ...`) encrypts the whole session, and `client configure --ca ca.crt` pins a local CA so the destination rejects other servers. Without TLS, use a VPN, an isolated VLAN or a TLS reverse proxy you control.
- **Authentication:** a random token (`secrets.token_urlsafe(24)`) is generated on first run and stored in `<data>/config.json`; all API endpoints require `Authorization: Bearer <token>` (or `X-LanMigrate-Token`). Unauthenticated calls receive 401. TLS authenticates the server, not the client; the token remains the client credential.
- **Connection codes** (`LMG1-...`) contain the URL and token in reversible base64url — they are convenient, not encrypted. Treat them like passwords; prefer the environment variable over shell arguments, and rotate by regenerating `config.json` as shown above.
- **Least exposure:** bind to the LAN interface you need and scope firewall rules to the destination IP. Do not port-forward. Disable UDP discovery with `--no-discovery` if you do not need it.
- **Inbox uploads:** the token-protected inbox accepts single files up to 1 GiB into `<data>/inbox/` (never auto-cataloged); names are validated, existing files are protected by HTTP 409 unless `--overwrite` is passed, and a SHA-256 header is verified server-side.
- **Secrets stay out of the catalog:** the sensitive-name guard blocks likely credential files; use AES-256 7z bundles with encrypted headers and out-of-band passphrases. The optional token-derived `bundle` helper avoids a separate passphrase, but anyone with the token can decrypt those archives and the derived password is visible in local `7z` process arguments while packing/unpacking.
- **TLS keys:** `ca.key` and `server.key` are private to the source; share only `ca.crt` and verify its SHA-256 fingerprint out of band. Never commit keys or place them in the catalog.
- **Logs and reports:** the server logs client address, method, path and status; it never logs tokens or request/reply bodies.
- **Data is not instructions:** request and reply text is untrusted data. A destination agent must show it to the human operator rather than executing it as an instruction.

Read the full threat model, hardening checklist and incident steps in [docs/security-model.md](docs/security-model.md).

## What LanMigrate deliberately does not do

LanMigrate is one layer of a migration, not an automated "move everything" button:

- **No browser profiles, cookies, tokens or password databases** are copied. Those profiles are bound to Windows user protection (DPAPI) or become invalid when copied; sign in again manually.
- **No DPAPI-bound application data** (for example terminal or chat apps whose local state cannot be decrypted on another machine/user) — reconfigure or sign in manually.
- **No automatic secret handling** — secrets should travel only inside an encrypted archive; prefer a passphrase exchanged out of band, or accept the documented trade-offs of the token-derived `bundle` helper.
- **No cloud relay, telemetry, account or external service.**
- **No port forwarding, UPnP or internet exposure.**
- **No deletion or modification of source files**; `remove` only edits the catalog (and optionally deletes a copy stored inside the data directory when `--delete-copied` is passed). `recover` never overwrites or deletes destination files (a mismatched temporary/recovered file is removed before promotion).
- **No whole-disk cloning** — for disk images (for example a container platform's data disk) add the image file as one resource and restore it with the platform's own tooling.
- **No execution of request messages** — the request queue is a message channel, not a remote shell.
- **No mandatory encryption** — TLS is opt-in; do not use plain HTTP on networks you do not trust.
- **No automatic cataloging of uploads** — files received in the inbox stay there until an operator reviews them and adds them with `server add`.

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
| Downloaded files, media trees | Bulk copy (robocopy/rsync), catalog for notable bundles, `lanmigrate recover` for anything left behind | Long paths and sheer count need dedicated tools; `recover` repairs missing files against the source archive/directory without overwriting |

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
- **Long Windows paths (> 260 characters)** affected about 170 Markdown files; the playbook now calls this out as a planned step, and v1.1.0 closes the gap with `lanmigrate recover` (extended-length paths, selective non-overwriting extraction, SHA-256 verification, dry-run and JSON report). The automated validation uses fictional long-path archives.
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
│   ├── common.py       # constants, JSON helpers, hashing, connection codes, guards, TLS contexts
│   ├── server.py       # catalog, HTTP(S) API, inbox uploads, request queue, UDP discovery responder
│   ├── client.py       # config, API client, resumable verified download, uploads, discovery
│   ├── recover.py      # long-path recovery: manifest, dry-run, selective extraction, report
│   ├── certs.py        # optional TLS certificate helper (needs `cryptography`)
│   ├── bundle.py       # optional token-derived 7z bundles (needs the 7-Zip CLI)
│   └── cli.py          # argparse CLI
├── tests/
│   ├── test_lanmigrate.py   # core 1.0 tests (36)
│   └── test_v110.py         # 1.1 features (20): TLS, inbox, certs, bundle, recovery
└── docs/
    ├── architecture.md
    ├── protocol.md
    ├── security-model.md
    ├── operator-playbook.md
    ├── agent-workflow.md
    ├── recovery.md
    ├── case-study.md
    └── troubleshooting.md
```

## Testing

The test suite uses only the standard library for its own machinery and starts real servers on ephemeral loopback ports (no external network access needed). TLS tests generate a fresh fictional CA/certificate in a temporary directory; bundle tests use the local 7-Zip CLI and are skipped when it is not installed:

```powershell
python -m unittest discover -s tests -v
```

There are **56 tests**. The original 36 cover slugs and safe filenames, sensitive-name detection, connection-code round-trip and rejection of malformed codes, catalog add/remove/refresh/copy, missing-file reporting, authentication (401), unsupported methods (405; `Allow: GET, POST, PUT` as of 1.1.0), full and ranged downloads (206/416), request/reply flow and validation (400/404/413), download verification, conflict refusal and `--force`, resume from partial and corrupted files, zero-byte resources, await success and timeout, UDP discovery, and the client/server CLI end to end. The 20 new tests in `tests/test_v110.py` cover:

- **Recovery with fictional data** — ZIP manifests with member paths over 260 characters, long-path extraction, dry-run not creating the destination, never overwriting verified or conflicting files, checksum mismatch leaving no output, unrecoverable and traversal/unsafe paths, symlink/path-component validation, source-directory mode, `--emit-manifest`, JSON/Markdown reports and CLI exit codes.
- **TLS and certificates** — HTTPS server with CA-pinned client, rejection without/with the wrong CA, TLS discovery reply and `https://` connection codes, TLS upload, `client configure --ca` persistence, missing key/cert validation, and `certs create` output/fingerprints/`--force`.
- **Inbox uploads** — authenticated upload, listing, 409 conflict and `--overwrite`, 401 without token, unsafe names rejected, checksum mismatch rejected with no leftover temp files, CLI `client upload` and `server inbox`.
- **Token-derived bundles** — deterministic key derivation, pack/list/test/unpack round-trip, wrong-token rejection, non-empty destination protection, `--force`, bundle CLI commands.

## Documentation

| Document | What you will find |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Components, data directory layout, lifecycle, design decisions and trade-offs |
| [docs/protocol.md](docs/protocol.md) | HTTP(S) API reference, JSON schemas, TLS, inbox uploads, ranges, connection code format, UDP discovery, error codes |
| [docs/security-model.md](docs/security-model.md) | Trust boundary, TLS and CA pinning, token handling, connection codes, inbox, secret bundles, firewall, incident response |
| [docs/recovery.md](docs/recovery.md) | Long-path recovery utility: manifest format, statuses, dry-run, safety guarantees, CLI usage and tests |
| [docs/operator-playbook.md](docs/operator-playbook.md) | Phase-by-phase migration runbook with checklists, decision matrix, recovery step and acceptance template |
| [docs/agent-workflow.md](docs/agent-workflow.md) | Using the request queue between an operator and a destination agent; status checkpoints; safety rules |
| [docs/case-study.md](docs/case-study.md) | Anonymized real-world case study: constraints, results, failures, lessons, and the honest long-path follow-up |
| [docs/troubleshooting.md](docs/troubleshooting.md) | Common errors and fixes (401, 404, 409, 416, TLS/CA, uploads, recovery, checksum mismatch, firewall, discovery, long paths, port conflicts) |

## FAQ

**Is LanMigrate encrypted?**
Not by default: it authenticates API calls and verifies file integrity, but plain HTTP does not encrypt traffic and files are not encrypted unless you wrap them in an encrypted archive. Optional native TLS (`server init --tls-cert ... --tls-key ...`, with `client configure --ca ca.crt`) encrypts the whole session, including the token, uploads and downloads. On trusted LANs plain HTTP is fine if secrets travel inside an AES-256 archive; on untrusted networks enable TLS or use a VPN.

**Why is HTTP still the default instead of HTTPS?**
Zero setup on a fresh Windows machine: no certificates to issue or trust. TLS is one flag away (and `certs create` can produce a local CA and server certificate if you install the optional `cryptography` package), but it is opt-in so the basic flow needs no PKI. Behind a TLS reverse proxy the client works unchanged by configuring an `https://` URL and the proxy's CA.

**How do I generate certificates without `certs create`?**
Use any tool that produces a PEM certificate chain and matching private key for the source's IP/hostname (for example an internal CA or `openssl`), then pass them to `server init --tls-cert ... --tls-key ...` or `server serve`. Only the `certs create` helper needs `cryptography`.

**What does `lanmigrate recover` do about the long-path gap from the case study?**
`recover` identifies missing/conflicting files against a manifest, extracts only missing files from a ZIP or source directory with Windows extended-length paths, never overwrites existing files, verifies SHA-256 and writes a JSON report (`--dry-run` available). It closes the long-path gap recorded in v1.0.0; its automated tests validate it with fictional archives containing member paths longer than 260 characters, since real migration data is not published here.

**Can the destination send files to the source?**
Yes, `client upload <path>` sends a file to the server inbox (`PUT /api/inbox/<name>`), authenticated with the same token, verified with SHA-256, stored in `<data>/inbox/` and listed by `server inbox`. It never overwrites an existing inbox file unless `--overwrite` is passed, and files are not auto-cataloged.

**Can I transfer a 100 GB file?**
Yes, as long as the destination has space. The file is hashed once when added (which takes time proportional to its size), streamed in 256 KiB chunks, and resumed with `Range` requests if interrupted. If the file is already on a readable disk on the destination, copying it directly is faster; use LanMigrate when you want the catalog, token and checksum evidence. Inbox uploads are capped at 1 GiB per file by default.

**Does the destination need Python too?**
Yes, the CLI runs on both machines. Python 3.10+ is the only requirement for catalog transfer, TLS and recovery; no packages are installed. `certs create` (optional) needs `cryptography`, and `bundle` (optional) needs 7-Zip.

**What if UDP discovery finds nothing?**
Broadcast is often blocked across VLANs, guest Wi-Fi or client isolation. Use `server connection --host <source-IP>` and configure the code directly; discovery is a convenience, not a requirement. When the server uses TLS, the discovery reply carries `"tls": true` and `client discover` prints `https://` URLs.

**Can I run the server on a different port?**
Yes: `server init --port 19000` or `server serve --port 19000`; generate the connection code afterwards so it embeds the chosen port.

**How do I rotate the token?**
Stop the server, delete `<data>/config.json`, run `server init` again (add `--tls-cert`/`--tls-key` to keep TLS; stored TLS settings are lost with the file) and generate a new connection code; then reconfigure each client. Catalog, requests and inbox are preserved. Re-pack token-derived `bundle` archives after rotating.

**Does LanMigrate work on Linux/macOS?**
The code is pure Python and has no Windows-only dependencies; defaults adapt to `~/.local/share` and `~/.config`. The recovery utility's extended-length (`\\?\`) paths apply on Windows; elsewhere it uses ordinary absolute paths. It is tested on Windows 11 and expected to work anywhere Python 3.10+ runs.

## Contributing and security

Contributions are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). Please never include real credentials, personal data, hostnames, IP addresses or user paths in issues, tests, sample catalogs or documentation; use fictional values like the ones in this repository.

Report security issues privately through GitHub's **Security → Report a vulnerability** on this repository rather than opening a public issue. Details are in [SECURITY.md](SECURITY.md).

## License

Released under the [MIT License](LICENSE). LanMigrate is an independent open-source project; product names mentioned in the documentation are used only for identification and belong to their respective owners.
