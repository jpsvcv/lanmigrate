"""Destination-host client: configuration, HTTP API, resumable downloads, discovery."""
from __future__ import annotations

import json
import os
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from .common import (
    DEFAULT_DISCOVERY_PORT,
    DISCOVERY_MAGIC,
    DOWNLOAD_CHUNK,
    SERVICE,
    LanMigrateError,
    NotFoundError,
    default_client_config,
    format_size,
    normalize_url,
    now_iso,
    read_json,
    safe_filename,
    sha256_file,
    write_json_atomic,
)


class ApiError(LanMigrateError):
    """HTTP or transport error talking to the server."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class AwaitTimeout(LanMigrateError):
    """No reply arrived before the timeout."""


# ---------------------------------------------------------------------------
# Client configuration
# ---------------------------------------------------------------------------

def save_config(path, url: str, token: str) -> Path:
    """Persist URL + token outside the repository (best effort 0600)."""
    path = Path(path)
    write_json_atomic(
        path,
        {"url": normalize_url(url), "token": str(token), "saved_at": now_iso()},
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def load_config(path=None) -> dict:
    """Load the client configuration and return {'url', 'token'}."""
    cfg_path = Path(path).expanduser() if path else default_client_config()
    cfg = read_json(cfg_path, None) if cfg_path.exists() else None
    if not isinstance(cfg, dict) or not cfg.get("url") or not cfg.get("token"):
        raise LanMigrateError(
            f"client is not configured ({cfg_path}); run: lanmigrate client configure --code LMG1-..."
        )
    return {"url": normalize_url(cfg["url"]), "token": str(cfg["token"])}


# ---------------------------------------------------------------------------
# HTTP API client
# ---------------------------------------------------------------------------

class ApiClient:
    """Small standard-library HTTP client for the LanMigrate API."""

    def __init__(self, url: str, token: str, timeout: float = 30.0):
        self.url = normalize_url(url)
        self.token = str(token)
        self.timeout = float(timeout)

    def _headers(self, extra: dict | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}
        if extra:
            headers.update(extra)
        return headers

    def _open(self, request: urllib.request.Request, timeout: float | None = None):
        try:
            return urllib.request.urlopen(request, timeout=timeout if timeout is not None else self.timeout)
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                raw = exc.read(4096)
                obj = json.loads(raw.decode("utf-8", "replace"))
                if isinstance(obj, dict):
                    detail = str(obj.get("error") or "")
            except Exception:
                pass
            finally:
                try:
                    exc.close()
                except Exception:
                    pass
            if exc.code == 401:
                message = "authentication failed (HTTP 401): check the connection code/token"
            else:
                message = f"server returned HTTP {exc.code}"
                if detail:
                    message += f": {detail}"
            raise ApiError(message, exc.code) from None
        except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise ApiError(f"cannot reach LanMigrate server at {self.url} ({reason})") from None

    def _json_request(self, method: str, path: str, payload: dict | None = None) -> dict:
        data = None
        headers = self._headers()
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        request = urllib.request.Request(self.url + path, data=data, headers=headers, method=method)
        with self._open(request) as response:
            raw = response.read()
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ApiError("server returned an invalid JSON response") from None
        if not isinstance(obj, dict):
            raise ApiError("server returned an unexpected response")
        return obj

    # -- public API methods ------------------------------------------------
    def ping(self) -> dict:
        return self._json_request("GET", "/api/ping")

    def list_catalog(self) -> list[dict]:
        return list(self._json_request("GET", "/api/catalog").get("resources") or [])

    def get_resource(self, resource_id: str) -> dict:
        quoted = urllib.parse.quote(str(resource_id), safe="")
        obj = self._json_request("GET", f"/api/catalog/{quoted}")
        resource = obj.get("resource")
        if not isinstance(resource, dict):
            raise ApiError("server returned an unexpected resource payload")
        return resource

    def create_request(self, message: str, sender: str = "", category: str = "general") -> dict:
        obj = self._json_request(
            "POST",
            "/api/requests",
            {"message": message, "from": sender, "category": category},
        )
        req = obj.get("request")
        if not isinstance(req, dict):
            raise ApiError("server returned an unexpected request payload")
        return req

    def get_request(self, request_id: str) -> dict:
        quoted = urllib.parse.quote(str(request_id), safe="")
        obj = self._json_request("GET", f"/api/requests/{quoted}")
        req = obj.get("request")
        if not isinstance(req, dict):
            raise ApiError("server returned an unexpected request payload")
        return req

    def list_requests(self, status: str = "pending") -> list[dict]:
        quoted = urllib.parse.quote(str(status), safe="")
        return list(self._json_request("GET", f"/api/requests?status={quoted}").get("requests") or [])

    def reply_request(self, request_id: str, message: str) -> dict:
        quoted = urllib.parse.quote(str(request_id), safe="")
        obj = self._json_request("POST", f"/api/requests/{quoted}/reply", {"message": message})
        req = obj.get("request")
        if not isinstance(req, dict):
            raise ApiError("server returned an unexpected request payload")
        return req


# ---------------------------------------------------------------------------
# Resumable, checksum-verified download
# ---------------------------------------------------------------------------

def _download_into(
    client: ApiClient,
    resource_id: str,
    part: Path,
    offset: int,
    size: int,
    filename: str,
    quiet: bool,
) -> None:
    quoted = urllib.parse.quote(str(resource_id), safe="")
    headers = client._headers({"Accept": "*/*"})
    if offset > 0:
        headers["Range"] = f"bytes={offset}-"
    request = urllib.request.Request(
        f"{client.url}/api/catalog/{quoted}/download", headers=headers, method="GET"
    )
    showed_progress = False
    try:
        with client._open(request, timeout=max(client.timeout, 120.0)) as response:
            status = int(getattr(response, "status", None) or response.getcode() or 200)
            if offset > 0 and status == 206:
                content_range = response.headers.get("Content-Range", "")
                if not content_range.startswith(f"bytes {offset}-"):
                    raise ApiError("server returned an unexpected Content-Range")
                mode = "ab"
            else:
                mode = "wb"
                offset = 0
            done = offset
            last_report = time.monotonic()
            with open(part, mode) as handle:
                while True:
                    chunk = response.read(DOWNLOAD_CHUNK)
                    if not chunk:
                        break
                    handle.write(chunk)
                    done += len(chunk)
                    if not quiet:
                        now = time.monotonic()
                        if now - last_report >= 0.5 or done >= size:
                            pct = (done / size * 100.0) if size else 100.0
                            print(
                                f"\rDownloading {filename}: {pct:5.1f}% ({done}/{size} bytes)",
                                end="",
                                file=sys.stderr,
                                flush=True,
                            )
                            showed_progress = True
                            last_report = now
    finally:
        if showed_progress and not quiet:
            print(file=sys.stderr, flush=True)


def download_resource(
    client: ApiClient,
    resource_id: str,
    dest_dir=None,
    output=None,
    resume: bool = True,
    quiet: bool = False,
    force: bool = False,
) -> Path:
    """Download a catalog resource, resuming partial files and verifying SHA-256.

    Returns the final output path. Raises LanMigrateError on checksum mismatch,
    existing conflicting files (unless force=True) or transport errors.
    """
    meta = client.get_resource(resource_id)
    if not meta.get("available"):
        raise NotFoundError(meta.get("error") or f"resource is not available: {resource_id}")
    filename = safe_filename(meta.get("filename") or resource_id)
    size = int(meta.get("size") or 0)
    expected = str(meta.get("sha256") or "").lower()
    if not expected:
        raise LanMigrateError("server did not report a checksum for this resource")

    if output:
        out_path = Path(output).expanduser()
    else:
        out_path = Path(dest_dir or "downloads").expanduser() / filename

    if out_path.exists() and not force:
        if (
            out_path.is_file()
            and out_path.stat().st_size == size
            and sha256_file(out_path) == expected
        ):
            if not quiet:
                print(f"Already present and verified: {out_path}", file=sys.stderr)
            return out_path
        raise LanMigrateError(
            f"destination exists with different content: {out_path} (use --force to replace)"
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    part = out_path.with_name(out_path.name + ".part")

    for attempt in (0, 1):
        offset = 0
        if resume and part.exists():
            offset = part.stat().st_size
            if offset > size:
                part.unlink()
                offset = 0
        elif part.exists():
            part.unlink()

        if resume and part.exists() and offset == size:
            if sha256_file(part) == expected:
                os.replace(part, out_path)
                if not quiet:
                    print(f"Verified and saved: {out_path}", file=sys.stderr)
                return out_path
            part.unlink()
            offset = 0

        try:
            _download_into(client, resource_id, part, offset, size, filename, quiet)
            break
        except ApiError as exc:
            # A stale .part from an older version of the file yields HTTP 416.
            if exc.status == 416 and offset > 0 and attempt == 0:
                try:
                    part.unlink()
                except OSError:
                    pass
                continue
            raise

    if not part.exists() or part.stat().st_size != size:
        actual = part.stat().st_size if part.exists() else 0
        try:
            part.unlink()
        except OSError:
            pass
        raise LanMigrateError(f"incomplete download for {filename}: got {actual} of {size} bytes")

    actual_hash = sha256_file(part)
    if actual_hash != expected:
        try:
            part.unlink()
        except OSError:
            pass
        raise LanMigrateError(
            f"checksum mismatch for {filename}: expected {expected}, got {actual_hash}; "
            "partial file removed"
        )
    os.replace(part, out_path)
    if not quiet:
        print(f"Verified and saved: {out_path} ({format_size(size)})", file=sys.stderr)
    return out_path


# ---------------------------------------------------------------------------
# Request helpers
# ---------------------------------------------------------------------------

def await_request(
    client: ApiClient,
    request_id: str,
    timeout: float = 600.0,
    interval: float = 3.0,
    *,
    clock=time.monotonic,
    sleep=time.sleep,
) -> dict:
    """Poll a request until it is answered or the timeout expires."""
    timeout = float(timeout)
    interval = max(0.05, float(interval))
    deadline = clock() + timeout if timeout > 0 else None
    while True:
        req = client.get_request(request_id)
        if req.get("status") == "answered":
            return req
        if deadline is not None and clock() >= deadline:
            raise AwaitTimeout(f"no reply to {request_id} within {timeout:g}s")
        wait = interval if deadline is None else min(interval, max(0.0, deadline - clock()))
        sleep(max(0.05, wait))


# ---------------------------------------------------------------------------
# UDP discovery
# ---------------------------------------------------------------------------

def discover_servers(
    timeout: float = 3.0,
    port: int = DEFAULT_DISCOVERY_PORT,
    target: str = "255.255.255.255",
) -> list[dict]:
    """Broadcast (or unicast, with target=) a discovery probe and collect replies."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.bind(("", 0))
        deadline = time.monotonic() + max(0.1, float(timeout))
        sock.sendto(DISCOVERY_MAGIC, (target, int(port)))
        found: dict[str, dict] = {}
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            sock.settimeout(min(0.3, remaining))
            try:
                data, addr = sock.recvfrom(2048)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                obj = json.loads(data.decode("utf-8"))
            except Exception:
                continue
            if not isinstance(obj, dict) or obj.get("service") != SERVICE:
                continue
            try:
                answer_port = int(obj.get("port") or 0)
            except (TypeError, ValueError):
                continue
            if not (0 < answer_port < 65536):
                continue
            url = f"http://{addr[0]}:{answer_port}"
            found[url] = {
                "url": url,
                "host": addr[0],
                "port": answer_port,
                "version": str(obj.get("version") or ""),
            }
        return sorted(found.values(), key=lambda item: item["url"])
    finally:
        sock.close()
