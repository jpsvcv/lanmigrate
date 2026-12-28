"""Token-derived AES-256 7z bundles (optional, requires the 7-Zip CLI).

The archive password is derived locally from the shared LanMigrate token with
PBKDF2-HMAC-SHA256 (200,000 iterations). Neither the token nor the derived key
is printed. The token is read from a LanMigrate config file (server
``config.json`` or client config), so no extra secret has to be exchanged.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

from .common import SERVICE, VERSION, LanMigrateError, ValidationError, now_iso, read_json, sha256_file

BUNDLE_SALT = b"lanmigrate-bundle-v1"
BUNDLE_ITERATIONS = 200000


def derive_bundle_key(token: str) -> str:
    """Derive the 7z password (64 hex chars) from the shared token."""
    token = str(token or "").strip()
    if not token:
        raise ValidationError("token is empty; cannot derive a bundle key")
    return hashlib.pbkdf2_hmac("sha256", token.encode("utf-8"), BUNDLE_SALT, BUNDLE_ITERATIONS, dklen=32).hex()


def read_token_from_config(config_path) -> str:
    path = Path(config_path).expanduser()
    if not path.is_file():
        raise LanMigrateError(f"config file not found: {path}")
    try:
        data = read_json(path, None)
    except LanMigrateError:
        raise
    if not isinstance(data, dict) or not data.get("token"):
        raise ValidationError(f"config file has no token: {path}")
    return str(data["token"]).strip()


def find_sevenzip(explicit=None) -> str:
    if explicit:
        if os.path.isfile(explicit):
            return explicit
        raise LanMigrateError(f"7z executable not found: {explicit}")
    candidates = [
        shutil.which("7z"),
        shutil.which("7za"),
        shutil.which("7zz"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "7-Zip", "7z.exe"),
        "/usr/bin/7z",
        "/usr/local/bin/7z",
    ]
    for candidate in candidates:
        if candidate and os.path.isfile(candidate):
            return candidate
    raise LanMigrateError(
        "7-Zip CLI not found; install 7-Zip or pass --sevenzip /path/to/7z"
    )


def _run_7z(args, timeout=600):
    try:
        return subprocess.run(args, capture_output=True, text=True, errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise LanMigrateError(f"7z timed out after {timeout}s") from exc
    except OSError as exc:
        raise LanMigrateError(f"cannot execute 7z: {exc}") from exc


def _clean_output(text: str) -> str:
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return "\n".join(lines[-8:]) if lines else ""


def pack_bundle(source, archive, config_path, sevenzip=None, force: bool = False) -> dict:
    """Create an AES-256 7z archive (encrypted headers) of *source* (file or directory)."""
    source = Path(source).expanduser().resolve()
    if not source.exists():
        raise LanMigrateError(f"source not found: {source}")
    archive = Path(archive).expanduser().resolve()
    if archive.exists() and not force:
        raise ValidationError(f"archive already exists: {archive} (use --force to replace)")
    if source.is_dir() and (archive == source or source in archive.parents):
        raise ValidationError("archive must be outside the source directory")
    archive.parent.mkdir(parents=True, exist_ok=True)
    key = derive_bundle_key(read_token_from_config(config_path))
    seven = find_sevenzip(sevenzip)
    cwd = str(source.parent)
    item = source.name
    try:
        proc = subprocess.run(
            [seven, "a", "-t7z", "-mhe=on", "-mx=5", "-mmt=on", "-p" + key, str(archive), "--", item],
            cwd=cwd, capture_output=True, text=True, errors="replace", timeout=1800,
        )
    except subprocess.TimeoutExpired as exc:
        raise LanMigrateError("7z timed out while creating the archive") from exc
    except OSError as exc:
        raise LanMigrateError(f"cannot execute 7z: {exc}") from exc
    if proc.returncode != 0:
        raise LanMigrateError("7z failed to create the archive: " + _clean_output(proc.stderr or proc.stdout))
    size = archive.stat().st_size
    return {
        "ok": True,
        "archive": str(archive),
        "bytes": size,
        "sha256": sha256_file(archive),
        "source": str(source),
        "created_at": now_iso(),
    }


def list_bundle(archive, config_path, sevenzip=None) -> dict:
    """Test and list an encrypted bundle without extracting it."""
    archive = Path(archive).expanduser()
    if not archive.is_file():
        raise LanMigrateError(f"archive not found: {archive}")
    key = derive_bundle_key(read_token_from_config(config_path))
    seven = find_sevenzip(sevenzip)
    proc = _run_7z([seven, "t", "-p" + key, str(archive)])
    if proc.returncode != 0:
        raise LanMigrateError("cannot open bundle with the key derived from this config: " + _clean_output(proc.stderr or proc.stdout))
    lst = _run_7z([seven, "l", "-slt", "-p" + key, str(archive)])
    entries = []
    if lst.returncode == 0:
        current = {}
        for line in (lst.stdout or "").splitlines():
            if not line.strip():
                if current.get("Path"):
                    entries.append(current)
                current = {}
                continue
            if " = " in line:
                k, v = line.split(" = ", 1)
                if k.strip() == "Path":
                    current["Path"] = v.strip()
                elif k.strip() == "Size":
                    current["Size"] = v.strip()
                elif k.strip() == "Folder":
                    current["Folder"] = v.strip()
        if current.get("Path"):
            entries.append(current)
    return {
        "ok": True,
        "archive": str(archive),
        "bytes": archive.stat().st_size,
        "sha256": sha256_file(archive),
        "entries": [e for e in entries if e.get("Folder") != "+"][:500],
    }


def unpack_bundle(archive, dest, config_path, sevenzip=None, dry_run: bool = False, force: bool = False) -> dict:
    """Extract (or test, with dry_run) an encrypted bundle into *dest*."""
    archive = Path(archive).expanduser()
    if not archive.is_file():
        raise LanMigrateError(f"archive not found: {archive}")
    key = derive_bundle_key(read_token_from_config(config_path))
    seven = find_sevenzip(sevenzip)
    if dry_run:
        proc = _run_7z([seven, "t", "-p" + key, str(archive)])
        if proc.returncode != 0:
            raise LanMigrateError("bundle test failed (wrong key or corrupted archive): " + _clean_output(proc.stderr or proc.stdout))
        return {
            "ok": True,
            "dry_run": True,
            "archive": str(archive),
            "bytes": archive.stat().st_size,
            "sha256": sha256_file(archive),
            "message": "bundle integrity test OK; nothing extracted",
        }
    dest = Path(dest).expanduser().resolve()
    if dest.exists() and any(dest.iterdir()) and not force:
        raise ValidationError(f"destination is not empty: {dest} (use --force to extract anyway)")
    dest.mkdir(parents=True, exist_ok=True)
    proc = _run_7z([seven, "x", "-y", "-p" + key, "-o" + str(dest), str(archive)], timeout=1800)
    if proc.returncode != 0:
        raise LanMigrateError("bundle extraction failed: " + _clean_output(proc.stderr or proc.stdout))
    count = sum(1 for _ in dest.rglob("*") if _.is_file())
    return {
        "ok": True,
        "dry_run": False,
        "archive": str(archive),
        "destination": str(dest),
        "files": count,
        "bytes": archive.stat().st_size,
        "sha256": sha256_file(archive),
    }
