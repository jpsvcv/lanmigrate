# Architecture

This document explains how LanMigrate is put together, why it is built this way, and where its limits are. For the wire-level details see [protocol.md](protocol.md); for the threat model see [security-model.md](security-model.md).

## Design goals

| Goal | How LanMigrate meets it |
|---|---|
| **Offline and self-contained** | Only the Python standard library; HTTP server, client, discovery responder and request queue live in one package. No cloud, no telemetry, no external service. |
| **Curated, not mirrored** | Only files explicitly added with `server add` exist on the wire. The catalog hides local paths and exposes only metadata. |
| **Provable transfers** | Every resource carries size and SHA-256. The client verifies before promoting `.part` to the final file. |
| **Survives interruption** | Downloads are range-resumable; metadata and requests are written atomically. |
| **Low friction on a fresh PC** | `python -m lanmigrate` runs from the checkout; a single `LMG1-...` code configures the destination; UDP discovery removes manual URL lookup when broadcast works. |
| **Safe defaults** | Token on every API call, credential-like filenames refused unless overridden, secrets expected inside AES-256 archives, no deletion of source files. |
| **Human in the loop** | Request/reply queue for decisions and manual steps; the tool never executes messages. |

## Non-goals

- Whole-disk cloning or bare-metal imaging.
- Copying browser profiles, cookies, OS credential stores or DPAPI-bound application state.
- Encrypting traffic (use a VPN/TLS reverse proxy if the LAN is not trusted) or encrypting files (use 7-Zip AES-256 for bundles).
- Remote shell / remote execution.
- Internet exposure, NAT traversal, relay servers or multi-user access control.

## Components

```mermaid
flowchart TB
    subgraph SRC["Source workstation"]
        direction TB
        SCLI["CLI: server init / add / list / remove / connection / requests / reply / serve"]
        CAT["catalog.json<br/>list of entries with id, name, filename,<br/>category, size, sha256, mtime_ns, path|stored"]
        REQ["requests/req-*.json<br/>one file per request"]
        FILES["files/ (only with --copy)<br/>stored copies of resources"]
        ORIG["Original files referenced in place"]
        HTTP["LanMigrateServer<br/>ThreadingHTTPServer + _Handler"]
        DISC["DiscoveryResponder<br/>UDP thread"]
        SCLI --> CAT
        SCLI --> REQ
        HTTP --> CAT
        HTTP --> REQ
        HTTP --> ORIG
        HTTP --> FILES
        DISC -. "advertises HTTP port" .-> HTTP
    end
    subgraph DST["Destination workstation"]
        direction TB
        CCLI["CLI: client configure / ping / list / get / request / await / watch / discover"]
        CFG["client.json<br/>(url, token)"]
        STATE["watch-state.json<br/>(seen request ids)"]
        PART[".part files → downloads/"]
        CCLI --> CFG
        CCLI --> STATE
        CCLI --> PART
    end
    CCLI -- "HTTP (Bearer token)" --> HTTP
    CCLI -. "UDP broadcast" .-> DISC
```

### Source side (`lanmigrate/server.py`)

- **Catalog store** — `catalog.json` in the data directory. Entries are plain dictionaries; local paths (`path` or `stored`) are internal and never returned by the API.
- **Request store** — one JSON file per request under `requests/`. The filename is the request ID (validated against `^req-\d{8}-\d{6}-[0-9a-f]{4}$`).
- **HTTP API** — `LanMigrateServer` (a `ThreadingHTTPServer`) with a single `_Handler`. Routing is explicit and small: ping, catalog, download, request list/create/get/reply.
- **Discovery responder** — a daemon thread that listens on UDP 18871 (configurable), answers `LANMIGRATE-DISCOVER-V1` with the HTTP port and never exposes file data.
- **Logging** — `<data>/log/server.log`, one line per HTTP request (client address, method path status) plus server lifecycle and unexpected errors (traceback appended to the log, generic 500 to the client).

### Destination side (`lanmigrate/client.py`)

- **Configuration** — `client.json` with `url`, `token`, `saved_at`, written atomically with best-effort `0600` permissions. Default location is outside the repository and can be redirected with `--config` or `LANMIGRATE_CLIENT_CONFIG`.
- **API client** — `ApiClient`, a thin `urllib.request` wrapper that adds the bearer token, parses JSON responses and converts HTTP/transport errors into `ApiError` with the status code and server message.
- **Download engine** — `download_resource` handles metadata, destination conflict checks, `.part` files, `Range` requests, verification and atomic replacement.
- **Request helpers** — `await_request` polls a request until answered or until timeout; `watch` (in the CLI) polls pending requests and remembers seen IDs in `watch-state.json`.
- **Discovery** — `discover_servers` sends a UDP broadcast (or unicast) probe and collects replies for the timeout period.

### Shared (`lanmigrate/common.py`)

Constants (service name, version, ports, limits), atomic JSON read/write, SHA-256 hashing, slug/filename sanitisation, sensitive-name detection, URL validation and `LMG1-` connection-code encoding/decoding. Both server and client depend only on this module and the standard library.

## Data directory layout (source)

```text
<data>/
├── config.json          # token, port, service, version, created_at
├── catalog.json         # list of catalog entries
├── files/               # only used by resources added with --copy
│   └── <id>__<filename>
├── requests/            # one JSON file per request
│   └── req-20260115-143012-7f3a.json
└── log/
    └── server.log
```

`config.json` (internal, never served):

```json
{
  "token": "<random url-safe secret>",
  "created_at": "2026-01-15T09:00:00+00:00",
  "port": 18870,
  "service": "lanmigrate",
  "version": "1.0.0"
}
```

`catalog.json` entries (internal):

```json
{
  "id": "app-config",
  "name": "app-config",
  "filename": "app-config.zip",
  "description": "Editor and shell settings",
  "category": "config",
  "added_at": "2026-01-15T09:02:11+00:00",
  "sha256": "64-hex-characters",
  "size": 1468006,
  "mtime_ns": 1768467731000000000,
  "available": true,
  "path": "D:\\migration\\staging\\app-config.zip"
}
```

Resources added with `--copy` carry `"stored": "<id>__<filename>"` instead of `"path"` and live under `<data>/files/`.

A request file (internal and returned by the API):

```json
{
  "id": "req-20260115-143012-7f3a",
  "created_at": "2026-01-15T14:30:12+00:00",
  "updated_at": "2026-01-15T14:32:45+00:00",
  "status": "answered",
  "sender": "agent-dest",
  "category": "agent",
  "message": "Driver bundle is downloaded and verified. Should the print queue be recreated before the reboot?",
  "reply": "Yes: recreate the queue from 'Queue settings.txt', then reboot.",
  "answered_at": "2026-01-15T14:32:45+00:00"
}
```

## Key flows

### Publish (source)

```mermaid
sequenceDiagram
    participant Op as Operator (source)
    participant CLI as server add
    participant FS as File on disk
    participant Cat as catalog.json
    Op->>CLI: server add PATH [--copy] [--id ID]
    CLI->>FS: exists? sensitive name? (guard)
    CLI->>Cat: load + validate ID uniqueness
    alt --copy
        CLI->>FS: copy2 into <data>/files/<id>__<name>
    end
    CLI->>FS: SHA-256 + size + mtime_ns
    CLI->>Cat: atomic write (temp + os.replace)
    CLI-->>Op: id, size, sha256, available
```

### Download with resume and verification (destination)

```mermaid
sequenceDiagram
    participant Cl as client get ID
    participant Srv as HTTP API
    participant Disk as destination bytes
    Cl->>Srv: GET /api/catalog/ID
    Srv-->>Cl: size, sha256, filename, available
    alt final file exists with matching size + SHA-256
        Cl-->>Cl: no-op (already verified)
    else final file exists with different content (no --force)
        Cl-->>Cl: error, refuse to overwrite
    else partial .part exists
        Cl->>Srv: GET /api/catalog/ID/download (Range: bytes=offset-)
        Srv-->>Cl: 206 Partial Content + Content-Range
        Cl->>Disk: append chunks to .part
    else fresh download
        Cl->>Srv: GET /api/catalog/ID/download
        Srv-->>Cl: 200 OK + body (256 KiB chunks)
        Cl->>Disk: write .part
    end
    Cl->>Disk: size == expected? SHA-256(.part) == expected?
    alt verified
        Cl->>Disk: os.replace(.part, final)
    else mismatch
        Cl->>Disk: delete .part, exit 1
    end
```

### Request / reply

```mermaid
sequenceDiagram
    participant Dst as Destination (operator or agent)
    participant Srv as Source request store
    participant Src as Source operator or agent
    Dst->>Srv: POST /api/requests {message, from, category}
    Srv-->>Dst: 201 {request: pending, id}
    Src->>Srv: server requests --status pending (or POST reply)
    Src->>Srv: server reply ID "answer"
    Srv-->>Dst: GET /api/requests/ID → answered + reply
    Note over Dst,Src: await waits for status=answered; watch prints new pending requests
```

## Catalog lifecycle

- **Available** — file exists on disk; `available: true`; `size`, `sha256`, `mtime_ns` reflect the file.
- **Changed on disk** — on the next refresh (`list`, catalog API call, metadata lookup, download), size or `mtime_ns` differs, so the server recomputes the hash and updates the entry. The destination's checksum check catches any stale download.
- **Missing** — entry remains in the catalog with `available: false` and `error: "file missing on source host"`. The API still lists the entry; downloads return 404. Re-creating the file at the same path makes it available again after the next refresh.
- **Removed** — `server remove ID` deletes the catalog entry; with `--delete-copied` it also removes a copy stored under `<data>/files/`. Original files referenced by `path` are never touched.

**Refresh cost.** `server add` always hashes the file. Later refreshes only hash when the file's size or modification time changed, so immutable large files cost one `stat` per listing. The catalog is still linear in the number of resources: for multi-gigabyte transfers, remove resources from the catalog once they are verified on the destination, or use `server list --no-refresh` for a metadata-only view. This is exactly what was done in the case study, where listings were kept around 0.1 s by trimming large finished resources.

## Request lifecycle

```text
            new_request / POST /api/requests
                         │
                         ▼
                    ┌─────────┐   reply_request / POST .../reply
                    │ pending │ ───────────────────────────────► ┌──────────┐
                    └─────────┘                                  │ answered │
                         │                                       └──────────┘
                         │ ID never reused; files accumulate         │ reply kept
                         ▼                                           ▼
                  await polls until answered           requests stay on disk for audit
```

- IDs embed a local timestamp (`req-YYYYMMDD-HHMMSS-`) plus 4 random hex characters and are regenerated on collision.
- Sending a second reply overwrites the reply and refreshes `answered_at`/`updated_at`.
- There is no delete/close command in 1.0; the `requests/` directory is an audit log. Operators can archive or remove old request files when the server is stopped.
- The destination `watch` command keeps a local list of seen IDs (last 500) in `watch-state.json`, so restarting a watcher does not replay old pending requests. Delete that file (or pass `--state`) to start fresh.

## Concurrency and durability

- **Locks:** `_catalog_lock` (re-entrant) serialises catalog reads, refreshes and writes; `_requests_lock` serialises request creation and replies; `_log_lock` serialises log appends. Hashing happens while the catalog lock is held, so a long hash blocks other catalog operations — acceptable for a single-operator tool and documented in [troubleshooting.md](troubleshooting.md).
- **Atomic writes:** JSON files are written to a temporary file in the same directory and moved into place with `os.replace`, so readers never see a partially written document.
- **Threaded HTTP:** every connection is handled in its own thread (`ThreadingHTTPServer`, daemon threads). Streaming writes check for client disconnects and simply close the connection.
- **Single writer assumption:** run one server process per data directory. The design does not coordinate across processes beyond file-level atomic replacement.

## Discovery

- The server optionally starts a UDP responder bound to `0.0.0.0:<discovery-port>` (default 18871). It ignores every datagram except the exact magic `LANMIGRATE-DISCOVER-V1`, then replies with a small JSON object containing the service name, version and HTTP port.
- If the UDP port cannot be bound (for example another instance is running), the HTTP server still starts; a warning is logged and `discovery_error` is recorded.
- The client `discover` command sends the magic to `255.255.255.255:<port>` (or `--target`) and collects replies until the timeout. Broadcast does not cross routers by default — across subnets, use the connection code with the source IP directly.

## Design decisions and trade-offs

| Decision | Rationale | Trade-off |
|---|---|---|
| HTTP with bearer token, no TLS | Zero setup on fresh Windows PCs; adequate for a trusted LAN | No confidentiality/integrity on the wire; use VPN/TLS proxy on untrusted networks |
| Curated catalog by reference (default) | Avoids duplicating multi-GB files and works with files anywhere on disk | Moving/renaming a referenced file makes the entry unavailable until re-added |
| `--copy` option | Self-contained data directory; useful for small bundles and reproducible archives | Uses extra disk space; remove with `--delete-copied` when done |
| Single shared token | Simple, works for one operator and one destination | No per-user roles or revocation short of rotating the token |
| `LMG1-` connection code | One copy/paste configures URL and token; tolerates UI retyping | Contains the secret; must be handled like a password |
| Lazy hash refresh | Keeps listing fast for large immutable files | First add of a huge file still hashes the whole file; changed files hash on next refresh |
| Request queue as files | Durable, inspectable, no database; atomic writes | No built-in retention policy; single server process per data dir |
| Sensitive-name guard | Prevents the most common mistake (adding `id_rsa`, `.env`, browser `Login Data`) | Regex can produce false positives/negatives; override deliberately with `--allow-sensitive` |
| `watch` dedupes locally by ID | No server-side read receipts needed; watcher restarts do not replay | Deleting `watch-state.json` replays current pending requests |
| 7-Zip for secret bundles (external) | Strong AES-256 with encrypted headers; universally available on Windows | Operator must install 7-Zip and manage the passphrase out of band |

## Defaults and limits

| Item | Default | Where |
|---|---|---|
| HTTP port | 18870 | `DEFAULT_PORT` in `common.py`; `server init --port` |
| Discovery port | 18871 | `DEFAULT_DISCOVERY_PORT`; `--discovery-port` |
| Bind address (`serve`) | `0.0.0.0` | `--host` |
| Request/reply message | 16 KiB max (UTF-8) | `MAX_MESSAGE_BYTES` |
| HTTP request body | 64 KiB max | `MAX_BODY_BYTES` |
| Resource ID | 1–64 chars, `[a-z0-9._-]` | `RESOURCE_ID_RE` |
| Hash chunk / download chunk | 1 MiB / 256 KiB | `HASH_CHUNK`, `DOWNLOAD_CHUNK` |
| Seen requests kept in watch state | last 500 | CLI watch |

## Extension points

- **New endpoints** belong in `_Handler._route_get` / `_route_post` with explicit path regexes and a function in the store modules; keep the `{ok, ...}` JSON envelope.
- **New storage backends** would replace `catalog.json` / `requests/` helpers; keep atomic writes and ID validation.
- **TLS** can be added in front of the server (reverse proxy) without changing the client, since it already accepts `https://` URLs in connection codes.
