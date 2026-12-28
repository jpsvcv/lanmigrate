"""Shared constants and helpers for LanMigrate.

Everything here is standard-library only so the toolkit runs on a clean
Windows installation with nothing more than Python 3.10+.
"""
from __future__ import annotations

import base64
import datetime as _dt
import hashlib
import json
import os
import re
import socket
import ssl
import sys
import tempfile
import unicodedata
import urllib.parse
from pathlib import Path

SERVICE = "lanmigrate"
VERSION = "1.1.0"

DEFAULT_PORT = 18870
DEFAULT_DISCOVERY_PORT = 18871
DEFAULT_HOST = "0.0.0.0"
DISCOVERY_MAGIC = b"LANMIGRATE-DISCOVER-V1"
CONNECTION_PREFIX = "LMG1-"

MAX_MESSAGE_BYTES = 16 * 1024
MAX_BODY_BYTES = 64 * 1024
HASH_CHUNK = 1024 * 1024
DOWNLOAD_CHUNK = 256 * 1024
MAX_UPLOAD_BYTES = 1024 * 1024 * 1024

RESOURCE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
REQUEST_ID_RE = re.compile(r"^req-\d{8}-\d{6}-[0-9a-f]{4}$")

# Names that very likely contain credentials or secrets. Resources matching
# this pattern are refused unless the operator passes --allow-sensitive.
# Secrets should travel inside an AES-256 encrypted archive instead.
SENSITIVE_NAME_RE = re.compile(
    r"(^\.ssh$|^\.aws$|^\.kube$|^\.docker$|^id_rsa|^id_ed25519|^id_ecdsa|^id_dsa|"
    r"private[_-]?key|\.pem$|\.pfx$|\.p12$|\.key$|\.kdbx$|key4\.db$|"
    r"\.git-credentials|\.netrc|oauth_creds|auth\.json|service\.json|"
    r"hosts\.yml|hosts\.yaml|confCons\.xml|sitemanager\.xml|recentservers\.xml|"
    r"login data|cookies|web data|local state|\.env(\.|$)|token|secret|"
    r"password|passwd|credential|logins\.json)",
    re.IGNORECASE,
)

WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


class LanMigrateError(Exception):
    """Base class for user-facing errors."""


class NotFoundError(LanMigrateError):
    """A resource or request does not exist (maps to HTTP 404)."""


class ValidationError(LanMigrateError):
    """Invalid user input (maps to HTTP 400)."""


def configure_stdio() -> None:
    """Use UTF-8 on Windows consoles where the default code page is not UTF-8."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def default_data_dir() -> Path:
    """Default server data directory (never inside the repository)."""
    env = os.environ.get("LANMIGRATE_DATA")
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "LanMigrate" / "server"
    return Path.home() / ".local" / "share" / "lanmigrate" / "server"


def default_client_config() -> Path:
    """Default client configuration file (kept outside the repository)."""
    env = os.environ.get("LANMIGRATE_CLIENT_CONFIG")
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
        return base / "LanMigrate" / "client.json"
    return Path.home() / ".config" / "lanmigrate" / "client.json"


def read_json(path: Path, default=None):
    """Read JSON, returning *default* only when the file is missing."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as exc:
        raise LanMigrateError(f"cannot read JSON file {path}: {exc}") from exc


def write_json_atomic(path: Path, obj) -> None:
    """Write JSON atomically so a crash never leaves a half-written file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(obj, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def sha256_file(path: Path, chunk: int = HASH_CHUNK, progress=None) -> str:
    """Return the SHA-256 hex digest of a file.

    *progress* is an optional callable receiving (bytes_done, total_bytes).
    """
    path = Path(path)
    total = path.stat().st_size
    digest = hashlib.sha256()
    done = 0
    last_report = 0
    with open(path, "rb") as fh:
        while True:
            block = fh.read(chunk)
            if not block:
                break
            digest.update(block)
            done += len(block)
            if progress is not None and (done - last_report >= 64 * HASH_CHUNK or done >= total):
                progress(done, total)
                last_report = done
    return digest.hexdigest()


def slugify(text: str, max_len: int = 48, fallback: str = "resource") -> str:
    """Lowercase ASCII slug suitable for resource IDs and categories."""
    normalized = unicodedata.normalize("NFKD", str(text)).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", normalized.lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or fallback


def safe_filename(name: str, fallback: str = "file") -> str:
    """Return a basename that is safe on Windows, macOS and Linux."""
    base = os.path.basename(str(name).replace("\\", "/"))
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).rstrip(" .")
    if not base or base in (".", ".."):
        return fallback
    if base.split(".")[0].upper() in WINDOWS_RESERVED:
        base = "_" + base
    return base or fallback


def is_sensitive_path(path) -> bool:
    """True when any path component looks like a credential or secret."""
    text = str(path).replace("\\", "/")
    parts = [part for part in text.split("/") if part and part not in (".", "..")]
    return any(SENSITIVE_NAME_RE.search(part) for part in parts)


def normalize_url(url: str) -> str:
    url = str(url or "").strip().rstrip("/")
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValidationError(f"invalid server URL: {url!r} (expected http://host:port)")
    if parsed.query or parsed.fragment:
        raise ValidationError("server URL must not contain a query string or fragment")
    return url


def make_connection_code(url: str, token: str) -> str:
    """Encode URL + token into a single copy/paste connection code.

    Treat the result like a password: it contains the access token.
    """
    payload = json.dumps(
        {"u": normalize_url(url), "t": str(token)}, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    encoded = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    return CONNECTION_PREFIX + encoded


def parse_connection_code(code: str) -> tuple[str, str]:
    """Decode a connection code into (url, token)."""
    code = str(code or "").strip()
    if not code.startswith(CONNECTION_PREFIX):
        raise ValidationError(
            f"invalid connection code (it must start with {CONNECTION_PREFIX})"
        )
    body = code[len(CONNECTION_PREFIX):].rstrip("=")
    if not body or not re.fullmatch(r"[A-Za-z0-9_-]+", body):
        raise ValidationError("invalid connection code (unexpected characters)")
    padded = body + "=" * (-len(body) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        obj = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise ValidationError("invalid connection code (cannot decode payload)") from exc
    if not isinstance(obj, dict) or not obj.get("u") or not obj.get("t"):
        raise ValidationError("invalid connection code (missing server URL or token)")
    return normalize_url(obj["u"]), str(obj["t"])


def clean_text(text, limit: int) -> str:
    """Strip control characters (except newlines/tabs) and enforce a length."""
    if not isinstance(text, str):
        raise ValidationError("expected a string")
    cleaned = "".join(ch for ch in text if ch in "\n\r\t" or ord(ch) >= 32)
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(cleaned) > limit:
        raise ValidationError(f"text is too long ({len(cleaned)} characters, limit {limit})")
    return cleaned


def format_size(num) -> str:
    """Human readable byte count using binary units."""
    try:
        value = float(num)
    except (TypeError, ValueError):
        return "?"
    if value < 0:
        return "?"
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return "?"


def free_port(host: str = "127.0.0.1") -> int:
    """Return an unused TCP port (used by tests)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return sock.getsockname()[1]


def create_server_ssl_context(certfile, keyfile) -> ssl.SSLContext:
    """Build a TLS 1.2+ server context from a PEM certificate chain and key."""
    cfg_path = Path(certfile).expanduser()
    key_path = Path(keyfile).expanduser()
    if not cfg_path.is_file():
        raise ValidationError(f"TLS certificate not found: {cfg_path}")
    if not key_path.is_file():
        raise ValidationError(f"TLS private key not found: {key_path}")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        ctx.load_cert_chain(certfile=str(cfg_path), keyfile=str(key_path))
    except (ssl.SSLError, OSError) as exc:
        raise ValidationError(f"cannot load TLS certificate/key: {exc}") from exc
    return ctx


def create_client_ssl_context(cafile=None) -> ssl.SSLContext:
    """Build a TLS client context, optionally trusting only a specific CA file."""
    try:
        if cafile:
            ca_path = Path(cafile).expanduser()
            if not ca_path.is_file():
                raise ValidationError(f"CA certificate file not found: {ca_path}")
            ctx = ssl.create_default_context(cafile=str(ca_path))
        else:
            ctx = ssl.create_default_context()
    except ValidationError:
        raise
    except (ssl.SSLError, OSError) as exc:
        raise ValidationError(f"cannot load CA certificate: {exc}") from exc
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx
