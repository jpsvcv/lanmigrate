"""Long-path aware, non-destructive recovery of missing files.

Designed for the failure mode where a ZIP archive partially extracted on
Windows because some members exceed the legacy 260-character MAX_PATH limit.

The utility compares a manifest of expected files (path, size, SHA-256) with a
destination directory, optionally extracts only the *missing* files from a ZIP
archive (or copies them from a source directory) using extended-length paths
(``\\\\?\\`` on Windows), never overwrites existing files, verifies SHA-256 and
writes a JSON recovery report. ``dry_run`` reports the plan without writing.

Manifest format::

    {
      "version": 1,
      "entries": [
        {"path": "docs/2026/.../note.md", "size": 123, "sha256": "..."}
      ]
    }
"""
from __future__ import annotations

import hashlib
import os
import re
import uuid
import zipfile
from pathlib import Path

from .common import (
    SERVICE,
    VERSION,
    LanMigrateError,
    ValidationError,
    now_iso,
    read_json,
    write_json_atomic,
)

MANIFEST_VERSION = 1
CHUNK = 256 * 1024
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

STATUS_PRESENT = "present_verified"
STATUS_CONFLICT = "conflict_mismatch"
STATUS_CONFLICT_NOT_FILE = "conflict_not_file"
STATUS_UNSAFE = "unsafe_path"
STATUS_RECOVERED = "missing_recovered"
STATUS_WOULD_RECOVER = "missing_would_recover"
STATUS_UNRECOVERABLE = "missing_unrecoverable"
STATUS_FAILED = "missing_failed"

BLOCKING_STATUSES = {
    STATUS_CONFLICT,
    STATUS_CONFLICT_NOT_FILE,
    STATUS_UNSAFE,
    STATUS_UNRECOVERABLE,
    STATUS_FAILED,
}


def extended_path(path) -> str:
    """Return an extended-length path on Windows (``\\\\?\\...``), else absolute path."""
    absolute = os.path.abspath(str(path))
    if os.name != "nt":
        return absolute
    if absolute.startswith("\\\\?\\"):
        return absolute
    if absolute.startswith("\\\\"):
        return "\\\\?\\UNC\\" + absolute[2:]
    return "\\\\?\\" + absolute


def normalize_rel_path(raw: str) -> str:
    """Normalise a manifest/ZIP path to forward slashes, keeping it relative."""
    text = str(raw or "").replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    text = re.sub(r"/+", "/", text)
    if text.startswith("/"):
        return text
    return text.rstrip("/")


def split_safe_components(raw: str) -> tuple[str, ...]:
    """Validate a relative path and return its components.

    Rejects empty paths, absolute paths, drive letters/colons, ``.``/``..``
    and NUL bytes so extraction can never escape the destination root.
    """
    text = normalize_rel_path(raw)
    if not text or text.startswith("/") or text.startswith("\\"):
        raise ValueError("path must be relative")
    parts = [part for part in text.split("/") if part not in ("", ".")]
    if not parts:
        raise ValueError("path is empty")
    for part in parts:
        if part == "..":
            raise ValueError("path contains '..'")
        if ":" in part or "\x00" in part:
            raise ValueError("path contains a drive/stream separator or NUL byte")
    return tuple(parts)


def _rel_posix(parts) -> str:
    return "/".join(parts)


def sha256_file_long(path, chunk: int = CHUNK) -> tuple[str, int]:
    """Return (sha256, size) reading a file through an extended-length path."""
    digest = hashlib.sha256()
    size = 0
    with open(extended_path(path), "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def _make_entry(rel_path: str, size: int, sha256: str) -> dict:
    return {"path": rel_path, "size": int(size), "sha256": str(sha256).lower()}


def build_manifest_from_zip(archive) -> dict:
    """Build a manifest from a ZIP archive (streamed SHA-256 per member)."""
    archive = Path(archive).expanduser()
    if not archive.is_file():
        raise LanMigrateError(f"archive not found: {archive}")
    entries: list[dict] = []
    skipped: list[dict] = []
    seen: set[str] = set()
    try:
        with zipfile.ZipFile(extended_path(archive)) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                raw_name = info.filename
                try:
                    parts = split_safe_components(raw_name)
                except ValueError as exc:
                    skipped.append({"path": raw_name, "reason": str(exc)})
                    continue
                rel = _rel_posix(parts)
                key = os.path.normcase(rel)
                if key in seen:
                    skipped.append({"path": rel, "reason": "duplicate path in archive"})
                    continue
                seen.add(key)
                digest = hashlib.sha256()
                size = 0
                try:
                    with zf.open(info, "r") as member:
                        while True:
                            block = member.read(CHUNK)
                            if not block:
                                break
                            digest.update(block)
                            size += len(block)
                except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
                    skipped.append({"path": rel, "reason": f"cannot read archive member: {exc}"})
                    continue
                entries.append(_make_entry(rel, size, digest.hexdigest()))
    except (OSError, zipfile.BadZipFile) as exc:
        raise LanMigrateError(f"cannot open ZIP archive {archive}: {exc}") from exc
    entries.sort(key=lambda item: item["path"].lower())
    manifest = {
        "version": MANIFEST_VERSION,
        "tool": SERVICE,
        "created_at": now_iso(),
        "source": archive.name,
        "entries": entries,
    }
    if skipped:
        manifest["skipped_unsafe"] = skipped
    return manifest


def build_manifest_from_dir(source_dir) -> dict:
    """Build a manifest scanning a source directory with long-path-safe APIs."""
    root = os.path.abspath(os.path.expanduser(str(source_dir)))
    if not os.path.isdir(extended_path(root)):
        raise LanMigrateError(f"source directory not found: {root}")
    entries: list[dict] = []
    skipped: list[dict] = []
    stack: list[tuple[str, tuple[str, ...]]] = [(root, ())]
    while stack:
        cur_abs, rel_parts = stack.pop()
        try:
            iterator = os.scandir(extended_path(cur_abs))
        except OSError as exc:
            skipped.append({"path": _rel_posix(rel_parts) or ".", "reason": f"cannot list directory: {exc}"})
            continue
        with iterator:
            for entry in iterator:
                name = entry.name
                parts = rel_parts + (name,)
                child_abs = os.path.join(cur_abs, name)
                try:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append((child_abs, parts))
                        continue
                    if not entry.is_file(follow_symlinks=False):
                        continue
                except OSError as exc:
                    skipped.append({"path": _rel_posix(parts), "reason": str(exc)})
                    continue
                try:
                    split_safe_components("/".join(parts))
                except ValueError as exc:
                    skipped.append({"path": _rel_posix(parts), "reason": str(exc)})
                    continue
                try:
                    digest, size = sha256_file_long(child_abs)
                except OSError as exc:
                    skipped.append({"path": _rel_posix(parts), "reason": f"cannot read file: {exc}"})
                    continue
                entries.append(_make_entry(_rel_posix(parts), size, digest))
    entries.sort(key=lambda item: item["path"].lower())
    manifest = {
        "version": MANIFEST_VERSION,
        "tool": SERVICE,
        "created_at": now_iso(),
        "source": os.path.basename(root.rstrip("\\/")) or "source",
        "entries": entries,
    }
    if skipped:
        manifest["ignored"] = skipped
    return manifest


def normalize_manifest(data: dict) -> dict:
    """Validate and canonicalise a manifest loaded from JSON."""
    if not isinstance(data, dict) or not isinstance(data.get("entries"), list):
        raise ValidationError("manifest must be a JSON object with an 'entries' list")
    raw_entries = data["entries"]
    entries: list[dict] = []
    seen_paths: set[str] = set()
    seen_keys: dict[str, str] = {}
    errors: list[str] = []
    for index, item in enumerate(raw_entries):
        if not isinstance(item, dict):
            errors.append(f"entry {index}: not an object")
            continue
        path = str(item.get("path") or "")
        sha = str(item.get("sha256") or "").strip().lower()
        try:
            size = int(item.get("size"))
        except (TypeError, ValueError):
            size = -1
        if not path:
            errors.append(f"entry {index}: missing path")
            continue
        if not SHA256_RE.match(sha):
            errors.append(f"entry {index} ({path}): sha256 must be 64 hex characters")
            continue
        if size < 0:
            errors.append(f"entry {index} ({path}): size must be a non-negative integer")
            continue
        rel = normalize_rel_path(path)
        key = os.path.normcase(rel)
        if rel in seen_paths or key in seen_keys:
            errors.append(f"duplicate manifest path: {path}")
            continue
        seen_paths.add(rel)
        seen_keys[key] = rel
        entries.append(_make_entry(rel, size, sha))
    if errors:
        raise ValidationError("invalid manifest: " + "; ".join(errors[:5]))
    return {
        "version": int(data.get("version") or MANIFEST_VERSION),
        "source": str(data.get("source") or ""),
        "created_at": str(data.get("created_at") or ""),
        "entries": entries,
        "skipped_unsafe": list(data.get("skipped_unsafe") or []),
        "ignored": list(data.get("ignored") or []),
    }


def load_manifest(path) -> dict:
    path = Path(path).expanduser()
    if not path.is_file():
        raise LanMigrateError(f"manifest not found: {path}")
    try:
        data = read_json(path, None)
    except LanMigrateError:
        raise
    return normalize_manifest(data)


def write_manifest(path, manifest: dict) -> None:
    write_json_atomic(Path(path).expanduser(), manifest)


def _is_link_like(path_ext: str) -> bool:
    """True for symlinks (and Windows junctions, when the running Python knows them)."""
    try:
        if os.path.islink(path_ext):
            return True
    except OSError:
        return False
    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            return bool(isjunction(path_ext))
        except OSError:
            return False
    return False


def _find_symlink_parent(root_abs: str, parts: tuple[str, ...]) -> bool:
    """True when any existing ancestor (excluding the file itself) is a symlink or junction."""
    cur = root_abs
    for part in parts[:-1]:
        cur = os.path.join(cur, part)
        if _is_link_like(extended_path(cur)):
            return True
    return False


def _missing_source_entry(status: str, path: str, expected: dict, error: str | None = None) -> dict:
    item = {
        "path": path,
        "status": status,
        "expected_size": expected["size"],
        "expected_sha256": expected["sha256"],
    }
    if error:
        item["error"] = error
    return item


def _extract_zip_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, target_abs: str, expected: dict) -> tuple[str, str, int]:
    """Extract one ZIP member to target via temp file; returns (sha, size)."""
    parent_abs = os.path.dirname(target_abs)
    os.makedirs(extended_path(parent_abs), exist_ok=True)
    temp_abs = os.path.join(parent_abs, f".lanmigrate-{uuid.uuid4().hex}.part")
    temp_ext = extended_path(temp_abs)
    digest = hashlib.sha256()
    size = 0
    try:
        with zf.open(info, "r") as member, open(temp_ext, "xb") as out:
            while True:
                block = member.read(CHUNK)
                if not block:
                    break
                out.write(block)
                digest.update(block)
                size += len(block)
        sha = digest.hexdigest()
        if size != expected["size"] or sha != expected["sha256"]:
            raise ValueError(
                f"archive member does not match manifest (size {size}/{expected['size']}, sha256 {sha[:12]}...)"
            )
        if os.path.exists(extended_path(target_abs)):
            raise FileExistsError("destination file appeared during recovery")
        os.rename(temp_ext, extended_path(target_abs))
        return sha, size
    except Exception:
        try:
            if os.path.exists(temp_ext):
                os.unlink(temp_ext)
        except OSError:
            pass
        raise


def _copy_source_file(source_abs: str, target_abs: str, expected: dict) -> tuple[str, str, int]:
    parent_abs = os.path.dirname(target_abs)
    os.makedirs(extended_path(parent_abs), exist_ok=True)
    temp_abs = os.path.join(parent_abs, f".lanmigrate-{uuid.uuid4().hex}.part")
    temp_ext = extended_path(temp_abs)
    digest = hashlib.sha256()
    size = 0
    try:
        with open(extended_path(source_abs), "rb") as src, open(temp_ext, "xb") as out:
            while True:
                block = src.read(CHUNK)
                if not block:
                    break
                out.write(block)
                digest.update(block)
                size += len(block)
        sha = digest.hexdigest()
        if size != expected["size"] or sha != expected["sha256"]:
            raise ValueError(
                f"source file does not match manifest (size {size}/{expected['size']}, sha256 {sha[:12]}...)"
            )
        if os.path.exists(extended_path(target_abs)):
            raise FileExistsError("destination file appeared during recovery")
        os.rename(temp_ext, extended_path(target_abs))
        return sha, size
    except Exception:
        try:
            if os.path.exists(temp_ext):
                os.unlink(temp_ext)
        except OSError:
            pass
        raise


def recover_files(
    dest,
    *,
    archive=None,
    source_dir=None,
    manifest: dict | None = None,
    dry_run: bool = False,
) -> dict:
    """Plan or perform recovery of missing files. Returns the report dict.

    Exactly one of *archive* (ZIP) or *source_dir* must be provided. If
    *manifest* is omitted it is generated from the source. Existing files are
    never overwritten: matching files count as verified, mismatching files are
    reported as conflicts.
    """
    if bool(archive) == bool(source_dir):
        raise ValidationError("provide exactly one of archive or source_dir")
    dest_abs = os.path.abspath(os.path.expanduser(str(dest)))
    if archive:
        archive_path = Path(archive).expanduser()
        if not archive_path.is_file():
            raise LanMigrateError(f"archive not found: {archive_path}")
        derived = build_manifest_from_zip(archive_path)
        zip_map: dict[str, zipfile.ZipInfo] | None = None
        source_root = None
    else:
        source_root = os.path.abspath(os.path.expanduser(str(source_dir)))
        if not os.path.isdir(extended_path(source_root)):
            raise LanMigrateError(f"source directory not found: {source_root}")
        derived = build_manifest_from_dir(source_root)
        archive_path = None
        zip_map = None
    manifest = normalize_manifest(manifest) if manifest is not None else derived

    # Prepare a ZIP lookup lazily if needed.
    zf_context = None
    if archive_path is not None:
        try:
            zf_context = zipfile.ZipFile(extended_path(archive_path))
            zip_map = {}
            for info in zf_context.infolist():
                if info.is_dir():
                    continue
                try:
                    parts = split_safe_components(info.filename)
                except ValueError:
                    continue
                zip_map.setdefault(_rel_posix(parts), info)
        except (OSError, zipfile.BadZipFile) as exc:
            raise LanMigrateError(f"cannot open ZIP archive {archive_path}: {exc}") from exc

    results: list[dict] = []
    try:
        for entry in manifest["entries"]:
            rel = entry["path"]
            expected = {"size": entry["size"], "sha256": entry["sha256"]}
            try:
                parts = split_safe_components(rel)
            except ValueError as exc:
                results.append(_missing_source_entry(STATUS_UNSAFE, rel, expected, str(exc)))
                continue
            target_abs = os.path.join(dest_abs, *parts)
            target_ext = extended_path(target_abs)
            if _find_symlink_parent(dest_abs, parts):
                results.append(_missing_source_entry(STATUS_UNSAFE, rel, expected, "symlink in destination path"))
                continue

            exists = os.path.exists(target_ext)
            if exists:
                if not os.path.isfile(target_ext):
                    results.append(
                        _missing_source_entry(STATUS_CONFLICT_NOT_FILE, rel, expected, "destination path is not a regular file")
                    )
                    continue
                try:
                    actual_sha, actual_size = sha256_file_long(target_ext)
                except OSError as exc:
                    results.append(_missing_source_entry(STATUS_CONFLICT, rel, expected, f"cannot read existing file: {exc}"))
                    continue
                if actual_size == expected["size"] and actual_sha == expected["sha256"]:
                    results.append(
                        {
                            "path": rel,
                            "status": STATUS_PRESENT,
                            "size": actual_size,
                            "sha256": actual_sha,
                        }
                    )
                else:
                    results.append(
                        {
                            "path": rel,
                            "status": STATUS_CONFLICT,
                            "expected_size": expected["size"],
                            "expected_sha256": expected["sha256"],
                            "actual_size": actual_size,
                            "actual_sha256": actual_sha,
                            "error": "existing file differs from manifest; not overwritten",
                        }
                    )
                continue

            # Missing in destination: find in source.
            if archive_path is not None:
                info = (zip_map or {}).get(rel)
                if info is None:
                    results.append(_missing_source_entry(STATUS_UNRECOVERABLE, rel, expected, "not present in ZIP archive"))
                    continue
                if dry_run:
                    if int(info.file_size) != expected["size"]:
                        results.append(
                            _missing_source_entry(
                                STATUS_UNRECOVERABLE, rel, expected,
                                f"archive member size {info.file_size} differs from manifest",
                            )
                        )
                    else:
                        results.append(
                            {
                                "path": rel,
                                "status": STATUS_WOULD_RECOVER,
                                "size": expected["size"],
                                "sha256": expected["sha256"],
                                "source": "archive",
                            }
                        )
                    continue
                try:
                    _extract_zip_member(zf_context, info, target_abs, expected)
                except Exception as exc:
                    results.append(_missing_source_entry(STATUS_FAILED, rel, expected, str(exc)))
                    continue
            else:
                src_abs = os.path.join(source_root, *parts)
                src_ext = extended_path(src_abs)
                if not os.path.isfile(src_ext):
                    results.append(_missing_source_entry(STATUS_UNRECOVERABLE, rel, expected, "not present in source directory"))
                    continue
                if dry_run:
                    try:
                        src_size = os.path.getsize(src_ext)
                    except OSError as exc:
                        results.append(_missing_source_entry(STATUS_FAILED, rel, expected, f"cannot stat source file: {exc}"))
                        continue
                    if src_size != expected["size"]:
                        results.append(
                            _missing_source_entry(
                                STATUS_FAILED, rel, expected,
                                f"source file size {src_size} differs from manifest",
                            )
                        )
                    else:
                        results.append(
                            {
                                "path": rel,
                                "status": STATUS_WOULD_RECOVER,
                                "size": expected["size"],
                                "sha256": expected["sha256"],
                                "source": "directory",
                            }
                        )
                    continue
                try:
                    _copy_source_file(src_abs, target_abs, expected)
                except Exception as exc:
                    results.append(_missing_source_entry(STATUS_FAILED, rel, expected, str(exc)))
                    continue

            # Final verification of the recovered file.
            try:
                actual_sha, actual_size = sha256_file_long(target_ext)
            except OSError as exc:
                results.append(_missing_source_entry(STATUS_FAILED, rel, expected, f"cannot verify recovered file: {exc}"))
                continue
            if actual_size != expected["size"] or actual_sha != expected["sha256"]:
                try:
                    os.unlink(target_ext)
                except OSError:
                    pass
                results.append(
                    _missing_source_entry(STATUS_FAILED, rel, expected, "verification after recovery failed; recovered file removed")
                )
                continue
            results.append(
                {
                    "path": rel,
                    "status": STATUS_RECOVERED,
                    "size": actual_size,
                    "sha256": actual_sha,
                    "source": "archive" if archive_path is not None else "directory",
                }
            )
    finally:
        if zf_context is not None:
            zf_context.close()

    def count(status: str) -> int:
        return sum(1 for item in results if item["status"] == status)

    present = count(STATUS_PRESENT)
    recovered = count(STATUS_RECOVERED)
    would = count(STATUS_WOULD_RECOVER)
    conflicts = count(STATUS_CONFLICT) + count(STATUS_CONFLICT_NOT_FILE)
    unrecoverable = count(STATUS_UNRECOVERABLE)
    failed = count(STATUS_FAILED)
    unsafe = count(STATUS_UNSAFE)
    total = len(results)
    ok = (conflicts + unrecoverable + failed + unsafe) == 0
    if not dry_run:
        ok = ok and (present + recovered == total)
    summary = {
        "expected": total,
        "present_verified": present,
        "missing": total - present - conflicts - unsafe,
        "recovered": recovered,
        "would_recover": would,
        "conflicts": conflicts,
        "unrecoverable": unrecoverable,
        "failed": failed,
        "unsafe_paths": unsafe,
        "ok": ok,
    }
    report = {
        "tool": f"{SERVICE}-recover",
        "version": VERSION,
        "generated_at": now_iso(),
        "dry_run": bool(dry_run),
        "destination": dest_abs,
        "archive": str(archive_path) if archive_path is not None else None,
        "source_dir": source_root,
        "manifest_source": manifest.get("source") or "",
        "summary": summary,
        "files": results,
    }
    skipped = list(manifest.get("skipped_unsafe") or []) + list(manifest.get("ignored") or [])
    if skipped:
        report["ignored_source_entries"] = skipped
    return report


def build_report_markdown(report: dict) -> str:
    """Optional human-readable Markdown rendering of a recovery report."""
    s = report["summary"]
    lines = [
        "# LanMigrate recovery report",
        "",
        f"- Generated: {report.get('generated_at')}",
        f"- Dry run: {'yes' if report.get('dry_run') else 'no'}",
        f"- Destination: `{report.get('destination')}`",
        f"- Archive: `{report.get('archive')}`" if report.get("archive") else f"- Source directory: `{report.get('source_dir')}`",
        f"- Result: {'OK' if s.get('ok') else 'INCOMPLETE'}",
        "",
        "| Metric | Count |",
        "|---|---|",
    ]
    for key in ("expected", "present_verified", "missing", "recovered", "would_recover", "conflicts", "unrecoverable", "failed", "unsafe_paths"):
        lines.append(f"| {key} | {s.get(key, 0)} |")
    problems = [f for f in report.get("files", []) if f.get("status") in BLOCKING_STATUSES]
    if problems:
        lines += ["", "## Items needing attention", ""]
        for item in problems:
            lines.append(f"- `{item.get('status')}` — `{item.get('path')}`: {item.get('error', '')}")
    recovered = [f for f in report.get("files", []) if f.get("status") in (STATUS_RECOVERED, STATUS_WOULD_RECOVER)]
    if recovered:
        lines += ["", "## " + ("Would recover" if report.get("dry_run") else "Recovered"), ""]
        for item in recovered:
            lines.append(f"- `{item.get('path')}` ({item.get('size')} bytes, sha256 `{str(item.get('sha256'))[:16]}...`)")
    return "\n".join(lines) + "\n"
