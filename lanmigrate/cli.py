"""Command-line interface for LanMigrate."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from . import bundle as bundle_lib
from . import certs as certs_lib
from . import client as client_lib
from . import recover as recover_lib
from . import server as server_lib
from .client import ApiClient, AwaitTimeout, discover_servers, download_resource
from .client import await_request as wait_for_request
from .common import (
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_HOST,
    VERSION,
    LanMigrateError,
    ValidationError,
    configure_stdio,
    default_client_config,
    default_data_dir,
    format_size,
    normalize_url,
    parse_connection_code,
    read_json,
    write_json_atomic,
)


# ---------------------------------------------------------------------------
# Small output helpers
# ---------------------------------------------------------------------------

def _print_json(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _resolve_data(args) -> Path:
    return Path(args.data).expanduser() if getattr(args, "data", None) else default_data_dir()


def _resolve_client_config(args) -> Path:
    return Path(args.config).expanduser() if getattr(args, "config", None) else default_client_config()


def _api_from_args(args) -> ApiClient:
    cfg = client_lib.load_config(_resolve_client_config(args))
    return ApiClient(cfg["url"], cfg["token"], ca=cfg.get("ca"))


def _url_host(host: str) -> str:
    host = str(host or "").strip()
    if not host or any(ch.isspace() or ch in "/\\@" for ch in host):
        raise LanMigrateError(f"invalid host name or address: {host!r}")
    if ":" in host and not host.startswith("["):
        return f"[{host}]"
    return host


def _print_resources(resources: list[dict]) -> None:
    if not resources:
        print("Catalog is empty. Add files with: lanmigrate server add <path>")
        return
    id_w = max(len("ID"), *(len(str(r.get("id", ""))) for r in resources))
    cat_w = max(len("CATEGORY"), *(len(str(r.get("category", ""))) for r in resources))
    print(f"{'ID':<{id_w}}  {'CATEGORY':<{cat_w}}  {'SIZE':>10}  {'AVAIL':<5}  NAME")
    print(f"{'-' * id_w}  {'-' * cat_w}  {'-' * 10}  {'-' * 5}  {'-' * 4}")
    for res in resources:
        available = "yes" if res.get("available") else "NO"
        print(
            f"{str(res.get('id', '')):<{id_w}}  {str(res.get('category', '')):<{cat_w}}  "
            f"{format_size(res.get('size')):>10}  {available:<5}  {res.get('name', '')}"
        )


def _print_request_block(req: dict) -> None:
    print(f"=== Pending request {req.get('id')} ===")
    print(f"from:     {req.get('sender')}")
    print(f"category: {req.get('category')}")
    print(f"created:  {req.get('created_at')}")
    print("message:")
    lines = str(req.get("message") or "").splitlines() or [""]
    for line in lines:
        print(f"  {line}")
    print(flush=True)


# ---------------------------------------------------------------------------
# Server commands (run on the source workstation)
# ---------------------------------------------------------------------------

def cmd_server_init(args) -> int:
    data = _resolve_data(args)
    tls_cert = getattr(args, "tls_cert", None)
    tls_key = getattr(args, "tls_key", None)
    if getattr(args, "no_tls", False):
        tls_cert = tls_key = None
    cfg = server_lib.ensure_config(
        data,
        port=args.port,
        tls_cert=tls_cert,
        tls_key=tls_key,
        clear_tls=bool(getattr(args, "no_tls", False)),
    )
    scheme = "https" if cfg.get("tls_cert") and cfg.get("tls_key") else "http"
    print(f"LanMigrate {VERSION} server data directory: {data}")
    print(f"{scheme.upper()} port stored in configuration: {cfg['port']}")
    if scheme == "https":
        print(f"TLS certificate: {cfg['tls_cert']}")
        print(f"TLS private key: {cfg['tls_key']} (keep private)")
    print(f"Access token generated and stored in: {data / 'config.json'} (keep this file private)")
    print()
    print("Next steps:")
    print("  (optional TLS)  lanmigrate certs create --out <tls-dir> --ip <source-IP>")
    print(f"  1. lanmigrate server add <file-or-folder-archive> --data \"{data}\"")
    print(f"  2. lanmigrate server connection --host <source-LAN-IP> --data \"{data}\"")
    print(f"  3. lanmigrate server serve --data \"{data}\"")
    return 0


def cmd_server_connection(args) -> int:
    data = _resolve_data(args)
    cfg = server_lib.ensure_config(data)
    scheme = "https" if getattr(args, "https", False) else None
    code = server_lib.connection_code(cfg, host=_url_host(args.host), scheme=scheme)
    print(code)
    print(
        "Note: this code contains the access token. Share it only with the destination "
        "operator over a trusted channel.",
        file=sys.stderr,
    )
    return 0


def cmd_server_serve(args) -> int:
    data = _resolve_data(args)
    httpd = server_lib.create_server(
        data,
        host=args.host,
        port=args.port,
        discovery=not args.no_discovery,
        discovery_port=args.discovery_port,
        tls_cert=getattr(args, "tls_cert", None),
        tls_key=getattr(args, "tls_key", None),
    )
    port = httpd.server_address[1]
    scheme = getattr(httpd, "scheme", "http")
    print(f"LanMigrate {VERSION} serving {data}")
    print(f"  {scheme.upper()} API:  {scheme}://{_url_host(args.host)}:{port}")
    if httpd.discovery is not None:
        print(f"  Discovery: UDP {httpd.discovery.port} (LAN broadcast)")
    elif httpd.discovery_error:
        print(f"  Discovery: disabled ({httpd.discovery_error})")
    else:
        print("  Discovery: disabled")
    print("Press Ctrl+C to stop.")
    try:
        httpd.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        print("\nStopping server.")
    finally:
        if httpd.discovery is not None:
            httpd.discovery.stop()
        httpd.server_close()
    return 0


def cmd_server_inbox(args) -> int:
    data = _resolve_data(args)
    files = server_lib.list_inbox(data)
    if args.json:
        _print_json(files)
        return 0
    if not files:
        print("Inbox is empty.")
        return 0
    print(f"{'SIZE':>12}  {'MODIFIED':<25}  NAME")
    for item in files:
        print(f"{format_size(item.get('size')):>12}  {str(item.get('modified_at', '')):<25}  {item.get('name')}")
    return 0


def cmd_server_add(args) -> int:
    data = _resolve_data(args)
    if not args.json:
        print(f"Indexing {args.path} ...", file=sys.stderr, flush=True)
    entry = server_lib.add_resource(
        data,
        args.path,
        resource_id=args.id,
        name=args.name,
        description=args.description or "",
        category=args.category,
        copy=args.copy,
        allow_sensitive=args.allow_sensitive,
    )
    if args.json:
        _print_json(entry)
    else:
        print(f"Added resource {entry['id']}")
        print(f"  name:       {entry['name']}")
        print(f"  filename:   {entry['filename']}")
        print(f"  category:   {entry['category']}")
        print(f"  size:       {entry['size']} bytes ({format_size(entry['size'])})")
        print(f"  sha256:     {entry['sha256']}")
        print(f"  available:  {'yes' if entry['available'] else 'no'}")
    return 0


def cmd_server_list(args) -> int:
    data = _resolve_data(args)
    resources = server_lib.list_resources(data, refresh=not args.no_refresh)
    if args.json:
        _print_json(resources)
    else:
        _print_resources(resources)
    return 0


def cmd_server_remove(args) -> int:
    data = _resolve_data(args)
    entry = server_lib.remove_resource(data, args.id, delete_copied=args.delete_copied)
    print(f"Removed resource {entry['id']} from the catalog")
    return 0


def cmd_server_requests(args) -> int:
    data = _resolve_data(args)
    requests = server_lib.list_requests(data, status=args.status)
    if args.json:
        _print_json(requests)
        return 0
    if not requests:
        print("No requests.")
        return 0
    for req in requests:
        print(
            f"{req.get('id')}  [{req.get('status')}]  from={req.get('sender')}  "
            f"category={req.get('category')}  created={req.get('created_at')}"
        )
        for line in str(req.get("message") or "").splitlines() or [""]:
            print(f"  | {line}")
        if req.get("status") == "answered":
            print(f"  reply ({req.get('answered_at')}):")
            for line in str(req.get("reply") or "").splitlines() or [""]:
                print(f"  > {line}")
        print()
    return 0


def cmd_server_reply(args) -> int:
    data = _resolve_data(args)
    req = server_lib.reply_request(data, args.request_id, args.message)
    if args.json:
        _print_json(req)
    else:
        print(f"Request {req['id']} answered at {req.get('answered_at')}.")
    return 0


# ---------------------------------------------------------------------------
# Client commands (run on the destination workstation)
# ---------------------------------------------------------------------------

def cmd_client_configure(args) -> int:
    code = args.code or os.environ.get("LANMIGRATE_CODE")
    if not code:
        raise LanMigrateError(
            "missing connection code; pass --code LMG1-... or set LANMIGRATE_CODE"
        )
    url, token = parse_connection_code(code)
    if args.url:
        url = normalize_url(args.url)
    cfg_path = _resolve_client_config(args)
    existing_ca = ""
    if cfg_path.exists():
        try:
            existing_ca = client_lib.load_config(cfg_path).get("ca", "")
        except LanMigrateError:
            existing_ca = ""
    ca = getattr(args, "ca", None)
    if ca is None:
        # No --ca given: keep a previously pinned CA (harmless for http:// URLs, required for https://).
        ca = existing_ca
    ca = str(ca or "").strip()
    if ca:
        ca_path = Path(ca).expanduser().resolve()
        if not ca_path.is_file():
            raise ValidationError(f"CA certificate file not found: {ca_path}")
        ca = str(ca_path)
    if not args.no_test:
        api = ApiClient(url, token, timeout=10.0, ca=ca or None)
        info = api.ping()
        print(f"Connection verified: {url} (LanMigrate {info.get('version', '?')})")
    client_lib.save_config(cfg_path, url, token, ca=ca or None)
    print(f"Client configuration saved to {cfg_path}")
    if ca:
        print(f"CA certificate: {ca}")
    return 0


def cmd_client_ping(args) -> int:
    api = _api_from_args(args)
    started = time.perf_counter()
    info = api.ping()
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    if args.json:
        _print_json({"server": api.url, "elapsed_ms": round(elapsed_ms, 1), **info})
    else:
        print(
            f"Server {api.url} is reachable: LanMigrate {info.get('version', '?')} "
            f"(HTTP ping OK, {elapsed_ms:.0f} ms)"
        )
    return 0


def cmd_client_list(args) -> int:
    resources = _api_from_args(args).list_catalog()
    if args.json:
        _print_json(resources)
    else:
        _print_resources(resources)
    return 0


def cmd_client_get(args) -> int:
    api = _api_from_args(args)
    path = download_resource(
        api,
        args.resource_id,
        dest_dir=args.dest,
        output=args.output,
        resume=args.resume,
        quiet=args.quiet,
        force=args.force,
    )
    print(path)
    return 0


def cmd_client_upload(args) -> int:
    api = _api_from_args(args)
    result = api.upload_file(
        args.path,
        name=args.name,
        overwrite=args.overwrite,
        quiet=args.quiet,
    )
    if args.json:
        _print_json(result)
    else:
        print(
            f"Uploaded {result.get('name')} ({format_size(result.get('size'))}, "
            f"sha256 {str(result.get('sha256', ''))[:16]}...)"
        )
    return 0


def cmd_client_request(args) -> int:
    api = _api_from_args(args)
    req = api.create_request(args.message, sender=args.sender or "", category=args.category)
    if args.json:
        _print_json(req)
    else:
        print(f"Created request {req['id']} (status: {req['status']})")
        print(f"Wait for a reply with: lanmigrate client await {req['id']}")
    return 0


def cmd_client_await(args) -> int:
    api = _api_from_args(args)
    try:
        req = wait_for_request(
            api, args.request_id, timeout=args.timeout, interval=args.interval
        )
    except AwaitTimeout as exc:
        print(f"Timeout: {exc}", file=sys.stderr)
        return 3
    if args.json:
        _print_json(req)
    else:
        print(f"Request {req['id']} answered at {req.get('answered_at')}:")
        print(req.get("reply") or "")
    return 0


def _watch_state_path(args) -> Path:
    if args.state:
        return Path(args.state).expanduser()
    return _resolve_client_config(args).with_name("watch-state.json")


def _load_seen(path: Path) -> list[str]:
    if not path.exists():
        return []
    try:
        data = read_json(path, [])
    except LanMigrateError:
        return []
    if not isinstance(data, list):
        return []
    return [str(item) for item in data if isinstance(item, str)]


def _save_seen(path: Path, seen: list[str]) -> None:
    try:
        write_json_atomic(path, seen[-500:])
    except (OSError, LanMigrateError) as exc:
        print(f"warning: could not save watch state: {exc}", file=sys.stderr)


def cmd_client_watch(args) -> int:
    api = _api_from_args(args)
    state_path = _watch_state_path(args)
    seen_list = _load_seen(state_path)
    seen = set(seen_list)
    interval = max(0.1, float(args.interval))
    timeout = float(args.timeout)
    deadline = time.monotonic() + timeout if timeout > 0 else None
    found_any = False

    while True:
        pending = None
        try:
            pending = api.list_requests("pending")
        except LanMigrateError as exc:
            if args.once:
                raise
            print(f"warning: {exc} (retrying)", file=sys.stderr, flush=True)
        if pending is not None:
            new_requests = [req for req in pending if str(req.get("id")) not in seen]
            for req in new_requests:
                _print_request_block(req)
                rid = str(req.get("id"))
                seen.add(rid)
                seen_list.append(rid)
                found_any = True
            if new_requests:
                _save_seen(state_path, seen_list)
            if args.once and not new_requests:
                print("No new pending requests.", file=sys.stderr)
        if args.once:
            return 0
        now = time.monotonic()
        if deadline is not None and now >= deadline:
            if not found_any:
                print(f"No new requests before timeout ({timeout:g}s).", file=sys.stderr)
                return 3
            return 0
        wait = interval if deadline is None else min(interval, max(0.0, deadline - now))
        time.sleep(max(0.05, wait))


def cmd_client_discover(args) -> int:
    results = discover_servers(timeout=args.timeout, port=args.port, target=args.target)
    if args.json:
        _print_json(results)
    else:
        if not results:
            print("No LanMigrate servers replied.", file=sys.stderr)
        for item in results:
            version = f" (LanMigrate {item['version']})" if item.get("version") else ""
            print(f"{item['url']}{version}")
    return 0 if results else 3


# ---------------------------------------------------------------------------
# Long-path recovery and TLS certificate helpers
# ---------------------------------------------------------------------------

def cmd_recover(args) -> int:
    archive = getattr(args, "archive", None)
    source_dir = getattr(args, "source_dir", None)
    if bool(archive) == bool(source_dir):
        raise ValidationError("provide exactly one of --archive or --source-dir")
    if getattr(args, "emit_manifest", None):
        manifest = (
            recover_lib.build_manifest_from_zip(archive)
            if archive
            else recover_lib.build_manifest_from_dir(source_dir)
        )
        recover_lib.write_manifest(args.emit_manifest, manifest)
        print(f"Manifest written: {args.emit_manifest} ({len(manifest['entries'])} entries)")
        return 0
    if not args.dest:
        raise ValidationError("--dest is required (or use --emit-manifest to only build a manifest)")
    manifest = recover_lib.load_manifest(args.manifest) if args.manifest else None
    report = recover_lib.recover_files(
        args.dest,
        archive=archive,
        source_dir=source_dir,
        manifest=manifest,
        dry_run=bool(args.dry_run),
    )
    if args.report:
        write_json_atomic(Path(args.report).expanduser(), report)
    if args.json:
        _print_json(report)
    else:
        s = report["summary"]
        mode = "DRY-RUN" if report["dry_run"] else "RECOVERY"
        print(f"LanMigrate {mode}: {report['destination']}")
        print(
            f"  expected={s['expected']} verified={s['present_verified']} missing={s['missing']} "
            f"recovered={s['recovered']} would_recover={s['would_recover']} conflicts={s['conflicts']} "
            f"unrecoverable={s['unrecoverable']} failed={s['failed']} unsafe={s['unsafe_paths']}"
        )
        print(f"  result: {'OK' if s['ok'] else 'INCOMPLETE'}")
        if args.report:
            print(f"  report: {args.report}")
        if not s["ok"]:
            for item in report["files"]:
                if item["status"] in recover_lib.BLOCKING_STATUSES:
                    print(f"  - [{item['status']}] {item['path']}: {item.get('error', '')}", file=sys.stderr)
    return 0 if report["summary"]["ok"] else 3


def cmd_certs_create(args) -> int:
    info = certs_lib.generate_ca_and_server_cert(
        args.out,
        ips=args.ip or [],
        dns_names=args.dns or [],
        force=bool(args.force),
        common_name=args.common_name,
    )
    if args.json:
        _print_json(info)
        return 0
    print(f"TLS files written to: {info['out_dir']}")
    print(f"  CA certificate:      {info['ca_cert']} (share with the client; public)")
    print(f"  CA private key:      {info['ca_key']} (keep private; never share)")
    print(f"  Server certificate:  {info['server_cert']} (full chain: {info['server_fullchain']})")
    print(f"  Server private key:  {info['server_key']} (keep private)")
    print(f"  SAN DNS: {', '.join(info['dns_names'])} | SAN IP: {', '.join(info['ip_addresses'])}")
    print(f"  CA SHA-256 pin:      {info['ca_fingerprint_sha256']}")
    print(f"  Server SHA-256:      {info['server_fingerprint_sha256']}")
    print(f"  Valid until:         {info['valid_until']}")
    print()
    print("Enable TLS on the server:")
    print(f"  lanmigrate server init --tls-cert \"{info['server_fullchain']}\" --tls-key \"{info['server_key']}\"")
    print("Or start it one-off:")
    print(f"  lanmigrate server serve --tls-cert \"{info['server_fullchain']}\" --tls-key \"{info['server_key']}\"")
    print("Configure the destination with the CA certificate:")
    print(f"  lanmigrate client configure --code LMG1-... --ca \"{info['ca_cert']}\"")
    return 0


# ---------------------------------------------------------------------------
# Optional encrypted bundles (token-derived key, 7-Zip CLI)
# ---------------------------------------------------------------------------

def _bundle_config(args) -> str:
    """Use --config explicitly, or pick the server config when --data is given."""
    if getattr(args, "config", None):
        return str(Path(args.config).expanduser())
    if getattr(args, "data", None):
        return str(Path(args.data).expanduser() / "config.json")
    raise LanMigrateError("pass --config <client config or server config.json> (or --data for a server)")


def cmd_bundle_pack(args) -> int:
    result = bundle_lib.pack_bundle(
        args.source,
        args.archive,
        _bundle_config(args),
        sevenzip=args.sevenzip,
        force=bool(args.force),
    )
    if args.json:
        _print_json(result)
    else:
        print(f"Encrypted bundle created: {result['archive']}")
        print(f"  size: {result['bytes']} bytes | sha256: {result['sha256']}")
        print("  AES-256 with encrypted headers; key derived from the LanMigrate token (PBKDF2-HMAC-SHA256).")
    return 0


def cmd_bundle_list(args) -> int:
    result = bundle_lib.list_bundle(args.archive, _bundle_config(args), sevenzip=args.sevenzip)
    if args.json:
        _print_json(result)
    else:
        print(f"Bundle OK: {result['archive']} ({result['bytes']} bytes)")
        for entry in result["entries"]:
            print(f"  {entry.get('Path', '')}")
    return 0


def cmd_bundle_unpack(args) -> int:
    result = bundle_lib.unpack_bundle(
        args.archive,
        args.dest,
        _bundle_config(args),
        sevenzip=args.sevenzip,
        dry_run=bool(args.test),
        force=bool(args.force),
    )
    if args.json:
        _print_json(result)
    elif result.get("dry_run"):
        print(f"Bundle test OK (nothing extracted): {result['archive']}")
    else:
        print(f"Bundle extracted to {result['destination']} ({result['files']} files)")
    return 0


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def _add_data_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data",
        default=None,
        help="server data directory (default: LANMIGRATE_DATA or %%LOCALAPPDATA%%\\LanMigrate\\server)",
    )


def _add_config_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        default=None,
        help="client configuration file (default: LANMIGRATE_CLIENT_CONFIG or %%LOCALAPPDATA%%\\LanMigrate\\client.json)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lanmigrate",
        description="LanMigrate: auditable, offline-first workstation migration over the local network.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    roles = parser.add_subparsers(dest="role", required=True, metavar="{server,client,recover,certs,bundle}")

    # -- server -----------------------------------------------------------
    sp = roles.add_parser("server", help="source-host commands (catalog, HTTP server, request queue, inbox)")
    ssub = sp.add_subparsers(dest="command", required=True, metavar="<command>")

    p = ssub.add_parser("init", help="create the server data directory and access token")
    _add_data_argument(p)
    p.add_argument("--port", type=int, default=None, help="HTTP(S) port to store (default 18870)")
    p.add_argument("--tls-cert", default=None, help="TLS certificate chain PEM (enables HTTPS for serve/connection)")
    p.add_argument("--tls-key", default=None, help="TLS private key PEM (keep private)")
    p.add_argument("--no-tls", action="store_true", help="remove stored TLS settings (plain HTTP)")
    p.set_defaults(func=cmd_server_init)

    p = ssub.add_parser("connection", help="print an LMG1-... connection code (contains the token)")
    _add_data_argument(p)
    p.add_argument("--host", required=True, help="source LAN address the destination can reach, e.g. 192.168.50.10")
    p.add_argument("--https", action="store_true", help="emit an https:// URL even if TLS is not stored in config")
    p.set_defaults(func=cmd_server_connection)

    p = ssub.add_parser("serve", help="start the HTTP(S) API and UDP discovery responder")
    _add_data_argument(p)
    p.add_argument("--host", default=DEFAULT_HOST, help="address to bind (default 0.0.0.0; use 127.0.0.1 for local tests)")
    p.add_argument("--port", type=int, default=None, help="HTTP(S) port (default: value stored by init, 18870)")
    p.add_argument("--discovery-port", type=int, default=None, help=f"UDP discovery port (default {DEFAULT_DISCOVERY_PORT})")
    p.add_argument("--no-discovery", action="store_true", help="disable the UDP discovery responder")
    p.add_argument("--tls-cert", default=None, help="TLS certificate chain PEM (one-off override; enables HTTPS)")
    p.add_argument("--tls-key", default=None, help="TLS private key PEM (one-off override; keep private)")
    p.set_defaults(func=cmd_server_serve)

    p = ssub.add_parser("inbox", help="list files uploaded by clients to the server inbox")
    _add_data_argument(p)
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_server_inbox)

    p = ssub.add_parser("add", help="add a file to the curated catalog (hashes it on the source host)")
    _add_data_argument(p)
    p.add_argument("path", help="file to publish")
    p.add_argument("--id", default=None, help="resource id (default: slug of the file name)")
    p.add_argument("--name", default=None, help="display name (default: file stem)")
    p.add_argument("--description", default="", help="short description shown to the destination")
    p.add_argument("--category", default="other", help="category label (default other)")
    p.add_argument("--copy", action="store_true", help="copy the file into the data store instead of referencing it in place")
    p.add_argument("--allow-sensitive", action="store_true", help="override the guard for names that look like secrets")
    p.add_argument("--json", action="store_true", help="print the catalog entry as JSON")
    p.set_defaults(func=cmd_server_add)

    p = ssub.add_parser("list", help="list catalog resources (refreshing hashes when files changed)")
    _add_data_argument(p)
    p.add_argument("--no-refresh", action="store_true", help="do not stat/hash files; show stored metadata")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_server_list)

    p = ssub.add_parser("remove", help="remove a resource from the catalog")
    _add_data_argument(p)
    p.add_argument("id", help="resource id")
    p.add_argument("--delete-copied", action="store_true", help="also delete the copy stored in the data directory")
    p.set_defaults(func=cmd_server_remove)

    p = ssub.add_parser("requests", help="list requests created by the destination")
    _add_data_argument(p)
    p.add_argument("--status", choices=("pending", "answered", "all"), default="all", help="filter by status")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_server_requests)

    p = ssub.add_parser("reply", help="answer a pending request")
    _add_data_argument(p)
    p.add_argument("request_id", help="request id, e.g. req-20260101-101500-ab12")
    p.add_argument("message", help="reply text (quote it in the shell)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_server_reply)

    # -- client -----------------------------------------------------------
    cp = roles.add_parser("client", help="destination-host commands (configure, list, get, upload, request, await, watch)")
    csub = cp.add_subparsers(dest="command", required=True, metavar="<command>")

    p = csub.add_parser("configure", help="save the connection code as a local client configuration")
    p.add_argument("--code", default=None, help="LMG1-... connection code (or set LANMIGRATE_CODE)")
    p.add_argument("--url", default=None, help="override the server URL embedded in the code")
    p.add_argument("--ca", default=None, help="CA certificate PEM for HTTPS (certificate pinning; saved in the client config)")
    _add_config_argument(p)
    p.add_argument("--no-test", action="store_true", help="save without testing the connection first")
    p.set_defaults(func=cmd_client_configure)

    p = csub.add_parser("ping", help="check that the server is reachable and the token is valid")
    _add_config_argument(p)
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_client_ping)

    p = csub.add_parser("list", help="list the server catalog")
    _add_config_argument(p)
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_client_list)

    p = csub.add_parser("get", help="download a resource with resume support and SHA-256 verification")
    _add_config_argument(p)
    p.add_argument("resource_id", help="resource id from 'lanmigrate client list'")
    p.add_argument("--dest", default="downloads", help="destination directory (default ./downloads)")
    p.add_argument("--output", default=None, help="exact output file path (overrides --dest)")
    p.add_argument("--no-resume", dest="resume", action="store_false", help="ignore any existing .part file and start over")
    p.add_argument("--force", action="store_true", help="replace an existing destination file with different content")
    p.add_argument("--quiet", action="store_true", help="suppress progress messages")
    p.set_defaults(func=cmd_client_get)

    p = csub.add_parser("upload", help="upload a local file to the server inbox (PUT /api/inbox/<name>)")
    _add_config_argument(p)
    p.add_argument("path", help="local file to upload")
    p.add_argument("--name", default=None, help="name stored in the server inbox (default: source file name)")
    p.add_argument("--overwrite", action="store_true", help="replace an existing inbox file with the same name")
    p.add_argument("--quiet", action="store_true", help="suppress progress messages")
    p.add_argument("--json", action="store_true", help="print the server response as JSON")
    p.set_defaults(func=cmd_client_upload)

    p = csub.add_parser("request", help="create a request for the source-side operator or agent")
    _add_config_argument(p)
    p.add_argument("message", help="request text (quote it in the shell)")
    p.add_argument("--from", "--sender", dest="sender", default="", help="sender label, e.g. agent-dest")
    p.add_argument("--category", default="general", help="request category (default general)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_client_request)

    p = csub.add_parser("await", help="wait until a request is answered")
    _add_config_argument(p)
    p.add_argument("request_id", help="request id returned by 'client request'")
    p.add_argument("--timeout", type=float, default=600.0, help="seconds to wait (0 = forever; default 600)")
    p.add_argument("--interval", type=float, default=3.0, help="polling interval in seconds (default 3)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_client_await)

    p = csub.add_parser("watch", help="print new pending requests (for a destination agent or terminal)")
    _add_config_argument(p)
    p.add_argument("--interval", type=float, default=3.0, help="polling interval in seconds (default 3)")
    p.add_argument("--timeout", type=float, default=1800.0, help="seconds to watch (0 = forever; default 1800)")
    p.add_argument("--once", action="store_true", help="print unseen pending requests once and exit")
    p.add_argument("--state", default=None, help="file remembering seen request ids (default next to the client config)")
    p.set_defaults(func=cmd_client_watch)

    p = csub.add_parser("discover", help="find LanMigrate servers on the local network via UDP broadcast")
    p.add_argument("--timeout", type=float, default=3.0, help="seconds to wait for replies (default 3)")
    p.add_argument("--port", type=int, default=DEFAULT_DISCOVERY_PORT, help=f"UDP discovery port (default {DEFAULT_DISCOVERY_PORT})")
    p.add_argument("--target", default="255.255.255.255", help="broadcast or unicast target (default 255.255.255.255)")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_client_discover)

    # -- recover (long-path aware, non-destructive recovery) --------------
    rp = roles.add_parser(
        "recover",
        help="recover files missing after a failed extraction (long paths, SHA-256, dry-run, report)",
    )
    rp.add_argument("--archive", default=None, help="source ZIP archive containing the expected files")
    rp.add_argument("--source-dir", default=None, help="source directory containing the expected files (instead of --archive)")
    rp.add_argument("--dest", default=None, help="destination directory to inspect/recover (not created in --dry-run)")
    rp.add_argument("--manifest", default=None, help="manifest JSON (path, size, sha256); generated from the source if omitted")
    rp.add_argument("--emit-manifest", default=None, help="write a manifest JSON from the source and exit (no recovery)")
    rp.add_argument("--dry-run", action="store_true", help="identify missing files and print the plan without writing")
    rp.add_argument("--report", default=None, help="write the recovery report as JSON to this path")
    rp.add_argument("--json", action="store_true", help="print the full report JSON to stdout")
    rp.set_defaults(func=cmd_recover)

    # -- certs (optional TLS certificate helper; needs 'cryptography') ----
    kp = roles.add_parser("certs", help="optional TLS certificate helper (local CA + server certificate)")
    ksub = kp.add_subparsers(dest="command", required=True, metavar="<command>")
    p = ksub.add_parser("create", help="create a local CA and a server certificate/key pair (PEM)")
    p.add_argument("--out", required=True, help="output directory for ca.crt/ca.key/server.crt/server.key")
    p.add_argument("--ip", action="append", default=[], help="IP SAN to include (repeatable; 127.0.0.1 is always included)")
    p.add_argument("--dns", action="append", default=[], help="DNS SAN to include (repeatable; hostname/localhost always included)")
    p.add_argument("--common-name", default=None, help="certificate common name (default: this machine's hostname)")
    p.add_argument("--force", action="store_true", help="overwrite existing certificate files")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_certs_create)

    # -- bundle (optional: AES-256 7z with a token-derived key; needs 7z CLI) --
    bp = roles.add_parser("bundle", help="optional encrypted 7z bundles (AES-256, key derived from the LanMigrate token)")
    bsub = bp.add_subparsers(dest="command", required=True, metavar="<command>")

    def _add_bundle_config(p):
        p.add_argument("--config", default=None, help="client config or server config.json holding the token (key source)")
        p.add_argument("--data", default=None, help="server data directory (uses <data>/config.json as the key source)")
        p.add_argument("--sevenzip", default=None, help="path to the 7z executable (default: auto-detect)")

    p = bsub.add_parser("pack", help="create an AES-256 7z bundle (encrypted headers) from a file or directory")
    _add_bundle_config(p)
    p.add_argument("source", help="file or directory to pack")
    p.add_argument("archive", help="output .7z path")
    p.add_argument("--force", action="store_true", help="overwrite an existing archive")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_bundle_pack)

    p = bsub.add_parser("list", help="test and list an encrypted bundle (needs the matching token config)")
    _add_bundle_config(p)
    p.add_argument("archive", help=".7z bundle path")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_bundle_list)

    p = bsub.add_parser("unpack", help="test or extract an encrypted bundle into a destination directory")
    _add_bundle_config(p)
    p.add_argument("archive", help=".7z bundle path")
    p.add_argument("dest", help="destination directory")
    p.add_argument("--test", action="store_true", help="only test integrity/key; extract nothing")
    p.add_argument("--force", action="store_true", help="extract into a non-empty destination")
    p.add_argument("--json", action="store_true", help="print JSON")
    p.set_defaults(func=cmd_bundle_unpack)

    return parser


def main(argv=None) -> int:
    configure_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args) or 0)
    except LanMigrateError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
