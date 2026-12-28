"""End-to-end tests for LanMigrate (stdlib unittest, no network access needed)."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from lanmigrate import client as client_lib
from lanmigrate import server as server_lib
from lanmigrate.cli import main as cli_main
from lanmigrate.client import (
    ApiClient,
    ApiError,
    AwaitTimeout,
    await_request,
    discover_servers,
    download_resource,
)
from lanmigrate.common import (
    DEFAULT_PORT,
    SERVICE,
    VERSION,
    LanMigrateError,
    NotFoundError,
    ValidationError,
    format_size,
    is_sensitive_path,
    make_connection_code,
    parse_connection_code,
    safe_filename,
    sha256_file,
    slugify,
)


def run_cli(*argv):
    """Run the CLI in-process and capture (exit_code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli_main(list(argv))
        except SystemExit as exc:  # argparse errors
            code = int(exc.code or 0)
    return code, out.getvalue(), err.getvalue()


class CommonTests(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(slugify("Migrate Me! 2026"), "migrate-me-2026")
        self.assertEqual(slugify("  "), "resource")
        self.assertEqual(slugify("Configuração Geral"), "configuracao-geral")

    def test_safe_filename(self):
        self.assertEqual(safe_filename("..\\..\\evil<name>.txt"), "evil_name_.txt")
        self.assertEqual(safe_filename("CON.txt"), "_CON.txt")
        self.assertEqual(safe_filename(""), "file")
        self.assertEqual(safe_filename("../../dir"), "dir")
        self.assertEqual(safe_filename("../../dir/"), "file")

    def test_sensitive_detection(self):
        for name in (
            "C:/Users/alex/.ssh/id_ed25519",
            "backup/id_rsa",
            "data/token.json",
            "browser/Login Data",
            "browser/Cookies",
            "config/.env",
            "config/.env.production",
            "vault/passwords.kdbx",
            "keys/server.pem",
            "creds/.netrc",
        ):
            with self.subTest(name=name):
                self.assertTrue(is_sensitive_path(name))
        for name in (
            "C:/Users/alex/Documents/report.pdf",
            "/home/alex/downloads/drivers.7z",
            "mail/archive.pst",
            "photos/holiday.jpg",
        ):
            with self.subTest(name=name):
                self.assertFalse(is_sensitive_path(name))

    def test_connection_code_roundtrip(self):
        url = "http://192.168.50.10:18870"
        token = "example-token-with_underscores-and-dashes"
        code = make_connection_code(url, token)
        self.assertTrue(code.startswith("LMG1-"))
        self.assertEqual(parse_connection_code(code), (url, token))
        # Override URL generation helper roundtrip
        self.assertEqual(parse_connection_code(code + "="), (url, token))

    def test_connection_code_rejects_garbage(self):
        for bad in ("", "nope", "LMG1-", "LMG1-***", "LMG1-" + "A" * 40):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    parse_connection_code(bad)

    def test_format_size(self):
        self.assertEqual(format_size(0), "0 B")
        self.assertEqual(format_size(1536), "1.5 KiB")
        self.assertEqual(format_size(5 * 1024**3), "5.0 GiB")
        self.assertEqual(format_size(None), "?")


class LiveServerTestCase(unittest.TestCase):
    """Starts a real server on an ephemeral loopback port for every test."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="lanmigrate-test-")
        self.root = Path(self.tmp.name)
        self.data = self.root / "server-data"
        cfg = server_lib.ensure_config(self.data)
        self.token = cfg["token"]
        self.payload = bytes(range(256)) * 1200  # 307,200 deterministic bytes
        self.sample = self.root / "sample.bin"
        self.sample.write_bytes(self.payload)
        self.entry = server_lib.add_resource(
            self.data,
            self.sample,
            resource_id="sample-bin",
            name="Sample Binary",
            category="bundle",
            description="Deterministic test payload",
        )
        self.httpd = server_lib.create_server(
            self.data, host="127.0.0.1", port=0, discovery=True, discovery_port=0
        )
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.port}"
        self.api = ApiClient(self.url, self.token, timeout=5.0)

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        if self.httpd.discovery is not None:
            self.httpd.discovery.stop()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    # -- helpers ---------------------------------------------------------
    def raw_request(self, path, headers=None, method="GET", data=None):
        request = urllib.request.Request(self.url + path, headers=headers or {}, method=method, data=data)
        return urllib.request.urlopen(request, timeout=5)

    def auth_headers(self, **extra):
        headers = {"Authorization": f"Bearer {self.token}"}
        headers.update(extra)
        return headers


class CatalogTests(LiveServerTestCase):
    def test_add_refuses_sensitive_names(self):
        secret = self.root / "token.json"
        secret.write_text('{"token": "fake"}', encoding="utf-8")
        with self.assertRaises(ValidationError):
            server_lib.add_resource(self.data, secret)
        entry = server_lib.add_resource(self.data, secret, allow_sensitive=True)
        self.assertEqual(entry["id"], "token")
        self.assertEqual(server_lib.remove_resource(self.data, "token")["id"], "token")

    def test_add_generates_unique_ids_and_can_copy(self):
        other = self.root / "copy" / "sample.bin"
        other.parent.mkdir()
        other.write_bytes(b"second copy")
        entry = server_lib.add_resource(self.data, other, copy=True, category="Config Files")
        self.assertEqual(entry["id"], "sample")
        self.assertEqual(entry["category"], "config-files")
        stored = list((self.data / "files").glob("sample__sample.bin"))
        self.assertEqual(len(stored), 1)
        self.assertTrue(stored[0].is_file())
        # A second file with the same stem gets a numeric suffix.
        third = self.root / "copy2" / "sample.bin"
        third.parent.mkdir()
        third.write_bytes(b"third copy")
        self.assertEqual(server_lib.add_resource(self.data, third)["id"], "sample-2")
        server_lib.remove_resource(self.data, "sample", delete_copied=True)
        self.assertFalse(stored[0].exists())

    def test_explicit_duplicate_id_is_rejected(self):
        with self.assertRaises(ValidationError):
            server_lib.add_resource(self.data, self.sample, resource_id="sample-bin")
        with self.assertRaises(ValidationError):
            server_lib.add_resource(self.data, self.sample, resource_id="Bad ID!")

    def test_missing_file_is_reported_unavailable(self):
        extra = self.root / "extra.bin"
        extra.write_bytes(b"temporary")
        entry = server_lib.add_resource(self.data, extra, resource_id="extra")
        self.assertTrue(entry["available"])
        extra.unlink()
        entry = server_lib.get_resource(self.data, "extra")
        self.assertFalse(entry["available"])
        self.assertIn("missing", entry["error"])
        with self.assertRaises(NotFoundError) as ctx:
            download_resource(self.api, "extra", dest_dir=self.root / "out", quiet=True)
        self.assertIn("missing", str(ctx.exception))

    def test_refresh_detects_changed_content(self):
        before = server_lib.get_resource(self.data, "sample-bin")
        self.sample.write_bytes(self.payload + b"extra")
        after = server_lib.get_resource(self.data, "sample-bin")
        self.assertNotEqual(before["sha256"], after["sha256"])
        self.assertEqual(after["size"], len(self.payload) + 5)
        self.assertEqual(after["sha256"], hashlib.sha256(self.payload + b"extra").hexdigest())

    def test_missing_resource_raises_not_found(self):
        with self.assertRaises(NotFoundError):
            server_lib.get_resource(self.data, "does-not-exist")


class HttpApiTests(LiveServerTestCase):
    def test_requires_token(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.raw_request("/api/ping")
        self.assertEqual(ctx.exception.code, 401)
        self.assertIn("Bearer", ctx.exception.headers.get("WWW-Authenticate", ""))
        ctx.exception.close()

        bad = ApiClient(self.url, "wrong-token")
        with self.assertRaises(ApiError) as ctx2:
            bad.ping()
        self.assertEqual(ctx2.exception.status, 401)
        self.assertIn("authentication failed", str(ctx2.exception))

    def test_ping_and_catalog(self):
        info = self.api.ping()
        self.assertTrue(info["ok"])
        self.assertEqual(info["service"], SERVICE)
        self.assertEqual(info["version"], VERSION)

        resources = self.api.list_catalog()
        by_id = {res["id"]: res for res in resources}
        self.assertIn("sample-bin", by_id)
        entry = by_id["sample-bin"]
        self.assertEqual(entry["size"], len(self.payload))
        self.assertEqual(entry["sha256"], hashlib.sha256(self.payload).hexdigest())
        self.assertNotIn("path", entry)
        self.assertNotIn("stored", entry)

    def test_unknown_endpoint_and_resource(self):
        with self.assertRaises(ApiError) as ctx:
            self.api._json_request("GET", "/api/nope")
        self.assertEqual(ctx.exception.status, 404)
        with self.assertRaises(ApiError) as ctx2:
            self.api.get_resource("unknown-id")
        self.assertEqual(ctx2.exception.status, 404)

    def test_unsupported_method_returns_405_json(self):
        request = urllib.request.Request(
            self.url + "/api/ping", headers=self.auth_headers(), method="DELETE"
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 405)
        self.assertEqual(ctx.exception.headers.get("Allow"), "GET, POST, PUT")
        body = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertEqual(body, {"ok": False, "error": "method not allowed"})
        ctx.exception.close()

    def test_download_full_and_headers(self):
        with self.raw_request("/api/catalog/sample-bin/download", self.auth_headers()) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(int(resp.headers["Content-Length"]), len(self.payload))
            self.assertEqual(resp.headers["Accept-Ranges"], "bytes")
            self.assertEqual(resp.headers["X-Checksum-Sha256"], hashlib.sha256(self.payload).hexdigest())
            self.assertEqual(hashlib.sha256(resp.read()).hexdigest(), hashlib.sha256(self.payload).hexdigest())
            self.assertIn("sample.bin", resp.headers["Content-Disposition"])

    def test_download_ranges(self):
        cases = [
            ("bytes=100-199", 206, self.payload[100:200], "bytes 100-199/307200"),
            ("bytes=307000-", 206, self.payload[307000:], "bytes 307000-307199/307200"),
            ("bytes=-100", 206, self.payload[-100:], "bytes 307100-307199/307200"),
            ("bytes=0-999999", 206, self.payload, "bytes 0-307199/307200"),
        ]
        for header, expected_status, expected_body, content_range in cases:
            with self.subTest(header=header):
                with self.raw_request(
                    "/api/catalog/sample-bin/download", self.auth_headers(Range=header)
                ) as resp:
                    self.assertEqual(resp.status, expected_status)
                    self.assertEqual(resp.headers["Content-Range"], content_range)
                    self.assertEqual(resp.read(), expected_body)

    def test_invalid_ranges_return_416(self):
        for header in ("bytes=999999-", "bytes=200-100", "bytes=abc", "items=0-10", "bytes=0-1,5-9"):
            with self.subTest(header=header):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self.raw_request("/api/catalog/sample-bin/download", self.auth_headers(Range=header))
                self.assertEqual(ctx.exception.code, 416)
                self.assertEqual(ctx.exception.headers.get("Content-Range"), "bytes */307200")
                ctx.exception.close()

    def test_request_queue_flow(self):
        req = self.api.create_request("Please confirm the next step.", sender="agent-dest", category="agent")
        self.assertEqual(req["status"], "pending")
        self.assertRegex(req["id"], r"^req-\d{8}-\d{6}-[0-9a-f]{4}$")
        self.assertEqual(req["sender"], "agent-dest")
        self.assertIsNone(req["reply"])

        pending = self.api.list_requests("pending")
        self.assertEqual([r["id"] for r in pending], [req["id"]])

        answered = server_lib.reply_request(self.data, req["id"], "Proceed with step 2.\nNothing else needed.")
        self.assertEqual(answered["status"], "answered")
        self.assertEqual(self.api.get_request(req["id"])["reply"], "Proceed with step 2.\nNothing else needed.")
        self.assertEqual(self.api.list_requests("pending"), [])
        self.assertEqual([r["id"] for r in self.api.list_requests("answered")], [req["id"]])

        # Reply through the HTTP API as well.
        req2 = self.api.create_request("Second question?", sender="agent-dest")
        replied = self.api.reply_request(req2["id"], "Second answer.")
        self.assertEqual(replied["status"], "answered")
        self.assertEqual(replied["reply"], "Second answer.")

    def test_request_validation(self):
        with self.assertRaises(ApiError) as ctx:
            self.api.create_request("   ")
        self.assertEqual(ctx.exception.status, 400)
        with self.assertRaises(ApiError) as ctx2:
            self.api.create_request("x" * (16 * 1024 + 1))
        self.assertEqual(ctx2.exception.status, 400)
        with self.assertRaises(ApiError) as ctx3:
            self.api.reply_request("req-20260101-000000-ffff", "nobody asked")
        self.assertEqual(ctx3.exception.status, 404)

        bad_json = urllib.request.Request(
            self.url + "/api/requests",
            data=b"{not json",
            headers=self.auth_headers(**{"Content-Type": "application/json"}),
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx4:
            urllib.request.urlopen(bad_json, timeout=5)
        self.assertEqual(ctx4.exception.code, 400)
        ctx4.exception.close()

    def test_oversized_body_is_rejected_with_413(self):
        big = json.dumps({"message": "x" * (70 * 1024)}).encode("utf-8")
        request = urllib.request.Request(
            self.url + "/api/requests",
            data=big,
            headers=self.auth_headers(**{"Content-Type": "application/json"}),
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(ctx.exception.code, 413)
        ctx.exception.close()


class DownloadTests(LiveServerTestCase):
    def test_download_and_verify(self):
        dest = self.root / "dest"
        result = download_resource(self.api, "sample-bin", dest_dir=dest, quiet=True)
        self.assertEqual(result, dest / "sample.bin")
        self.assertEqual(result.read_bytes(), self.payload)
        self.assertFalse((dest / "sample.bin.part").exists())

        # Second call with the verified file already present is a no-op.
        again = download_resource(self.api, "sample-bin", dest_dir=dest, quiet=True)
        self.assertEqual(again, result)
        self.assertEqual(result.read_bytes(), self.payload)

    def test_conflicting_destination_requires_force(self):
        dest = self.root / "dest"
        dest.mkdir()
        target = dest / "sample.bin"
        target.write_bytes(b"different content")
        with self.assertRaises(LanMigrateError) as ctx:
            download_resource(self.api, "sample-bin", dest_dir=dest, quiet=True)
        self.assertIn("different content", str(ctx.exception))
        forced = download_resource(self.api, "sample-bin", dest_dir=dest, quiet=True, force=True)
        self.assertEqual(forced.read_bytes(), self.payload)

    def test_resume_from_partial_file(self):
        dest = self.root / "dest"
        dest.mkdir()
        part = dest / "sample.bin.part"
        part.write_bytes(self.payload[:12345])
        result = download_resource(self.api, "sample-bin", dest_dir=dest, quiet=True)
        self.assertEqual(result.read_bytes(), self.payload)
        self.assertFalse(part.exists())

    def test_corrupted_partial_restarts_cleanly_or_fails_checksum(self):
        dest = self.root / "dest"
        dest.mkdir()
        part = dest / "sample.bin.part"
        corrupted = bytearray(self.payload[:4096])
        corrupted[0] ^= 0xFF
        part.write_bytes(bytes(corrupted))
        with self.assertRaises(LanMigrateError) as ctx:
            download_resource(self.api, "sample-bin", dest_dir=dest, quiet=True)
        self.assertIn("checksum mismatch", str(ctx.exception))
        self.assertFalse(part.exists())  # bad partial file was removed
        # A fresh attempt now succeeds.
        result = download_resource(self.api, "sample-bin", dest_dir=dest, quiet=True)
        self.assertEqual(result.read_bytes(), self.payload)

    def test_resume_ignores_stale_part_larger_than_file(self):
        dest = self.root / "dest"
        dest.mkdir()
        part = dest / "sample.bin.part"
        part.write_bytes(b"x" * (len(self.payload) + 10))
        result = download_resource(self.api, "sample-bin", dest_dir=dest, quiet=True)
        self.assertEqual(result.read_bytes(), self.payload)

    def test_zero_byte_resource(self):
        empty = self.root / "empty.txt"
        empty.write_bytes(b"")
        server_lib.add_resource(self.data, empty, resource_id="empty")
        result = download_resource(self.api, "empty", dest_dir=self.root / "dest", quiet=True)
        self.assertEqual(result.read_bytes(), b"")
        self.assertEqual(result.stat().st_size, 0)

    def test_output_path_override(self):
        target = self.root / "custom" / "renamed.dat"
        result = download_resource(self.api, "sample-bin", output=target, quiet=True)
        self.assertEqual(result, target)
        self.assertEqual(target.read_bytes(), self.payload)


class AwaitAndDiscoveryTests(LiveServerTestCase):
    def test_await_request_returns_when_answered(self):
        req = self.api.create_request("status?", sender="tester")

        def answer_later():
            time.sleep(0.2)
            self.api.reply_request(req["id"], "all good")

        worker = threading.Thread(target=answer_later, daemon=True)
        worker.start()
        answered = await_request(self.api, req["id"], timeout=5.0, interval=0.05)
        worker.join(timeout=2)
        self.assertEqual(answered["status"], "answered")
        self.assertEqual(answered["reply"], "all good")

    def test_await_request_times_out(self):
        req = self.api.create_request("no answer expected", sender="tester")
        started = time.monotonic()
        with self.assertRaises(AwaitTimeout):
            await_request(self.api, req["id"], timeout=0.3, interval=0.05)
        self.assertLess(time.monotonic() - started, 3.0)

    def test_udp_discovery_unicast(self):
        self.assertIsNotNone(self.httpd.discovery)
        results = discover_servers(timeout=0.6, port=self.httpd.discovery.port, target="127.0.0.1")
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["url"], self.url)
        self.assertEqual(results[0]["port"], self.port)
        self.assertEqual(results[0]["version"], VERSION)


class CliTests(LiveServerTestCase):
    def test_server_catalog_cli(self):
        extra = self.root / "notes.txt"
        extra.write_text("hello migration\n", encoding="utf-8")
        code, out, err = run_cli(
            "server", "add", str(extra), "--data", str(self.data), "--id", "notes",
            "--category", "document", "--description", "Read me first", "--json",
        )
        self.assertEqual(code, 0, err)
        entry = json.loads(out)
        self.assertEqual(entry["id"], "notes")
        self.assertEqual(entry["category"], "document")

        code, out, err = run_cli("server", "list", "--data", str(self.data), "--json")
        self.assertEqual(code, 0, err)
        ids = {res["id"] for res in json.loads(out)}
        self.assertEqual(ids, {"sample-bin", "notes"})

        code, out, err = run_cli("server", "remove", "notes", "--data", str(self.data))
        self.assertEqual(code, 0, err)
        self.assertIn("Removed resource notes", out)

        code, out, err = run_cli("server", "list", "--data", str(self.data), "--json")
        self.assertEqual([res["id"] for res in json.loads(out)], ["sample-bin"])

    def test_connection_code_cli_uses_configured_port(self):
        code, out, err = run_cli(
            "server", "connection", "--data", str(self.data), "--host", "192.168.50.10"
        )
        self.assertEqual(code, 0, err)
        connection = out.strip()
        url, token = parse_connection_code(connection)
        self.assertEqual(url, f"http://192.168.50.10:{DEFAULT_PORT}")
        self.assertEqual(token, self.token)
        self.assertIn("contains the access token", err)

    def test_client_cli_end_to_end(self):
        cfg = self.root / "client" / "client.json"
        code = make_connection_code(self.url, self.token)

        code_rc, out, err = run_cli("client", "configure", "--code", code, "--config", str(cfg))
        self.assertEqual(code_rc, 0, err)
        self.assertIn("Connection verified", out)
        self.assertTrue(cfg.is_file())
        self.assertNotIn(self.token, out)

        code_rc, out, err = run_cli("client", "ping", "--config", str(cfg), "--json")
        self.assertEqual(code_rc, 0, err)
        self.assertEqual(json.loads(out)["service"], SERVICE)

        code_rc, out, err = run_cli("client", "list", "--config", str(cfg), "--json")
        self.assertEqual(code_rc, 0, err)
        self.assertEqual([res["id"] for res in json.loads(out)], ["sample-bin"])

        dest = self.root / "downloads"
        code_rc, out, err = run_cli(
            "client", "get", "sample-bin", "--config", str(cfg), "--dest", str(dest), "--quiet"
        )
        self.assertEqual(code_rc, 0, err)
        self.assertEqual(Path(out.strip()), dest / "sample.bin")
        self.assertEqual((dest / "sample.bin").read_bytes(), self.payload)

        code_rc, out, err = run_cli(
            "client", "request", "Please confirm", "--from", "agent-dest",
            "--config", str(cfg), "--json",
        )
        self.assertEqual(code_rc, 0, err)
        req_id = json.loads(out)["id"]

        # Watch once: prints the pending request and remembers it as seen.
        code_rc, out, err = run_cli("client", "watch", "--config", str(cfg), "--once")
        self.assertEqual(code_rc, 0, err)
        self.assertIn(req_id, out)
        self.assertIn("Please confirm", out)
        # Second --once call does not repeat the same request.
        code_rc, out2, err2 = run_cli("client", "watch", "--config", str(cfg), "--once")
        self.assertEqual(code_rc, 0, err2)
        self.assertNotIn(req_id, out2)

        # Source-side CLI lists and answers it.
        code_rc, out, err = run_cli("server", "requests", "--data", str(self.data), "--status", "pending", "--json")
        self.assertEqual(code_rc, 0, err)
        self.assertEqual([r["id"] for r in json.loads(out)], [req_id])
        code_rc, out, err = run_cli("server", "reply", req_id, "Confirmed, go ahead.", "--data", str(self.data))
        self.assertEqual(code_rc, 0, err)
        self.assertIn("answered", out)

        code_rc, out, err = run_cli("client", "await", req_id, "--config", str(cfg), "--json", "--interval", "0.05")
        self.assertEqual(code_rc, 0, err)
        self.assertEqual(json.loads(out)["reply"], "Confirmed, go ahead.")

        # Discovery via CLI using the ephemeral test port.
        code_rc, out, err = run_cli(
            "client", "discover", "--target", "127.0.0.1", "--port", str(self.httpd.discovery.port),
            "--timeout", "0.6", "--json",
        )
        self.assertEqual(code_rc, 0, err)
        self.assertEqual(json.loads(out)[0]["url"], self.url)

    def test_configure_does_not_save_on_failed_ping(self):
        cfg = self.root / "client" / "bad.json"
        code = make_connection_code(self.url, "wrong-token")
        code_rc, out, err = run_cli("client", "configure", "--code", code, "--config", str(cfg))
        self.assertEqual(code_rc, 1)
        self.assertIn("authentication failed", err)
        self.assertFalse(cfg.exists())


if __name__ == "__main__":
    unittest.main()
