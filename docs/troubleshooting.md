# Troubleshooting

This page lists the errors and edge cases you are most likely to meet, with causes and fixes. Commands use the same fictional defaults as the README (`WS-OLD-01` at `192.168.50.10`, `WS-NEW-01` at `192.168.50.11`).

## Quick diagnosis table

| Symptom | Likely cause | Fix |
|---|---|---|
| `authentication failed (HTTP 401)` | Wrong or rotated token in the client config | Generate a new connection code and run `client configure` again |
| `cannot reach LanMigrate server at http://… (Connection refused)` | Server not running, wrong IP/port, firewall blocking | Start `server serve`; check `client ping`; verify firewall rule and `--host`/`--port` |
| `cannot reach … (timed out)` | Host unreachable, wrong address, firewall silently dropping packets, Wi-Fi client isolation | Ping the source from the destination; check subnet/VLAN; confirm the firewall rule scope |
| `client discover` finds nothing (exit 3) | Broadcast blocked, different subnet, wrong discovery port, server started with `--no-discovery` | Use `server connection --host <IP>` and configure directly; verify UDP 18871 |
| `resource not found: <id>` (404) | Typo in ID, resource removed from catalog | `client list` to see current IDs |
| `file missing on source host` | Referenced file was moved, renamed or deleted | Restore the file at the same path or re-add it with `server add` |
| `checksum mismatch … partial file removed` | Corruption in transit, `.part` from an older file version, file changed on source during/after publish | Run `client get` again; if it persists, re-check the file on the source and re-add it |
| `destination exists with different content … (use --force to replace)` | A different file already exists at the destination path | Compare both files; if replacement is intended, re-run with `--force` |
| HTTP 416 during resume | `.part` larger than file, or file changed on the server | The client retries once automatically; otherwise delete the `.part` or use `--no-resume` |
| `Timeout: no reply to req-… within 600s` (exit 3) | Source side did not reply before the timeout | Keep the request ID; answer it on the source and run `client await` again |
| `client watch` exits 3 with no output | No new pending requests before the timeout — normal | Loop and watch again |
| `server serve` fails to bind (`Address already in use`, `WinError 10048`) | Port 18870 already used, or another server instance is running | Stop the other instance or pass `--port 18871`/another port and regenerate the code |
| UDP discovery warning at server start | UDP 18871 already bound | Another instance is running, or start with `--no-discovery` |
| Listing becomes slow | Many resources, or huge changed files being rehashed | `server list --no-refresh`; remove finished large resources from the catalog |
| Console shows garbled characters | Legacy Windows code page | The CLI already reconfigures stdout/stderr to UTF-8; use Windows Terminal or `chcp 65001` |
| `python` not found | Python not installed or not on PATH | Install Python 3.10+ and tick "Add python.exe to PATH", or use `py -m lanmigrate` |
| `cannot reach LanMigrate server at https://… (CERTIFICATE_VERIFY_FAILED …)` | HTTPS server with a certificate the client does not trust, or missing/wrong `--ca` | Pass the server's `ca.crt` to `client configure --ca <path>`; check the hostname/IP is in the certificate SANs (`certs create --ip/--dns`) |
| `cannot reach … (WRONG_VERSION_NUMBER …)` | Plain HTTP client talking to a TLS server (or the reverse) | Enable HTTPS in the client: regenerate the connection code after `server init --tls-*` (it emits `https://`), or re-run `client configure --url https://…` |
| `client upload` returns HTTP 409 | Inbox already has a file with that name | Choose another `--name` or pass `--overwrite` |
| `client upload` returns HTTP 413 | File larger than the 1 GiB upload limit | Split the file or raise `MAX_UPLOAD_BYTES` in `lanmigrate/common.py` on both ends |
| `client upload` returns HTTP 400 (`X-Checksum-Sha256…`) | Transfer corrupted or proxy altered the body | Retry; check for intercepting proxies/antivirus on the LAN path |
| `lanmigrate recover` exits 3 | Residual issues: conflicts, unrecoverable, failed or unsafe paths | Read the report (`--report`/`--json`); conflicts are left untouched by design |
| `certs create` fails with `requires the optional dependency 'cryptography'` | Optional package not installed | `pip install 'lanmigrate[tls]'` (or `pip install cryptography`) |

---

## Detailed topics

### Authentication errors (401)

`client configure` tests the connection **before** saving. If it prints `error: authentication failed (HTTP 401): check the connection code/token`, the URL is usually fine but the token is wrong:

- The code was copied incompletely (missing characters or line breaks). Re-copy the whole single-line `LMG1-...` code from `server connection`.
- The code came from another server data directory or an older token.
- The token was rotated (delete `<data>/config.json` + `server init`); generate a fresh connection code and configure the client again.

To watch the request being rejected on the source, look at `<data>/log/server.log`; each line shows the client address, method, path and status (`401`).

### Connection refused / timed out / firewall

1. On the source, confirm the server is running and which address/port it printed at startup.
2. On the source itself: `client ping` pointed at `http://127.0.0.1:18870` with a local config (or a quick `curl -H "Authorization: Bearer <token>" http://127.0.0.1:18870/api/ping`). If it works locally but not from the destination, the issue is firewall or network, not LanMigrate.
3. Confirm both machines are on the same network and the destination can reach the source IP (`ping` or `Test-NetConnection 192.168.50.10 -Port 18870` from PowerShell).
4. Check Windows Firewall: the network profile must be **Private**, the rule must allow TCP 18870 (and UDP 18871 if discovery is used) from the destination address. Do not use "Public" profile exceptions.
5. On the source, make sure the server binds the right interface: the default `0.0.0.0` listens everywhere; `--host 127.0.0.1` makes it unreachable from the LAN (intended only for local tests).
6. VPN clients, virtual switches, Wi-Fi client isolation or VLANs can block LAN traffic between hosts. Try a wired connection on the same subnet.

### UDP discovery finds nothing

Discovery is a convenience only:

- It uses broadcast (`255.255.255.255`) to UDP 18871. Routers, Wi-Fi guest networks, client isolation and some endpoint security tools block broadcast.
- The server must be running and started without `--no-discovery`; the printed startup lines show `Discovery: UDP 18871`.
- Test unicast directly to the server: `client discover --target 192.168.50.10 --port 18871 --timeout 2`.
- If only UDP is blocked, use `server connection --host 192.168.50.10` and `client configure --code ...`; TCP is sufficient for all operations.

### Resource not found / file missing on source host

- `resource not found: <id>` (HTTP 404): list the catalog (`client list`) and use a current ID. IDs are case-sensitive lowercase slugs.
- `file missing on source host`: the catalog references the file by path (default) and the file was moved or deleted after being added. Restore it at the same path — the entry becomes available again on the next refresh — or add it again with `server add` and remove the stale entry.

### Checksum mismatch

The client deletes the `.part` file when the final SHA-256 does not match the catalog metadata and exits with code 1. Causes and actions:

- **File changed on the source after it was added or during the download.** The server refreshes metadata on the next request, so simply re-run `client get`. If the file is being modified while served, stop the writer and copy a stable snapshot instead.
- **A `.part` left over from an older version of the file.** The resume appends to the old bytes, the final hash fails, the `.part` is removed automatically. Run `client get` again to download cleanly.
- **Network or storage corruption.** Re-run the download; if the mismatch repeats on the same file, compare its hash on the source with `server list --json` and re-add it.
- **Disk full or interrupted write** can also truncate the `.part`; the size check catches it first (`incomplete download`). Free space and retry.

### Range requests and HTTP 416

The server accepts a single byte range (`bytes=start-end`, `bytes=start-`, `bytes=-suffix`). Multiple ranges or malformed headers return 416 with `Content-Range: bytes */<size>`. During a resumed download, a 416 means the `.part` offset is past the current file size (for example the server file was replaced by a smaller one). `download_resource` deletes the `.part` and retries from zero once; if you see the error from another client, delete the `.part` or use `--no-resume`.

### Long paths and large trees on Windows

The 260-character `MAX_PATH` limit is the most common cause of seemingly random copy failures. Symptoms include `PathTooLongException`, "cannot find the path", or extraction tools skipping files (in the reference migration, about 170 Markdown documents in one archive were affected).

Options:

- **Recover missing files with `lanmigrate recover`** (v1.1.0): it uses extended-length paths (`\\?\`, `\\?\UNC\`) for every operation, extracts only the files missing from the destination, never overwrites existing files, verifies SHA-256 and writes a JSON report. Start with a dry-run:

  ```powershell
  python -m lanmigrate recover --archive "D:\migration\docs-archive.zip" --dest "D:\migration\dest" --dry-run --report "D:\migration\reports\plan.json"
  python -m lanmigrate recover --archive "D:\migration\docs-archive.zip" --dest "D:\migration\dest" --report "D:\migration\reports\recovery.json"
  ```

  See [recovery.md](recovery.md) for the manifest format, statuses and exit codes.
- Enable long paths (Windows 10 1609+/Windows 11) through Group Policy (`Computer Configuration → Administrative Templates → System → Filesystem → Enable Win32 long paths`) or by setting `HKLM\SYSTEM\CurrentControlSet\Control\FileSystem\LongPathsEnabled = 1` (DWORD) and rebooting; modern Python and 7-Zip then handle long paths better.
- Extract with 7-Zip (it supports long paths on current Windows) instead of older tools.
- Use `robocopy` with the `\\?\` prefix on the destination path for bulk trees.
- Keep staging directories short (for example `C:\Migration\incoming`) so downloaded `.part` paths stay well under the limit.

### HTTPS / TLS errors

- **`server serve` prints `TLS certificate not found` or `TLS private key not found`**: paths stored by `server init --tls-cert/--tls-key` must exist on the machine running `serve`; re-run `server init` with valid paths or `server init --no-tls` to return to plain HTTP.
- **`both --tls-cert and --tls-key are required`**: TLS needs a certificate chain and its private key together.
- **`cannot reach … (CERTIFICATE_VERIFY_FAILED)` / `IP address mismatch` / `Hostname mismatch`**: the destination does not trust the issuing CA or the URL host is not in the certificate SANs. Give `client configure` the CA certificate (`--ca path\to\ca.crt`) and generate the server certificate with `certs create --ip <source-LAN-IP> --dns <source-hostname>`. The client must be configured with a URL whose host/IP matches a SAN (a connection code generated by `server connection` after TLS is stored already uses `https://`).
- **Wrong CA pinned**: `client configure --ca <correct-ca.crt>` replaces the stored CA. `client configure` without `--ca` keeps the previously configured CA, so simply re-running it does not lose the pin.
- **`client discover` prints `https://…` but `configure` fails on a certificate error**: pass `--ca` to `configure`; discovery is unauthenticated and only reports the scheme.
- **Custom `--port`**: include the port in the URL used with the connection code / `client configure --url`; ports do not need to be in certificate SANs, but the host/IP does.
- **Do not commit keys**: keep `ca.key`, `server.key` and `server-fullchain.crt` off the repository and out of shared chat; share only `ca.crt` with the destination.

### Inbox upload errors

- **401**: the client config is missing or has an old token after rotation — run `client configure` with a fresh code.
- **409**: a file with that name already exists in `<data>/inbox/`; pass `--overwrite` only when replacement is intended.
- **413**: the file exceeds 1 GiB (`MAX_UPLOAD_BYTES`); the server closes the connection and leaves no partial file.
- **400 `invalid file name for the inbox`**: names must be a plain basename, not starting with a dot, without `/ \ : * ? " < > |` characters or reserved Windows names (such as `CON`, `NUL`).
- **400 `Content-Length header is required`**: a non-LanMigrate client tried a chunked/streaming upload; use `lanmigrate client upload` or send an exact `Content-Length`.
- Uploaded files land in `<data>/inbox/` and are listed by `server inbox`. They are not added to the catalog automatically; add them with `server add` if the destination should fetch them back.

### Recovery errors (`lanmigrate recover`)

- **Exit 3 with `conflict_mismatch`**: the destination already has that path with different content. The tool never overwrites; compare the files manually and decide which one to keep.
- **Exit 3 with `missing_unrecoverable`**: the manifest lists a file that is not in the archive/source directory (or a ZIP member's size differs from the manifest during dry-run). Check that the right archive/source was supplied, or regenerate the manifest with `--emit-manifest`.
- **Exit 3 with `missing_failed`**: extraction or checksum verification failed; the temporary or mismatched output file was removed. Re-run after checking free space, permissions, and that the archive is not corrupted.
- **Exit 3 with `unsafe_path`**: the manifest contains an absolute path, drive letter, `..`, colon/NUL, or a path whose parent is a symlink/junction. Fix the manifest; these entries are never written.
- **`--dry-run` shows `would_recover` but the real run reports `missing_failed`**: dry-run checks presence and declared size only; the real run hashes the bytes and rejects source content that does not match the manifest.
- **Exit 1 `archive not found` / `source directory not found` / `invalid manifest`**: check the arguments and manifest JSON (`path`, `size`, 64-hex `sha256`, no duplicate paths).

### Large files and slow hashing

- `server add` hashes the whole file once (1 MiB chunks). An 84 GiB image takes minutes to tens of minutes depending on disk speed; this is expected and is the evidence base for later verification.
- Listings only rehash a file if its size or modification time changed. If a large file is still being modified, every refresh rehashes it — finish writing before adding it.
- The catalog lock is held while a file is hashed, so other catalog requests wait during that time. For very large files, add them when the destination is ready to download, then remove them from the catalog once verified.
- `server list --no-refresh` shows stored metadata without touching disk (useful for a quick look on a busy disk).
- `client get` prints progress on stderr every ~0.5 s; `--quiet` disables it. The final path goes to stdout.

### Server restarts, crashes and data durability

- Catalog and request files are written atomically; a crash during a write leaves the previous complete file intact and possibly a `*.tmp` file you can ignore/delete.
- After restarting `server serve`, clients continue where they left off; `.part` files resume via Range.
- Do not run two server processes against the same data directory: there is no cross-process locking, and both could write `catalog.json`/requests. On Windows, the second process fails to bind TCP 18870 with `WinError 10048` (LanMigrate disables address reuse on Windows on purpose).
- If a client shows transport errors while the server restarts, retry; `watch` in continuous mode already prints a warning and keeps polling.

### Request/await timeouts and exit codes

- `client await` exits **3** when the timeout expires. The request remains pending; answer it with `server reply` and call `client await <id>` again (or use `--timeout 0` to wait indefinitely).
- `client watch` exits **3** when its timeout expires without new requests, and **0** if it printed at least one new request (or `--once` found none). Treat 3 as "nothing new", not as an error.
- `--once` prints current unseen pending requests and exits; it errors (exit 1) if the server cannot be reached.
- Seen request IDs are stored in `watch-state.json` next to the client configuration (override with `--state`). Delete the file to replay all currently pending requests; only the last 500 IDs are kept.
- Request bodies are limited to 16 KiB. For longer content, publish a document in the catalog and send a short request pointing to it.

### Port conflicts

Default ports: TCP 18870 (HTTP), UDP 18871 (discovery). If TCP 18870 is taken (another service or a second LanMigrate instance), choose another port:

```powershell
# Updates the stored port (keeps the existing token and catalog)
python -m lanmigrate server init --port 19070 --data "D:\migration\server-data"

# serve and connection now use the stored port 19070
python -m lanmigrate server serve --data "D:\migration\server-data"
python -m lanmigrate server connection --host 192.168.50.10 --data "D:\migration\server-data"
```

`server init --port 19070` persists the port so `serve` and `connection` use it by default. Remember to open the matching firewall port. If UDP 18871 is busy the HTTP server still runs and logs a discovery warning; disable discovery with `--no-discovery` to silence it.

### Console encoding and Python environment

- The CLI reconfigures stdout/stderr to UTF-8 with replacement characters, so accented names and non-Latin filenames print safely on Windows. If you still see question marks, run it in Windows Terminal or set `chcp 65001`.
- LanMigrate uses features available in Python 3.10+. `python --version` should report 3.10 or newer. `py -3 -m lanmigrate` can select a specific launcher version.
- Everything is standard library; a virtual environment is optional. No pip network access is needed to run from a checkout.

### Permission errors writing client configuration

Default locations are under `%LOCALAPPDATA%\LanMigrate` (Windows) or `~/.config/lanmigrate` (Linux/macOS). If writing fails, check folder permissions/antivirus-controlled folder access, or point `--config`/`LANMIGRATE_CLIENT_CONFIG` to a writable path outside the repository. Do not commit client configuration files.

### Antivirus / EDR slowness

Real-time scanning can slow down large hashing and streaming downloads noticeably. If both ends are under your control, consider excluding only the staging/data directories during the migration window (and removing the exclusions afterwards). Never exclude the repository or your user profile.

### Verifying manually with curl

If you want to confirm the server outside the CLI (replace `<token>` from `config.json`):

```powershell
curl.exe -H "Authorization: Bearer <token>" http://192.168.50.10:18870/api/ping
curl.exe -H "Authorization: Bearer <token>" http://192.168.50.10:18870/api/catalog
curl.exe -H "Authorization: Bearer <token>" -H "Range: bytes=0-99" -o part.bin -D - http://192.168.50.10:18870/api/catalog/sample/download
```

Never paste real tokens into shared terminals, logs or issue trackers.
