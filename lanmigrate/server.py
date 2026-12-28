"""Source-host server: curated catalog, HTTP API, request queue, UDP discovery."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .common import (
    DEFAULT_DISCOVERY_PORT,
    DEFAULT_HOST,
    DEFAULT_PORT,
    DISCOVERY_MAGIC,
    DOWNLOAD_CHUNK,
    MAX_BODY_BYTES,
    MAX_MESSAGE_BYTES,
    MAX_UPLOAD_BYTES,
    REQUEST_ID_RE,
    RESOURCE_ID_RE,
    SERVICE,
    VERSION,
    LanMigrateError,
    NotFoundError,
    ValidationError,
    clean_text,
    create_server_ssl_context,
    is_sensitive_path,
    make_connection_code,
    now_iso,
    read_json,
    safe_filename,
    sha256_file,
    slugify,
    write_json_atomic,
)

_catalog_lock = threading.RLock()
_requests_lock = threading.RLock()
_log_lock = threading.Lock()


class PayloadTooLarge(ValidationError):
    """Request body is larger than MAX_BODY_BYTES (maps to HTTP 413)."""


class ConflictError(ValidationError):
    """Resource state conflict, e.g. an inbox file that already exists (HTTP 409)."""


# ---------------------------------------------------------------------------
# Data directory, configuration and logging
# ---------------------------------------------------------------------------

def ensure_structure(data) -> None:
    data = Path(data)
    for sub in ("files", "requests", "inbox", "log"):
        (data / sub).mkdir(parents=True, exist_ok=True)


def ensure_config(data, port: int | None = None, tls_cert=None, tls_key=None, clear_tls: bool = False) -> dict:
    """Create config.json on first use and return the effective configuration.

    tls_cert/tls_key store optional TLS PEM paths (absolute) so that ``serve``
    and ``connection`` default to HTTPS. Pass clear_tls=True to remove them.
    """
    data = Path(data)
    ensure_structure(data)
    cfg_path = data / "config.json"
    existing = read_json(cfg_path, None) if cfg_path.exists() else None
    cfg = dict(existing) if isinstance(existing, dict) else {}
    if not cfg.get("token"):
        cfg["token"] = secrets.token_urlsafe(24)
    if not cfg.get("created_at"):
        cfg["created_at"] = now_iso()
    if port is not None:
        port = int(port)
        if not (0 <= port < 65536):
            raise ValidationError("port must be between 0 and 65535")
        cfg["port"] = port
    elif not isinstance(cfg.get("port"), int):
        cfg["port"] = DEFAULT_PORT
    if clear_tls:
        cfg.pop("tls_cert", None)
        cfg.pop("tls_key", None)
    elif tls_cert is not None or tls_key is not None:
        if not tls_cert or not tls_key:
            raise ValidationError("both --tls-cert and --tls-key are required")
        cert_path = Path(tls_cert).expanduser().resolve()
        key_path = Path(tls_key).expanduser().resolve()
        if not cert_path.is_file():
            raise ValidationError(f"TLS certificate not found: {cert_path}")
        if not key_path.is_file():
            raise ValidationError(f"TLS private key not found: {key_path}")
        cfg["tls_cert"] = str(cert_path)
        cfg["tls_key"] = str(key_path)
    cfg["service"] = SERVICE
    cfg["version"] = VERSION
    if existing != cfg:
        write_json_atomic(cfg_path, cfg)
        try:
            os.chmod(cfg_path, 0o600)
        except OSError:
            pass
    return cfg


def connection_code(cfg: dict, host: str, scheme: str | None = None) -> str:
    """Build the LMG1-... code for a reachable source-host address."""
    if scheme is None:
        scheme = "https" if cfg.get("tls_cert") and cfg.get("tls_key") else "http"
    if scheme not in ("http", "https"):
        raise ValidationError("scheme must be 'http' or 'https'")
    return make_connection_code(f"{scheme}://{host}:{cfg['port']}", cfg["token"])


def append_log(data, line: str) -> None:
    """Append a line to <data>/log/server.log. Never pass tokens or payloads."""
    try:
        with _log_lock:
            log_path = Path(data) / "log" / "server.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(f"{now_iso()} {line}\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------

def _catalog_path(data) -> Path:
    return Path(data) / "catalog.json"


def _entry_path(data, entry: dict) -> Path:
    stored = entry.get("stored")
    if stored:
        return Path(data) / "files" / str(stored)
    return Path(str(entry.get("path", "")))


def _public_entry(entry: dict) -> dict:
    out = {
        "id": entry.get("id"),
        "name": entry.get("name"),
        "filename": entry.get("filename"),
        "description": entry.get("description", ""),
        "category": entry.get("category", "other"),
        "size": entry.get("size"),
        "sha256": entry.get("sha256"),
        "added_at": entry.get("added_at"),
        "available": bool(entry.get("available", False)),
    }
    if entry.get("error"):
        out["error"] = entry["error"]
    return out


def refresh_entry(data, entry: dict, force_hash: bool = False) -> dict:
    """Check the file on disk and recompute its hash only when it changed.

    Callers must hold _catalog_lock.
    """
    path = _entry_path(data, entry)
    try:
        if not path.is_file():
            raise FileNotFoundError(str(path))
        st = path.stat()
    except OSError:
        entry["available"] = False
        entry["error"] = "file missing on source host"
        return entry
    needs_hash = (
        force_hash
        or not entry.get("sha256")
        or entry.get("size") != st.st_size
        or entry.get("mtime_ns") != st.st_mtime_ns
    )
    if needs_hash:
        entry["sha256"] = sha256_file(path)
        entry["size"] = st.st_size
        entry["mtime_ns"] = st.st_mtime_ns
    entry["available"] = True
    entry.pop("error", None)
    return entry


def add_resource(
    data,
    source,
    resource_id: str | None = None,
    name: str | None = None,
    description: str = "",
    category: str = "other",
    copy: bool = False,
    allow_sensitive: bool = False,
) -> dict:
    """Add a file to the curated catalog and return its public entry."""
    data = Path(data)
    ensure_structure(data)
    source = Path(source).expanduser()
    if not source.is_file():
        raise NotFoundError(f"file not found: {source}")
    if is_sensitive_path(source) and not allow_sensitive:
        raise ValidationError(
            "refusing to publish a file whose name looks like a credential or secret; "
            "put secrets inside an AES-256 encrypted archive (see docs/security-model.md) "
            "or pass --allow-sensitive to override deliberately"
        )
    filename = safe_filename(source.name)
    category_slug = slugify(category or "other", 32, fallback="other") or "other"
    description = clean_text(description or "", 2000)
    display_name = clean_text(name or source.stem or source.name, 200) or source.name

    with _catalog_lock:
        catalog = read_json(_catalog_path(data), [])
        if not isinstance(catalog, list):
            raise LanMigrateError("catalog.json is corrupted (expected a JSON list)")
        taken = {str(item.get("id")) for item in catalog if isinstance(item, dict)}

        if resource_id is not None:
            rid = str(resource_id).strip().lower()
            if not RESOURCE_ID_RE.match(rid):
                raise ValidationError(
                    "invalid resource id (use 1-64 characters: a-z, 0-9, '.', '_' or '-')"
                )
            if rid in taken:
                raise ValidationError(f"resource id already exists: {rid}")
        else:
            base = slugify(source.stem, 48, fallback="resource")
            rid = base
            counter = 2
            while rid in taken:
                suffix = f"-{counter}"
                rid = base[: 64 - len(suffix)] + suffix
                counter += 1

        entry = {
            "id": rid,
            "name": display_name,
            "filename": filename,
            "description": description,
            "category": category_slug,
            "added_at": now_iso(),
        }
        if copy:
            stored_name = f"{rid}__{filename}"
            dest = data / "files" / stored_name
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(source, dest)
            except OSError as exc:
                raise LanMigrateError(f"cannot copy {source.name} into the data store: {exc}") from exc
            entry["stored"] = stored_name
        else:
            entry["path"] = str(source.resolve())
        refresh_entry(data, entry, force_hash=True)
        catalog.append(entry)
        write_json_atomic(_catalog_path(data), catalog)
        return _public_entry(entry)


def list_resources(data, refresh: bool = True) -> list[dict]:
    """Return the public catalog, optionally refreshing sizes and hashes."""
    data = Path(data)
    ensure_structure(data)
    with _catalog_lock:
        catalog = read_json(_catalog_path(data), [])
        if not isinstance(catalog, list):
            raise LanMigrateError("catalog.json is corrupted (expected a JSON list)")
        changed = False
        entries = [item for item in catalog if isinstance(item, dict) and item.get("id")]
        if refresh:
            for entry in entries:
                before = json.dumps(entry, sort_keys=True)
                refresh_entry(data, entry)
                if json.dumps(entry, sort_keys=True) != before:
                    changed = True
        if changed:
            write_json_atomic(_catalog_path(data), catalog)
        return [_public_entry(entry) for entry in entries]


def _find_entry_unlocked(data, resource_id: str, refresh: bool, force_hash: bool = False):
    catalog = read_json(_catalog_path(data), [])
    if not isinstance(catalog, list):
        raise LanMigrateError("catalog.json is corrupted (expected a JSON list)")
    changed = False
    found = None
    for entry in catalog:
        if isinstance(entry, dict) and entry.get("id") == resource_id:
            if refresh:
                before = json.dumps(entry, sort_keys=True)
                refresh_entry(data, entry, force_hash=force_hash)
                changed = json.dumps(entry, sort_keys=True) != before
            found = entry
            break
    if changed:
        write_json_atomic(_catalog_path(data), catalog)
    if found is None:
        raise NotFoundError(f"resource not found: {resource_id}")
    return found


def get_resource(data, resource_id: str, refresh: bool = True) -> dict:
    """Return one public catalog entry."""
    data = Path(data)
    ensure_structure(data)
    with _catalog_lock:
        return _public_entry(_find_entry_unlocked(data, resource_id, refresh))


def _get_internal_entry(data, resource_id: str) -> dict:
    """Return a fresh copy of the internal entry (includes local path)."""
    data = Path(data)
    ensure_structure(data)
    with _catalog_lock:
        entry = _find_entry_unlocked(data, resource_id, refresh=True)
        return dict(entry)


def remove_resource(data, resource_id: str, delete_copied: bool = False) -> dict:
    """Remove a resource from the catalog and optionally delete its stored copy."""
    data = Path(data)
    ensure_structure(data)
    with _catalog_lock:
        catalog = read_json(_catalog_path(data), [])
        if not isinstance(catalog, list):
            raise LanMigrateError("catalog.json is corrupted (expected a JSON list)")
        entry = None
        remaining = []
        for item in catalog:
            if isinstance(item, dict) and item.get("id") == resource_id and entry is None:
                entry = item
            else:
                remaining.append(item)
        if entry is None:
            raise NotFoundError(f"resource not found: {resource_id}")
        write_json_atomic(_catalog_path(data), remaining)
        stored = entry.get("stored")
        if delete_copied and stored:
            try:
                (data / "files" / str(stored)).unlink()
            except OSError:
                pass
        return _public_entry(entry)


# ---------------------------------------------------------------------------
# Request queue (agent-to-agent messages)
# ---------------------------------------------------------------------------

def _requests_dir(data) -> Path:
    return Path(data) / "requests"


def _request_path(data, request_id: str) -> Path:
    return _requests_dir(data) / f"{request_id}.json"


def _validate_request_id(request_id: str) -> str:
    request_id = str(request_id or "").strip().lower()
    if not REQUEST_ID_RE.match(request_id):
        raise NotFoundError(f"request not found: {request_id}")
    return request_id


def _message_bytes(text: str) -> int:
    return len(text.encode("utf-8"))


def new_request(data, message: str, sender: str = "", category: str = "general") -> dict:
    """Create a pending request from the destination side."""
    data = Path(data)
    ensure_structure(data)
    if not isinstance(message, str):
        raise ValidationError("message must be a string")
    message = clean_text(message, MAX_MESSAGE_BYTES)
    if not message:
        raise ValidationError("message must not be empty")
    if _message_bytes(message) > MAX_MESSAGE_BYTES:
        raise ValidationError(f"message exceeds {MAX_MESSAGE_BYTES} bytes")
    sender = clean_text(sender or "", 80) or "unknown"
    category_slug = slugify(category or "general", 32, fallback="general") or "general"

    with _requests_lock:
        request_id = ""
        for _ in range(50):
            stamp = time.strftime("%Y%m%d-%H%M%S")
            candidate = f"req-{stamp}-{secrets.token_hex(2)}"
            if not _request_path(data, candidate).exists():
                request_id = candidate
                break
        if not request_id:
            raise LanMigrateError("could not allocate a unique request id")
        ts = now_iso()
        req = {
            "id": request_id,
            "created_at": ts,
            "updated_at": ts,
            "status": "pending",
            "sender": sender,
            "category": category_slug,
            "message": message,
            "reply": None,
            "answered_at": None,
        }
        write_json_atomic(_request_path(data, request_id), req)
        return req


def get_request(data, request_id: str) -> dict:
    data = Path(data)
    request_id = _validate_request_id(request_id)
    path = _request_path(data, request_id)
    req = read_json(path, None) if path.exists() else None
    if not isinstance(req, dict):
        raise NotFoundError(f"request not found: {request_id}")
    return req


def list_requests(data, status: str = "all") -> list[dict]:
    """List requests, oldest first. status: 'pending', 'answered' or 'all'."""
    data = Path(data)
    status = (status or "all").strip().lower()
    if status not in ("pending", "answered", "all"):
        raise ValidationError("status must be 'pending', 'answered' or 'all'")
    directory = _requests_dir(data)
    items: list[dict] = []
    if directory.is_dir():
        for path in directory.glob("req-*.json"):
            try:
                req = read_json(path, None)
            except LanMigrateError:
                continue
            if isinstance(req, dict) and req.get("id"):
                if status == "all" or req.get("status") == status:
                    items.append(req)
    items.sort(key=lambda r: (str(r.get("created_at", "")), str(r.get("id", ""))))
    return items


def reply_request(data, request_id: str, message: str) -> dict:
    """Answer a pending request. The source-side operator or agent calls this."""
    data = Path(data)
    ensure_structure(data)
    if not isinstance(message, str):
        raise ValidationError("message must be a string")
    message = clean_text(message, MAX_MESSAGE_BYTES)
    if not message:
        raise ValidationError("message must not be empty")
    if _message_bytes(message) > MAX_MESSAGE_BYTES:
        raise ValidationError(f"message exceeds {MAX_MESSAGE_BYTES} bytes")
    request_id = _validate_request_id(request_id)
    with _requests_lock:
        req = get_request(data, request_id)
        ts = now_iso()
        req["reply"] = message
        req["status"] = "answered"
        req["answered_at"] = ts
        req["updated_at"] = ts
        write_json_atomic(_request_path(data, request_id), req)
        return req


# ---------------------------------------------------------------------------
# Inbox (authenticated uploads from the destination)
# ---------------------------------------------------------------------------

def _inbox_dir(data) -> Path:
    return Path(data) / "inbox"


def list_inbox(data) -> list[dict]:
    """List files received via PUT /api/inbox/<name> (oldest first by name)."""
    data = Path(data)
    ensure_structure(data)
    items: list[dict] = []
    directory = _inbox_dir(data)
    for path in sorted(directory.iterdir(), key=lambda p: p.name.lower()):
        try:
            if not path.is_file() or path.name.endswith(".part") or path.name.startswith("."):
                continue
            st = path.stat()
        except OSError:
            continue
        items.append(
            {
                "name": path.name,
                "size": st.st_size,
                "modified_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(st.st_mtime)),
            }
        )
    return items


def _valid_inbox_name(name: str) -> bool:
    if not name or len(name) > 200 or name in (".", "..") or name.startswith("."):
        return False
    if "/" in name or "\\" in name or "\x00" in name:
        return False
    return safe_filename(name) == name


# ---------------------------------------------------------------------------
# HTTP API
# ---------------------------------------------------------------------------

def parse_range_header(value: str, size: int):
    """Parse a single HTTP byte range.

    Returns None (no range), (start, end) or the string "invalid".
    """
    if not value:
        return None
    value = value.strip()
    if not value.lower().startswith("bytes="):
        return "invalid"
    spec = value[6:].strip()
    if "," in spec or "-" not in spec:
        return "invalid"
    first, _, last = spec.partition("-")
    first, last = first.strip(), last.strip()
    if not first and not last:
        return "invalid"
    if size <= 0:
        return "invalid"
    if not first:
        if not last.isdigit():
            return "invalid"
        suffix = int(last)
        if suffix <= 0:
            return "invalid"
        return max(0, size - suffix), size - 1
    if not first.isdigit():
        return "invalid"
    start = int(first)
    if start >= size:
        return "invalid"
    if last:
        if not last.isdigit():
            return "invalid"
        end = int(last)
        if end < start:
            return "invalid"
        end = min(end, size - 1)
    else:
        end = size - 1
    return start, end


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"LanMigrate/{VERSION}"
    sys_version = ""

    @property
    def app(self) -> dict:
        return self.server.app  # type: ignore[attr-defined]

    # -- logging ---------------------------------------------------------
    def log_message(self, fmt, *args):  # noqa: A003 - stdlib signature
        append_log(self.app["data"], f"{self.address_string()} {fmt % args}")

    # -- helpers ---------------------------------------------------------
    def _authorized(self) -> bool:
        token = ""
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
        if not token:
            token = self.headers.get("X-LanMigrate-Token", "").strip()
        expected = str(self.app["token"])
        return bool(token) and hmac.compare_digest(token.encode("utf-8"), expected.encode("utf-8"))

    def _require_auth(self) -> bool:
        if self._authorized():
            return True
        self.close_connection = True
        self._send_json(
            401,
            {"ok": False, "error": "authentication required"},
            extra={"WWW-Authenticate": 'Bearer realm="lanmigrate"'},
        )
        return False

    def _send_json(self, status: int, obj: dict, extra: dict | None = None) -> None:
        try:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError):
            body = json.dumps({"ok": False, "error": "internal serialization error"}).encode("utf-8")
            status = 500
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            if self.close_connection:
                self.send_header("Connection", "close")
            for key, val in (extra or {}).items():
                self.send_header(key, val)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            self.close_connection = True

    def _send_error_json(self, status: int, message: str, extra: dict | None = None) -> None:
        self._send_json(status, {"ok": False, "error": message}, extra=extra)

    def _read_json_body(self) -> dict:
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self.close_connection = True
            raise ValidationError("Content-Length header is required")
        try:
            length = int(length_header)
        except ValueError:
            self.close_connection = True
            raise ValidationError("invalid Content-Length header") from None
        if length < 0:
            self.close_connection = True
            raise ValidationError("invalid Content-Length header")
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            raise PayloadTooLarge(f"request body exceeds {MAX_BODY_BYTES} bytes")
        raw = self.rfile.read(length) if length else b""
        if len(raw) != length:
            self.close_connection = True
            raise ValidationError("incomplete request body")
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ValidationError("request body must be valid UTF-8 JSON") from None
        if not isinstance(obj, dict):
            raise ValidationError("request body must be a JSON object")
        return obj

    def _run(self, func) -> None:
        try:
            func()
        except PayloadTooLarge as exc:
            self._send_error_json(413, str(exc))
        except ConflictError as exc:
            self._send_error_json(409, str(exc))
        except NotFoundError as exc:
            self._send_error_json(404, str(exc))
        except ValidationError as exc:
            self._send_error_json(400, str(exc))
        except LanMigrateError as exc:
            self._send_error_json(400, str(exc))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            self.close_connection = True
        except Exception:
            append_log(self.app["data"], "ERROR " + traceback.format_exc().replace("\n", " | "))
            self.close_connection = True
            self._send_error_json(500, "internal server error")

    # -- routing ---------------------------------------------------------
    def do_GET(self):  # noqa: N802 - stdlib naming
        self._run(self._route_get)

    def do_POST(self):  # noqa: N802 - stdlib naming
        self._run(self._route_post)

    def do_PUT(self):  # noqa: N802 - stdlib naming
        self._run(self._route_put)

    def _method_not_allowed(self):
        self.close_connection = True
        self._send_json(
            405,
            {"ok": False, "error": "method not allowed"},
            extra={"Allow": "GET, POST, PUT"},
        )

    do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = _method_not_allowed

    def _route_get(self) -> None:
        if not self._require_auth():
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        data = self.app["data"]

        if path == "/api/ping":
            self._send_json(200, {"ok": True, "service": SERVICE, "version": VERSION, "time": now_iso()})
            return

        if path == "/api/catalog":
            self._send_json(
                200,
                {"ok": True, "service": SERVICE, "version": VERSION, "resources": list_resources(data)},
            )
            return

        if path == "/api/inbox":
            self._send_json(
                200,
                {"ok": True, "service": SERVICE, "version": VERSION, "files": list_inbox(data)},
            )
            return

        match = re.fullmatch(r"/api/catalog/([^/]+)/download", path)
        if match:
            resource_id = urllib.parse.unquote(match.group(1))
            entry = _get_internal_entry(data, resource_id)
            if not entry.get("available"):
                raise NotFoundError(entry.get("error") or "resource file is missing on the source host")
            self._serve_download(entry)
            return

        match = re.fullmatch(r"/api/catalog/([^/]+)", path)
        if match:
            resource_id = urllib.parse.unquote(match.group(1))
            self._send_json(200, {"ok": True, "resource": get_resource(data, resource_id)})
            return

        if path == "/api/requests":
            status = (query.get("status") or ["pending"])[0]
            self._send_json(200, {"ok": True, "requests": list_requests(data, status)})
            return

        match = re.fullmatch(r"/api/requests/([^/]+)", path)
        if match:
            request_id = urllib.parse.unquote(match.group(1))
            self._send_json(200, {"ok": True, "request": get_request(data, request_id)})
            return

        raise NotFoundError("unknown endpoint")

    def _route_post(self) -> None:
        if not self._require_auth():
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        data = self.app["data"]

        if path == "/api/requests":
            body = self._read_json_body()
            req = new_request(
                data,
                message=body.get("message"),
                sender=body.get("from") or body.get("sender") or "",
                category=body.get("category") or "general",
            )
            self._send_json(201, {"ok": True, "request": req})
            return

        match = re.fullmatch(r"/api/requests/([^/]+)/reply", path)
        if match:
            request_id = urllib.parse.unquote(match.group(1))
            body = self._read_json_body()
            req = reply_request(data, request_id, body.get("message"))
            self._send_json(200, {"ok": True, "request": req})
            return

        raise NotFoundError("unknown endpoint")

    def _route_put(self) -> None:
        if not self._require_auth():
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        data = self.app["data"]

        match = re.fullmatch(r"/api/inbox/([^/]+)", path)
        if not match:
            raise NotFoundError("unknown endpoint")
        name = urllib.parse.unquote(match.group(1))
        if not _valid_inbox_name(name):
            raise ValidationError("invalid file name for the inbox")
        overwrite = (query.get("overwrite") or ["0"])[0] in ("1", "true", "yes")

        length_header = self.headers.get("Content-Length")
        if length_header is None:
            self.close_connection = True
            raise ValidationError("Content-Length header is required")
        try:
            length = int(length_header)
        except ValueError:
            self.close_connection = True
            raise ValidationError("invalid Content-Length header") from None
        if length < 0:
            self.close_connection = True
            raise ValidationError("invalid Content-Length header")
        if length > MAX_UPLOAD_BYTES:
            self.close_connection = True
            raise PayloadTooLarge(f"upload exceeds {MAX_UPLOAD_BYTES} bytes")

        expected_sha = (self.headers.get("X-Checksum-Sha256") or "").strip().lower()
        if expected_sha and not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
            raise ValidationError("X-Checksum-Sha256 must be 64 hex characters")

        inbox = _inbox_dir(data)
        inbox.mkdir(parents=True, exist_ok=True)
        dest = inbox / name
        if dest.exists() and not overwrite:
            self.close_connection = True
            raise ConflictError(f"file already exists in inbox: {name} (use overwrite)")

        # Unique hidden temp file so concurrent uploads of the same name cannot interleave.
        part = inbox / f".{secrets.token_hex(8)}.part"
        digest = hashlib.sha256()
        received = 0
        existed_before = dest.exists()
        try:
            with open(part, "wb") as fh:
                remaining = length
                while remaining > 0:
                    block = self.rfile.read(min(DOWNLOAD_CHUNK, remaining))
                    if not block:
                        break
                    fh.write(block)
                    digest.update(block)
                    received += len(block)
                    remaining -= len(block)
            if received != length:
                raise IOError(f"incomplete upload ({received} of {length} bytes)")
            actual_sha = digest.hexdigest()
            if expected_sha and actual_sha != expected_sha:
                raise ValidationError("uploaded bytes do not match X-Checksum-Sha256")
            if dest.exists() and not overwrite:
                raise ConflictError(f"file already exists in inbox: {name} (use overwrite)")
            os.replace(part, dest)
        except Exception as exc:
            try:
                part.unlink()
            except OSError:
                pass
            if isinstance(exc, LanMigrateError):
                raise
            if isinstance(exc, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
                self.close_connection = True
                return
            append_log(data, f"upload error for {name}: {exc}")
            raise LanMigrateError(f"upload failed: {exc}") from exc

        append_log(data, f"inbox upload from {self.address_string()}: {name} ({received} bytes, sha256 {actual_sha[:16]})")
        self._send_json(
            201,
            {
                "ok": True,
                "name": name,
                "size": received,
                "sha256": actual_sha,
                "overwritten": existed_before,
            },
        )

    # -- file download ---------------------------------------------------
    def _serve_download(self, entry: dict) -> None:
        data_dir = self.app["data"]
        path = _entry_path(data_dir, entry)
        size = int(entry.get("size") or 0)
        sha256 = str(entry.get("sha256") or "")
        byte_range = None
        range_header = self.headers.get("Range")
        if range_header:
            parsed_range = parse_range_header(range_header, size)
            if parsed_range == "invalid":
                try:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    self.close_connection = True
                return
            if parsed_range is not None:
                byte_range = parsed_range

        if byte_range is None:
            start, end = 0, size - 1
        else:
            start, end = byte_range
        length = max(0, end - start + 1) if size > 0 else 0
        filename = str(entry.get("filename") or entry.get("id") or "file")
        ascii_name = filename.encode("ascii", "replace").decode("ascii").replace('"', "_").replace("\\", "_")
        quoted = urllib.parse.quote(filename, safe="")

        try:
            self.send_response(206 if byte_range is not None else 200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(length))
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Cache-Control", "no-store")
            self.send_header("ETag", f'"{sha256}"')
            self.send_header("X-Checksum-Sha256", sha256)
            self.send_header(
                "Content-Disposition",
                f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quoted}",
            )
            if byte_range is not None:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            self.close_connection = True
            return

        if length == 0:
            return
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    block = fh.read(min(DOWNLOAD_CHUNK, remaining))
                    if not block:
                        break
                    self.wfile.write(block)
                    remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            # Client cancelled or the file changed while streaming; close cleanly.
            self.close_connection = True


class LanMigrateServer(ThreadingHTTPServer):
    """Threading HTTP server carrying the app context in .app."""

    daemon_threads = True
    # On Windows SO_REUSEADDR allows two processes to bind the same port; do not.
    allow_reuse_address = os.name != "nt"


# ---------------------------------------------------------------------------
# UDP discovery responder
# ---------------------------------------------------------------------------

class DiscoveryResponder:
    """Answers LANMIGRATE-DISCOVER-V1 datagrams with the HTTP(S) port."""

    def __init__(self, answer_port: int, host: str = "", port: int = DEFAULT_DISCOVERY_PORT, tls: bool = False):
        self.answer_port = int(answer_port)
        self.tls = bool(tls)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((host, int(port)))
        self.port = self.sock.getsockname()[1]
        self.sock.settimeout(0.5)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="lanmigrate-discovery", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        payload = json.dumps(
            {"service": SERVICE, "version": VERSION, "port": self.answer_port, "tls": self.tls},
            separators=(",", ":"),
        ).encode("utf-8")
        while not self._stop.is_set():
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            if data.strip() != DISCOVERY_MAGIC:
                continue
            try:
                self.sock.sendto(payload, addr)
            except OSError:
                continue

    def stop(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass
        self._thread.join(timeout=2.0)


def create_server(
    data,
    host: str = DEFAULT_HOST,
    port: int | None = None,
    discovery: bool = True,
    discovery_port: int | None = None,
    tls_cert=None,
    tls_key=None,
) -> LanMigrateServer:
    """Create (but do not start) the HTTP(S) server and optional discovery responder.

    TLS is enabled when *tls_cert* and *tls_key* are supplied or stored in the
    server configuration (``server init --tls-cert ... --tls-key ...``).
    """
    data = Path(data)
    cfg = ensure_config(data)
    listen_port = int(port if port is not None else cfg["port"])
    dport = int(discovery_port if discovery_port is not None else DEFAULT_DISCOVERY_PORT)

    cert = tls_cert if tls_cert is not None else cfg.get("tls_cert")
    key = tls_key if tls_key is not None else cfg.get("tls_key")
    if bool(cert) != bool(key):
        raise ValidationError("both tls_cert and tls_key are required to enable TLS")

    httpd = LanMigrateServer((host, listen_port), _Handler)
    httpd.app = {"data": data, "token": cfg["token"], "config": cfg}  # type: ignore[attr-defined]
    httpd.discovery = None  # type: ignore[attr-defined]
    httpd.discovery_error = None  # type: ignore[attr-defined]
    httpd.tls = False  # type: ignore[attr-defined]
    httpd.scheme = "http"  # type: ignore[attr-defined]
    if cert and key:
        ctx = create_server_ssl_context(cert, key)
        httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
        httpd.tls = True  # type: ignore[attr-defined]
        httpd.scheme = "https"  # type: ignore[attr-defined]
    actual_port = httpd.server_address[1]

    if discovery:
        try:
            responder = DiscoveryResponder(actual_port, host="", port=dport, tls=bool(cert and key))
            responder.start()
            httpd.discovery = responder  # type: ignore[attr-defined]
        except OSError as exc:
            httpd.discovery_error = str(exc)  # type: ignore[attr-defined]
            append_log(data, f"discovery responder could not bind UDP {dport}: {exc}")

    append_log(
        data,
        f"listening on {host}:{actual_port} scheme={'https' if cert and key else 'http'} "
        f"(discovery={'on' if httpd.discovery else 'off'})",
    )
    return httpd
