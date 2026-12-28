"""Tests for LanMigrate 1.1.0 features: TLS, inbox uploads, certificates, long-path recovery."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from lanmigrate import bundle as bundle_lib
from lanmigrate import certs as certs_lib
from lanmigrate import client as client_lib
from lanmigrate import recover as recover_lib
from lanmigrate import server as server_lib
from lanmigrate.cli import main as cli_main
from lanmigrate.client import ApiClient, ApiError, download_resource
from lanmigrate.common import (
    LanMigrateError,
    ValidationError,
    make_connection_code,
    parse_connection_code,
)

try:
    import cryptography  # noqa: F401
    HAS_CRYPTO = True
except Exception:  # pragma: no cover
    HAS_CRYPTO = False


def run_cli(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli_main(list(argv))
        except SystemExit as exc:
            code = int(exc.code or 0)
    return code, out.getvalue(), err.getvalue()


def rmtree_long(path):
    shutil.rmtree(recover_lib.extended_path(path), ignore_errors=True)


class ServerFixture(unittest.TestCase):
    """Starts a loopback server (plain HTTP) with one sample catalog resource."""

    tls = False

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lanmigrate-v110-"))
        self.addCleanup(rmtree_long, self.tmp)
        self.data = self.tmp / "server-data"
        self.payload = bytes(range(256)) * 200
        self.sample = self.tmp / "sample.bin"
        self.sample.write_bytes(self.payload)
        server_lib.add_resource(self.data, self.sample, resource_id="sample-bin", name="Sample Binary")
        self.httpd = None
        self.thread = None
        self.tls_ca = None
        if self.tls:
            if not HAS_CRYPTO:
                self.skipTest("cryptography is not installed")
            tls_dir = self.tmp / "tls"
            info = certs_lib.generate_ca_and_server_cert(tls_dir, ips=["127.0.0.1"], dns_names=["localhost"])
            self.tls_ca = info["ca_cert"]
            server_lib.ensure_config(self.data, tls_cert=info["server_fullchain"], tls_key=info["server_key"])
        else:
            server_lib.ensure_config(self.data)
        self.cfg = server_lib.ensure_config(self.data)
        self.token = self.cfg["token"]
        self.httpd = server_lib.create_server(
            self.data, host="127.0.0.1", port=0, discovery=True, discovery_port=0
        )
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        self.thread.start()
        self.scheme = "https" if self.tls else "http"
        self.url = f"{self.scheme}://127.0.0.1:{self.port}"

    def tearDown(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            if self.httpd.discovery is not None:
                self.httpd.discovery.stop()
        if self.thread is not None:
            self.thread.join(timeout=3)


class InboxTests(ServerFixture):
    def test_upload_list_and_overwrite(self):
        api = ApiClient(self.url, self.token, timeout=5.0)
        first = api.upload_file(self.sample, name="incoming.bin", quiet=True)
        self.assertTrue(first["ok"])
        self.assertEqual(first["name"], "incoming.bin")
        self.assertEqual(first["size"], len(self.payload))
        self.assertEqual(first["sha256"], hashlib.sha256(self.payload).hexdigest())
        self.assertEqual((self.data / "inbox" / "incoming.bin").read_bytes(), self.payload)

        files = api.list_inbox()
        self.assertEqual([(f["name"], f["size"]) for f in files], [("incoming.bin", len(self.payload))])

        # Same name without overwrite is a conflict.
        other = self.tmp / "other.bin"
        other.write_bytes(b"different bytes")
        with self.assertRaises(ApiError) as ctx:
            api.upload_file(other, name="incoming.bin", quiet=True)
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual((self.data / "inbox" / "incoming.bin").read_bytes(), self.payload)

        replaced = api.upload_file(other, name="incoming.bin", overwrite=True, quiet=True)
        self.assertTrue(replaced["overwritten"])
        self.assertEqual((self.data / "inbox" / "incoming.bin").read_bytes(), b"different bytes")
        self.assertEqual(api.list_inbox()[0]["size"], len(b"different bytes"))

    def test_upload_cli_and_requires_auth(self):
        cfg_path = self.tmp / "client.json"
        cfg_path.write_text(json.dumps({"url": self.url, "token": self.token}), encoding="utf-8")
        code, out, err = run_cli(
            "client", "upload", str(self.sample), "--name", "cli.bin", "--config", str(cfg_path),
            "--quiet", "--json",
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["name"], "cli.bin")
        self.assertEqual(result["sha256"], hashlib.sha256(self.payload).hexdigest())

        code, out, err = run_cli("server", "inbox", "--data", str(self.data), "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual([f["name"] for f in json.loads(out)], ["cli.bin"])

        # Missing token: raw PUT must be rejected and nothing written.
        request = urllib.request.Request(self.url + "/api/inbox/evil.bin", data=b"x", method="PUT")
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 401)
        ctx.exception.close()
        self.assertFalse((self.data / "inbox" / "evil.bin").exists())

    def test_upload_validation_and_checksum(self):
        # Unsafe name is rejected.
        req = urllib.request.Request(
            self.url + "/api/inbox/..%2Fescape.txt",
            data=b"nope",
            headers={"Authorization": f"Bearer {self.token}"},
            method="PUT",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()
        self.assertFalse((self.data / "inbox" / "escape.txt").exists())

        # Wrong declared checksum is rejected and partial file removed.
        bad = urllib.request.Request(
            self.url + "/api/inbox/bad.txt",
            data=b"content",
            headers={
                "Authorization": f"Bearer {self.token}",
                "X-Checksum-Sha256": "0" * 64,
            },
            method="PUT",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(bad, timeout=5)
        self.assertEqual(ctx2.exception.code, 400)
        ctx2.exception.close()
        self.assertFalse((self.data / "inbox" / "bad.txt").exists())
        self.assertEqual(list((self.data / "inbox").glob("*.part")), [])
        self.assertEqual(list((self.data / "inbox").iterdir()), [])


class TlsTests(ServerFixture):
    tls = True

    def test_tls_api_and_download_with_ca(self):
        self.assertTrue(self.httpd.tls)
        self.assertEqual(self.httpd.scheme, "https")
        api = ApiClient(self.url, self.token, timeout=5.0, ca=self.tls_ca)
        info = api.ping()
        self.assertEqual(info["service"], "lanmigrate")
        self.assertEqual([r["id"] for r in api.list_catalog()], ["sample-bin"])
        result = download_resource(api, "sample-bin", dest_dir=self.tmp / "dl", quiet=True)
        self.assertEqual(result.read_bytes(), self.payload)

    def test_tls_without_or_with_wrong_ca_fails(self):
        with self.assertRaises(ApiError) as ctx:
            ApiClient(self.url, self.token, timeout=5.0).ping()
        self.assertIn("cannot reach", str(ctx.exception))
        if HAS_CRYPTO:
            other = self.tmp / "other-tls"
            wrong = certs_lib.generate_ca_and_server_cert(other, ips=["127.0.0.1"], dns_names=["localhost"])
            bad_api = ApiClient(self.url, self.token, timeout=5.0, ca=wrong["ca_cert"])
            with self.assertRaises(ApiError):
                bad_api.ping()

    def test_tls_discovery_and_connection_code(self):
        results = client_lib.discover_servers(timeout=0.6, port=self.httpd.discovery.port, target="127.0.0.1")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["url"], self.url)
        self.assertTrue(results[0]["tls"])
        code = server_lib.connection_code(self.cfg, "192.168.50.10")
        self.assertEqual(code, server_lib.connection_code(self.cfg, "192.168.50.10", scheme="https"))
        url, token = parse_connection_code(code)
        self.assertEqual(url, "https://192.168.50.10:18870")
        self.assertEqual(token, self.token)

    def test_tls_upload_and_configure_cli(self):
        cfg_path = self.tmp / "client.json"
        code = make_connection_code(self.url, self.token)
        rc, out, err = run_cli("client", "configure", "--code", code, "--ca", self.tls_ca, "--config", str(cfg_path))
        self.assertEqual(rc, 0, err)
        saved = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["ca"], str(Path(self.tls_ca).resolve()))
        self.assertIn("Connection verified", out)
        # Re-running configure without --ca keeps the previously pinned CA.
        rc, out, err = run_cli("client", "configure", "--code", code, "--config", str(cfg_path))
        self.assertEqual(rc, 0, err)
        saved2 = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(saved2["ca"], str(Path(self.tls_ca).resolve()))

        rc, out, err = run_cli("client", "upload", str(self.sample), "--name", "tls.bin", "--config", str(cfg_path), "--quiet", "--json")
        self.assertEqual(rc, 0, err)
        uploaded = json.loads(out)
        self.assertEqual(uploaded["sha256"], hashlib.sha256(self.payload).hexdigest())
        self.assertEqual((self.data / "inbox" / "tls.bin").read_bytes(), self.payload)

    def test_tls_requires_both_cert_and_key(self):
        fresh_data = self.tmp / "fresh-data"
        with self.assertRaises(ValidationError):
            server_lib.create_server(fresh_data, host="127.0.0.1", port=0, discovery=False, tls_cert=self.tls_ca)


class CertsTests(unittest.TestCase):
    @unittest.skipUnless(HAS_CRYPTO, "cryptography is not installed")
    def test_certs_cli_create(self):
        tmp = tempfile.mkdtemp(prefix="lanmigrate-certs-")
        self.addCleanup(rmtree_long, tmp)
        out_dir = Path(tmp) / "tls"
        rc, out, err = run_cli("certs", "create", "--out", str(out_dir), "--ip", "192.168.50.10", "--json")
        self.assertEqual(rc, 0, err)
        info = json.loads(out)
        for key in ("ca.crt", "ca.key", "server.crt", "server.key", "server-fullchain.crt"):
            self.assertTrue((out_dir / key).is_file(), key)
        self.assertIn("192.168.50.10", info["ip_addresses"])
        self.assertIn("127.0.0.1", info["ip_addresses"])
        self.assertRegex(info["ca_fingerprint_sha256"], r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
        self.assertRegex(info["server_fingerprint_sha256"], r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")

        # Existing files are protected unless --force is given.
        rc, out, err = run_cli("certs", "create", "--out", str(out_dir), "--ip", "192.168.50.10")
        self.assertEqual(rc, 1)
        self.assertIn("already exist", err)
        rc, out, err = run_cli("certs", "create", "--out", str(out_dir), "--ip", "192.168.50.10", "--force", "--json")
        self.assertEqual(rc, 0, err)


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="lanmigrate-recover-"))
        self.addCleanup(rmtree_long, self.tmp)
        self.archive = self.tmp / "bundle.zip"
        # A fictional documentation tree; some member paths exceed the Windows 260-character limit.
        self.long_prefix = "/".join(
            f"segment-{i:02d}-with-a-descriptive-name" for i in range(1, 10)
        )
        self.files = {
            f"docs/{self.long_prefix}/release-notes.md": b"# Release notes\n\n" + b"Long path fictional content. " * 20,
            f"docs/{self.long_prefix}/nested/dependency-map.md": b"# Dependency map\n\n" * 30,
            "docs/guide.md": b"# Guide\n\nShort fictional file.\n",
            "docs/conflict.md": b"# Expected content\n",
        }
        with zipfile.ZipFile(self.archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for rel, data in self.files.items():
                zf.writestr(rel, data)
        self.long_rel = f"docs/{self.long_prefix}/release-notes.md"
        self.assertGreater(len(self.long_rel), 260)

    def _dest_file(self, root: Path, rel: str) -> Path:
        return Path(recover_lib.extended_path(str(root))) / Path(*rel.split("/"))

    def test_manifest_from_zip(self):
        manifest = recover_lib.build_manifest_from_zip(self.archive)
        self.assertEqual(len(manifest["entries"]), len(self.files))
        by_path = {e["path"]: e for e in manifest["entries"]}
        for rel, data in self.files.items():
            self.assertEqual(by_path[rel]["size"], len(data))
            self.assertEqual(by_path[rel]["sha256"], hashlib.sha256(data).hexdigest())

    def test_dry_run_does_not_create_destination(self):
        dest = self.tmp / "missing-dest"
        report = recover_lib.recover_files(dest, archive=self.archive, dry_run=True)
        self.assertTrue(report["dry_run"])
        self.assertFalse(dest.exists())
        s = report["summary"]
        self.assertEqual(s["expected"], len(self.files))
        self.assertEqual(s["missing"], len(self.files))
        self.assertEqual(s["would_recover"], len(self.files))
        self.assertEqual(s["recovered"], 0)
        self.assertTrue(s["ok"])
        self.assertTrue(all(item["status"] == recover_lib.STATUS_WOULD_RECOVER for item in report["files"]))

    def test_recovers_long_paths_and_never_overwrites(self):
        dest = self.tmp / "dest"
        dest.mkdir()
        # Existing verified file must be left untouched.
        (dest / "docs").mkdir()
        (dest / "docs" / "guide.md").write_bytes(self.files["docs/guide.md"])
        # Existing conflicting file must not be overwritten.
        (dest / "docs" / "conflict.md").write_bytes(b"user-modified content")

        report = recover_lib.recover_files(dest, archive=self.archive)
        by_path = {item["path"]: item for item in report["files"]}
        self.assertEqual(by_path["docs/guide.md"]["status"], recover_lib.STATUS_PRESENT)
        self.assertEqual(by_path["docs/conflict.md"]["status"], recover_lib.STATUS_CONFLICT)
        self.assertEqual((dest / "docs" / "conflict.md").read_bytes(), b"user-modified content")
        self.assertEqual((dest / "docs" / "guide.md").read_bytes(), self.files["docs/guide.md"])
        self.assertEqual(by_path[self.long_rel]["status"], recover_lib.STATUS_RECOVERED)

        recovered = self._dest_file(dest, self.long_rel)
        self.assertTrue(os.path.isfile(recover_lib.extended_path(str(recovered))))
        self.assertEqual(Path(recover_lib.extended_path(str(recovered))).read_bytes(), self.files[self.long_rel])
        s = report["summary"]
        self.assertEqual(s["conflicts"], 1)
        self.assertEqual(s["recovered"], len(self.files) - 2)
        self.assertFalse(s["ok"])
        # No temporary files left behind.
        leftovers = [p for p in dest.rglob("*") if p.name.startswith(".lanmigrate-")]
        self.assertEqual(leftovers, [])

    def test_manifest_checksum_mismatch_marks_failed_without_output(self):
        manifest = recover_lib.build_manifest_from_zip(self.archive)
        for entry in manifest["entries"]:
            if entry["path"] == "docs/guide.md":
                entry["sha256"] = "0" * 64
        dest = self.tmp / "dest-bad-manifest"
        report = recover_lib.recover_files(dest, archive=self.archive, manifest=manifest)
        by_path = {item["path"]: item for item in report["files"]}
        self.assertEqual(by_path["docs/guide.md"]["status"], recover_lib.STATUS_FAILED)
        self.assertIn("does not match manifest", by_path["docs/guide.md"]["error"])
        self.assertFalse((dest / "docs" / "guide.md").exists())
        self.assertFalse(report["summary"]["ok"])
        leftovers = [p for p in dest.rglob("*.part")] if dest.exists() else []
        self.assertEqual(leftovers, [])

    def test_unrecoverable_and_unsafe_paths(self):
        manifest = {
            "version": 1,
            "entries": [
                {"path": "docs/not-in-archive.md", "size": 1, "sha256": hashlib.sha256(b"x").hexdigest()},
                {"path": "../escape.txt", "size": 1, "sha256": hashlib.sha256(b"x").hexdigest()},
                {"path": "/absolute.txt", "size": 1, "sha256": hashlib.sha256(b"x").hexdigest()},
            ],
        }
        dest = self.tmp / "dest-unsafe"
        report = recover_lib.recover_files(dest, archive=self.archive, manifest=manifest)
        statuses = {item["path"]: item["status"] for item in report["files"]}
        self.assertEqual(statuses["docs/not-in-archive.md"], recover_lib.STATUS_UNRECOVERABLE)
        self.assertEqual(statuses["../escape.txt"], recover_lib.STATUS_UNSAFE)
        self.assertEqual(statuses["/absolute.txt"], recover_lib.STATUS_UNSAFE)
        self.assertFalse((self.tmp / "escape.txt").exists())
        self.assertFalse(report["summary"]["ok"])

    def test_source_directory_and_cli_report(self):
        src = self.tmp / "source"
        for rel, data in self.files.items():
            path = self._dest_file(src, rel)
            os.makedirs(os.path.dirname(str(path)), exist_ok=True)
            with open(recover_lib.extended_path(str(src / Path(*rel.split("/")))), "wb") as fh:
                fh.write(data)
        manifest_path = self.tmp / "manifest.json"
        code, out, err = run_cli("recover", "--source-dir", str(src), "--emit-manifest", str(manifest_path))
        self.assertEqual(code, 0, err)
        self.assertIn("Manifest written", out)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["entries"]), len(self.files))

        dest = self.tmp / "dest-cli"
        report_path = self.tmp / "reports" / "recovery.json"
        code, out, err = run_cli(
            "recover", "--source-dir", str(src), "--manifest", str(manifest_path), "--dest", str(dest),
            "--dry-run", "--report", str(report_path), "--json",
        )
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertTrue(report["dry_run"])
        self.assertFalse(dest.exists())
        self.assertTrue(report_path.is_file())

        code, out, err = run_cli(
            "recover", "--source-dir", str(src), "--manifest", str(manifest_path), "--dest", str(dest),
            "--report", str(report_path),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("result: OK", out)
        report2 = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertEqual(report2["summary"]["recovered"], len(self.files))
        self.assertEqual(
            Path(recover_lib.extended_path(str(self._dest_file(dest, self.long_rel)))).read_bytes(),
            self.files[self.long_rel],
        )
        # A second run verifies everything without writing.
        code, out, err = run_cli(
            "recover", "--source-dir", str(src), "--dest", str(dest), "--json",
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["summary"]["present_verified"], len(self.files))

    def test_manifest_validation_and_cli_report_markdown(self):
        with self.assertRaises(ValidationError):
            recover_lib.normalize_manifest({"entries": [{"path": "a.txt", "size": 1, "sha256": "bad"}]})
        with self.assertRaises(ValidationError):
            recover_lib.normalize_manifest({"entries": [
                {"path": "a.txt", "size": 1, "sha256": "0" * 64},
                {"path": "a.txt", "size": 1, "sha256": "0" * 64},
            ]})
        report = recover_lib.recover_files(self.tmp / "dest-md", archive=self.archive, dry_run=True)
        md = recover_lib.build_report_markdown(report)
        self.assertIn("LanMigrate recovery report", md)
        self.assertIn("Dry run: yes", md)

    def test_split_components_rejects_traversal(self):
        for bad in ("", "../x", "a/../../x", "/abs", "C:/drive", "a/b:c", "a/\x00b"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    recover_lib.split_safe_components(bad)
        self.assertEqual(recover_lib.split_safe_components("docs//a/./b.md"), ("docs", "a", "b.md"))
        if os.name == "nt":
            self.assertTrue(recover_lib.extended_path("C:/Temp/x").startswith("\\\\?\\"))


class BundleTests(unittest.TestCase):
    def setUp(self):
        try:
            self.sevenzip = bundle_lib.find_sevenzip()
        except LanMigrateError:
            self.skipTest("7-Zip CLI not available")
        self.tmp = Path(tempfile.mkdtemp(prefix="lanmigrate-bundle-"))
        self.addCleanup(rmtree_long, self.tmp)
        self.token = "fictional-token-for-bundle-tests-0001"
        self.cfg = self.tmp / "client.json"
        self.cfg.write_text(json.dumps({"url": "http://192.168.50.11:18870", "token": self.token}), encoding="utf-8")
        self.other_cfg = self.tmp / "other.json"
        self.other_cfg.write_text(json.dumps({"url": "http://192.168.50.11:18870", "token": "different-token-0002"}), encoding="utf-8")
        self.src = self.tmp / "handover"
        (self.src / "nested").mkdir(parents=True)
        (self.src / "notes.txt").write_text("fictional handover notes\n", encoding="utf-8")
        (self.src / "nested" / "data.bin").write_bytes(bytes(range(64)) * 10)
        self.archive = self.tmp / "out" / "handover.7z"

    def test_key_derivation_is_deterministic_and_token_dependent(self):
        key1 = bundle_lib.derive_bundle_key(self.token)
        key2 = bundle_lib.derive_bundle_key(self.token)
        key3 = bundle_lib.derive_bundle_key(self.token + "x")
        self.assertEqual(key1, key2)
        self.assertNotEqual(key1, key3)
        self.assertEqual(len(key1), 64)
        self.assertNotIn(self.token, key1)
        with self.assertRaises(ValidationError):
            bundle_lib.derive_bundle_key("  ")

    def test_pack_list_unpack_and_wrong_token(self):
        packed = bundle_lib.pack_bundle(self.src, self.archive, self.cfg, sevenzip=self.sevenzip)
        self.assertTrue(packed["ok"])
        self.assertTrue(self.archive.is_file())
        self.assertEqual(packed["sha256"], hashlib.sha256(self.archive.read_bytes()).hexdigest())
        self.assertNotIn(self.token.encode(), self.archive.read_bytes())

        listed = bundle_lib.list_bundle(self.archive, self.cfg, sevenzip=self.sevenzip)
        self.assertTrue(listed["ok"])
        names = [e.get("Path", "").replace("\\", "/") for e in listed["entries"]]
        self.assertIn("handover/notes.txt", names)

        with self.assertRaises(LanMigrateError):
            bundle_lib.list_bundle(self.archive, self.other_cfg, sevenzip=self.sevenzip)

        # --test verifies without extracting.
        tested = bundle_lib.unpack_bundle(self.archive, self.tmp / "unused", self.cfg, sevenzip=self.sevenzip, dry_run=True)
        self.assertTrue(tested["dry_run"])
        self.assertFalse((self.tmp / "unused").exists())
        with self.assertRaises(LanMigrateError):
            bundle_lib.unpack_bundle(self.archive, self.tmp / "unused", self.other_cfg, sevenzip=self.sevenzip, dry_run=True)

        dest = self.tmp / "restored"
        result = bundle_lib.unpack_bundle(self.archive, dest, self.cfg, sevenzip=self.sevenzip)
        self.assertEqual(result["files"], 2)
        self.assertEqual((dest / "handover" / "notes.txt").read_text(encoding="utf-8"), "fictional handover notes\n")
        self.assertEqual((dest / "handover" / "nested" / "data.bin").read_bytes(), bytes(range(64)) * 10)

        # Non-empty destination is protected unless force is used.
        with self.assertRaises(ValidationError):
            bundle_lib.unpack_bundle(self.archive, dest, self.cfg, sevenzip=self.sevenzip)
        with self.assertRaises(ValidationError):
            bundle_lib.pack_bundle(self.src, self.archive, self.cfg, sevenzip=self.sevenzip)
        bundle_lib.pack_bundle(self.src, self.archive, self.cfg, sevenzip=self.sevenzip, force=True)
        with self.assertRaises(ValidationError):
            bundle_lib.pack_bundle(self.src, self.src / "inside.7z", self.cfg, sevenzip=self.sevenzip)

    def test_bundle_cli_roundtrip(self):
        rc, out, err = run_cli(
            "bundle", "pack", str(self.src), str(self.archive), "--config", str(self.cfg),
            "--sevenzip", self.sevenzip, "--json",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(json.loads(out)["archive"], str(self.archive.resolve()))
        rc, out, err = run_cli(
            "bundle", "list", str(self.archive), "--config", str(self.cfg),
            "--sevenzip", self.sevenzip,
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("handover/notes.txt", out.replace("\\", "/"))
        rc, out, err = run_cli(
            "bundle", "unpack", str(self.archive), str(self.tmp / "cli-dest"), "--config", str(self.cfg),
            "--sevenzip", self.sevenzip, "--test",
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("nothing extracted", out)
        rc, out, err = run_cli(
            "bundle", "unpack", str(self.archive), str(self.tmp / "cli-dest"), "--config", str(self.cfg),
            "--sevenzip", self.sevenzip, "--json",
        )
        self.assertEqual(rc, 0, err)
        self.assertTrue((self.tmp / "cli-dest" / "handover" / "notes.txt").is_file())


if __name__ == "__main__":
    unittest.main()
