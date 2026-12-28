# Wire protocol (LanMigrate 1.x)

This document is the reference for the HTTP API, the `LMG1-` connection code, UDP discovery and the request queue. Examples use the fictional machines from the README (`WS-OLD-01` at `192.168.50.10`, `WS-NEW-01` at `192.168.50.11`).

## Transport

- **HTTP/1.1** over TCP, default port **18870**.
- **Optional native TLS** (HTTPS) on the same port when the server is started with a certificate chain and private key (see [TLS](#tls)). Minimum version **TLS 1.2**. The wire protocol is identical over HTTP and HTTPS.
- **UDP** default port **18871** for optional discovery.
- Base URL: `http://<source-host>:<port>` or `https://<source-host>:<port>` (no trailing slash).
- All request and response bodies are UTF-8. JSON responses use `Content-Type: application/json; charset=utf-8`.
- No cookies, no sessions, no compression.

### TLS

- The server wraps its listening socket with `ssl.SSLContext(PROTOCOL_TLS_SERVER)` (TLS 1.2+) when `--tls-cert` and `--tls-key` are given to `server serve`, or when they were stored by `server init`.
- In TLS mode `server connection` emits an `https://` URL, and the UDP discovery reply includes `"tls": true` so `client discover` prints `https://` URLs.
- Clients verify the server certificate and hostname against the system trust store, or against the single CA certificate configured with `client configure --ca <PEM>` (stored as `ca` in the client configuration). With `--ca`, only certificates issued by that CA are accepted; self-signed or other-CA certificates are rejected even if they are otherwise valid. A custom port or IP must appear in the server certificate's Subject Alternative Names (the `certs create --ip`/`--dns` helper adds them).
- The token is still sent as a bearer header; TLS protects it (and file contents) from LAN eavesdropping. TLS does not replace the token.

## Authentication

Every `/api/*` endpoint requires the server token, sent either way:

```http
Authorization: Bearer <token>
```

or

```http
X-LanMigrate-Token: <token>
```

Missing or wrong credentials receive **401** with `WWW-Authenticate: Bearer realm="lanmigrate"`, a JSON error body, and the connection is closed:

```json
{"ok": false, "error": "authentication required"}
```

Token comparison uses `hmac.compare_digest`. The token is generated on first run (`secrets.token_urlsafe(24)`) and stored in `<data>/config.json`.

## Connection code (`LMG1-...`)

A connection code is a compact way to transfer the server URL and token together:

```text
LMG1-<base64url(UTF-8 JSON {"u": "<url>", "t": "<token>"}) without padding>
```

Example (fictional, do not reuse):

```text
LMG1-eyJ1IjoiaHR0cDovLzE5Mi4xNjguNTAuMTA6MTg4NzAiLCJ0IjoiZXhhbXBsZS10b2tlbi1ub3QtcmVhbCJ9
```

decodes to:

```json
{"u":"http://192.168.50.10:18870","t":"example-token-not-real"}
```

Rules:

- The prefix is case-sensitive: `LMG1-`.
- The body uses URL-safe base64 (`A-Z a-z 0-9 - _`); trailing `=` padding is tolerated by the parser and never produced.
- Both `u` and `t` must be present; `u` must be an `http://` or `https://` URL with a host and no query string or fragment.
- The code is **reversible obfuscation, not encryption**. Anyone holding it can read the token.
- `client configure --url <url>` can override the embedded URL (useful when the source IP changed but the token is the same).

## Common response envelope

Success responses always include `"ok": true` and the relevant payload. Errors always have the shape:

```json
{"ok": false, "error": "human readable message"}
```

Error messages never include stack traces, tokens or local file paths.

## Endpoints

| Method | Path | Auth | Purpose |
|---|---|---|---|
| GET | `/api/ping` | yes | Liveness, service name and version |
| GET | `/api/catalog` | yes | List all catalog resources (refreshes changed files) |
| GET | `/api/catalog/{id}` | yes | Metadata for one resource (refreshes it) |
| GET | `/api/catalog/{id}/download` | yes | Download bytes, with optional single `Range` |
| GET | `/api/inbox` | yes | List files uploaded to the server inbox |
| PUT | `/api/inbox/{name}` | yes | Upload one file to the server inbox (optional `?overwrite=1`) |
| GET | `/api/requests?status=pending\|answered\|all` | yes | List requests (default `pending`), oldest first |
| POST | `/api/requests` | yes | Create a pending request |
| GET | `/api/requests/{request_id}` | yes | Fetch one request including reply |
| POST | `/api/requests/{request_id}/reply` | yes | Answer a request |

`id`, `request_id` and the inbox `name` are URL-decoded. Resource IDs are matched against stored entries (they are never used to build file paths directly). Request IDs must match `^req-\d{8}-\d{6}-[0-9a-f]{4}$`. Inbox names are validated as safe single filenames (no path separators, no leading dot, no reserved Windows names, at most 200 characters).

Methods other than `GET`, `POST` and `PUT` receive **405** with `Allow: GET, POST, PUT`:

```json
{"ok": false, "error": "method not allowed"}
```

### GET /api/ping

Response **200**:

```json
{
  "ok": true,
  "service": "lanmigrate",
  "version": "1.1.0",
  "time": "2026-01-15T14:30:12+00:00"
}
```

`time` is the server's local time with UTC offset, second precision.

### GET /api/catalog

Response **200**:

```json
{
  "ok": true,
  "service": "lanmigrate",
  "version": "1.1.0",
  "resources": [
    {
      "id": "app-config",
      "name": "app-config",
      "filename": "app-config.zip",
      "description": "Editor and shell settings",
      "category": "config",
      "size": 1468006,
      "sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
      "added_at": "2026-01-15T09:02:11+00:00",
      "available": true
    }
  ]
}
```

- The example `sha256` is illustrative (the SHA-256 of an empty string) and does not match the example size.
- `size`, `sha256` and `available` are refreshed before the response. A changed file is rehashed and `catalog.json` is rewritten.
- Missing files stay in the list with `"available": false` and `"error": "file missing on source host"`.
- Local paths (`path`, `stored`, `mtime_ns`) are **never** included.

### GET /api/catalog/{id}

Response **200**:

```json
{
  "ok": true,
  "resource": {
    "id": "mail-archive",
    "name": "mail-archive",
    "filename": "mail-archive.pst",
    "description": "Mail archive (handle as private data)",
    "category": "document",
    "size": 28940697,
    "sha256": "…64 lowercase hex characters…",
    "added_at": "2026-01-15T09:05:40+00:00",
    "available": true
  }
}
```

Unknown resource → **404** `{"ok": false, "error": "resource not found: <id>"}`.

A resource whose file disappeared is still returned with `"available": false`; only the download endpoint turns that into 404.

### GET /api/catalog/{id}/download

Streams the file. Requires authentication. `HEAD` is not supported (405).

Response headers (both 200 and 206):

| Header | Value |
|---|---|
| `Content-Type` | `application/octet-stream` |
| `Content-Length` | number of bytes in this response body |
| `Accept-Ranges` | `bytes` |
| `ETag` | `"<sha256>"` (quoted) |
| `X-Checksum-Sha256` | `<sha256>` |
| `Cache-Control` | `no-store` |
| `Content-Disposition` | `attachment; filename="<ascii fallback>"; filename*=UTF-8''<percent-encoded filename>` |

**Request without `Range`:** response **200** with the whole file (0 bytes for an empty file).

**Request with `Range`:** a single byte range is supported:

| Form | Meaning |
|---|---|
| `bytes=START-END` | bytes `START` through `END` inclusive (`END` is clamped to `size - 1`) |
| `bytes=START-` | from `START` to the end of the file |
| `bytes=-SUFFIX` | the last `SUFFIX` bytes |

Valid ranges receive **206 Partial Content** with `Content-Range: bytes START-END/SIZE` and the requested bytes. The client resumes interrupted downloads with `Range: bytes=<part-size>-`.

An invalid, unsatisfiable or multi-range header (`bytes=0-1,5-9`) receives **416 Range Not Satisfiable** with an empty body and:

```http
Content-Range: bytes */<size>
```

Ranges on a zero-byte resource are always 416. A missing/unavailable resource returns **404** JSON (before any file bytes are sent). If the client disconnects mid-stream the server closes the connection cleanly; the `.part` file on the destination keeps whatever was received and can be resumed.

### PUT /api/inbox/{name}

Authenticated upload from the destination (or any client) into the server's inbox
directory (`<data>/inbox/`). No extra port or service is needed unless the client
is pushing very large bundles; the normal download direction is unaffected.

Request:

| Header | Required | Meaning |
|---|---|---|
| `Content-Length` | yes | Exact number of bytes in the body (at most `MAX_UPLOAD_BYTES`, 1 GiB by default) |
| `X-Checksum-Sha256` | no | Expected lowercase/uppercase hex SHA-256 of the body; if present it must match or the upload is rejected |
| `Content-Type` | no | Ignored (the client sends `application/octet-stream`) |

Query: `?overwrite=1` (also `true`/`yes`) allows replacing an existing inbox
file with the same name.

Behaviour:

- The body is streamed to a hidden temporary file inside the inbox directory,
  hashed while it is received, and only renamed to `<name>` after the full
  `Content-Length` arrived and the checksum (when supplied) matched. An
  interrupted or rejected upload leaves no partial file and never replaces an
  existing file.
- Without `?overwrite=1`, an existing file with the same name returns **409**.
- Unsafe names (`../`, `..%2F`, absolute paths, dotfiles, reserved names, names
  longer than 200 characters) return **400**.
- Body larger than the upload limit returns **413**; missing/invalid
  `Content-Length` returns **400**.
- `GET /api/inbox` returns `{"ok": true, "files": [{"name", "size", "modified_at"}, ...]}` sorted by name; hidden temporary files are never listed.

Response **201**:

```json
{
  "ok": true,
  "name": "handover-notes.zip",
  "size": 12345,
  "sha256": "…64 lowercase hex characters…",
  "overwritten": false
}
```

The CLI command is `lanmigrate client upload <path> [--name NAME] [--overwrite] [--quiet] [--json]`; the server side lists received files with `lanmigrate server inbox [--json]`. Uploads are stored as-is and are **not** automatically added to the catalog.

> Security note: a token holder can write files into the inbox (by design). Keep the inbox directory out of the catalog and treat received files like any other untrusted input until verified and reviewed. Use TLS on untrusted networks; see [security-model.md](security-model.md).

### POST /api/requests

Creates a pending request. Body (JSON object, `Content-Type: application/json`):

```json
{
  "message": "Driver bundle is downloaded and verified. Should the print queue be recreated before the reboot?",
  "from": "agent-dest",
  "category": "agent"
}
```

| Field | Required | Rules |
|---|---|---|
| `message` | yes | String, 1–16 KiB after trimming control characters (UTF-8 bytes) |
| `from` (or `sender`) | no | Sender label; trimmed to 80 characters; defaults to `unknown` |
| `category` | no | Slugified to at most 32 characters; defaults to `general` |

Response **201**:

```json
{
  "ok": true,
  "request": {
    "id": "req-20260115-143012-7f3a",
    "created_at": "2026-01-15T14:30:12+00:00",
    "updated_at": "2026-01-15T14:30:12+00:00",
    "status": "pending",
    "sender": "agent-dest",
    "category": "agent",
    "message": "Driver bundle is downloaded and verified. Should the print queue be recreated before the reboot?",
    "reply": null,
    "answered_at": null
  }
}
```

Errors: missing `Content-Length` or malformed JSON → **400**; empty/oversized message → **400**; body larger than **64 KiB** → **413** (connection closed).

### GET /api/requests/{request_id}

Response **200**:

```json
{
  "ok": true,
  "request": {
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
}
```

Unknown or malformed ID → **404**.

### POST /api/requests/{request_id}/reply

Answers a request (or replaces an earlier answer). Body:

```json
{"message": "Yes: recreate the queue from 'Queue settings.txt', then reboot."}
```

Response **200** with `{"ok": true, "request": {...}}` where `status` is `"answered"`, `reply` is the message and `answered_at` is set. Same validation limits as request messages (1–16 KiB). Unknown request → **404**.

### GET /api/requests?status=…

Returns `{"ok": true, "requests": [...]}` sorted by `created_at` then `id`.

- `status` defaults to `pending` when omitted.
- Allowed values: `pending`, `answered`, `all`. Anything else → **400**.
- Corrupted request files are skipped, not fatal.

The `lanmigrate client watch` command polls `GET /api/requests?status=pending`; `client await` polls `GET /api/requests/{id}`.

## Status codes

| Code | When | Body |
|---|---|---|
| 200 | Successful GET / reply | JSON |
| 201 | Request created / inbox upload stored | JSON |
| 206 | Partial download | File bytes |
| 400 | Validation error, malformed JSON, invalid query parameter, bad upload name/checksum | JSON `{"ok": false, "error": "..."}` |
| 401 | Missing/invalid token | JSON; `WWW-Authenticate: Bearer realm="lanmigrate"` |
| 404 | Unknown endpoint, resource, request, or unavailable file | JSON |
| 405 | HTTP method other than GET/POST/PUT | JSON; `Allow: GET, POST, PUT` |
| 409 | Inbox file already exists and `overwrite` was not requested | JSON |
| 413 | Request body larger than 64 KiB, or upload larger than the upload limit | JSON; connection closed |
| 416 | Invalid/unsatisfiable `Range` | Empty; `Content-Range: bytes */<size>` |
| 500 | Unexpected server error (details in `server.log`) | JSON `{"ok": false, "error": "internal server error"}` |

## UDP discovery

- Port: **18871/UDP** by default (`--discovery-port` changes it; `--no-discovery` disables it).
- Probe datagram (client → broadcast `255.255.255.255:18871` or unicast): exactly the ASCII bytes

  ```text
  LANMIGRATE-DISCOVER-V1
  ```

- Reply datagram (server → sender address):

  ```json
  {"service":"lanmigrate","version":"1.1.0","port":18870,"tls":false}
  ```

- Datagrams that do not match the magic are ignored. The reply contains only the service name, version, HTTP(S) port and whether the server speaks TLS — no host name, catalog or token.
- The `discover` CLI collects replies until `--timeout` (default 3 s), de-duplicates by `<scheme>://<address>:<port>` (`https` when `"tls": true`, otherwise `http`), and prints them sorted. The `--json` output includes a `tls` boolean per result. Exit code **3** if none replied.
- Clients older than 1.1.0 ignore the extra `tls` field and would try plain HTTP against a TLS server; upgrade clients together with servers when enabling TLS.
- Discovery is unauthenticated by design (it reveals only that a LanMigrate server is present and its port). Use `--no-discovery` if even that is undesirable.

## Limits

| Limit | Value |
|---|---|
| Request/reply message | 16 KiB UTF-8 |
| JSON request body (requests/replies) | 64 KiB |
| Inbox upload | 1 GiB by default (`MAX_UPLOAD_BYTES` in `common.py`) |
| Inbox file name | safe Windows-compatible basename, at most 200 characters |
| TLS | TLS 1.2 minimum; PEM certificate chain + private key |
| Sender label | 80 characters |
| Category | slug of at most 32 characters |
| Description | 2000 characters |
| Display name | 200 characters |
| Resource ID | `^[a-z0-9][a-z0-9._-]{0,63}$` |
| Download chunk | 256 KiB (server writes, client reads) |
| JSON API client timeout | 30 s (ping during `configure`: 10 s; download socket timeout: at least 120 s) |
| `client await` defaults | timeout 600 s, interval 3 s (`--timeout 0` = forever) |
| `client watch` defaults | timeout 1800 s, interval 3 s (`--timeout 0` = forever) |

## Versioning and compatibility

- The service identifier is `lanmigrate`; the protocol version matches the package version (`1.1.0` in this release).
- `ping` and the catalog response include `service` and `version`. Clients do not currently enforce a version match.
- Within 1.x, changes are additive: new optional JSON fields, new endpoints, new CLI options. Existing fields keep their meaning. Breaking changes require a major version and a new document revision.
