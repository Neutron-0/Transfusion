"""Test loopback HTTP differential comparison."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import subprocess
import sys
import threading
import unittest
import json

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from transfusion.http_compare import HttpDiffServer, compare_once, fetch, validate_path


def _serve(body_map, *, headers=None):
    extra_headers = headers or {}

    class Handler(BaseHTTPRequestHandler):
        def _write(self, send_body: bool):
            status, body = body_map.get(self.path, (404, b"missing"))
            self.send_response(status)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            for k, v in extra_headers.items():
                self.send_header(k, v)
            self.end_headers()
            if send_body:
                self.wfile.write(body)

        def do_GET(self):
            self._write(True)

        def do_HEAD(self):
            self._write(False)

        def log_message(self, format, *args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


class HttpCompare(unittest.TestCase):
    def test_validate_path_rejects_queries_and_traversal(self):
        self.assertEqual(validate_path("/health"), "/health")
        for bad in ("health", "/a?b=1", "/a//b", "/a/../b"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate_path(bad)

    def test_compare_once_detects_match_head_status_and_body_diff(self):
        left = _serve({"/ok": (200, b"same"), "/diff": (200, b"left"), "/err": (200, b"ok")})
        right = _serve({"/ok": (200, b"same"), "/diff": (200, b"rite"), "/err": (500, b"ok")})
        for s in (left, right):
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)

        ok = compare_once(left.server_port, right.server_port, "GET", "/ok")
        self.assertTrue(ok["matched"])
        self.assertEqual(ok["differences"], [])

        head = compare_once(left.server_port, right.server_port, "HEAD", "/ok")
        self.assertTrue(head["matched"])

        diff = compare_once(left.server_port, right.server_port, "GET", "/diff")
        self.assertFalse(diff["matched"])
        self.assertEqual(diff["differences"], ["body"])

        status_diff = compare_once(left.server_port, right.server_port, "GET", "/err")
        self.assertFalse(status_diff["matched"])
        self.assertEqual(status_diff["differences"], ["status"])

    def test_rejects_encoded_responses_and_cli_integration(self):
        left = _serve({"/ok": (200, b"same")})
        right = _serve({"/ok": (200, b"same")}, headers={"Content-Encoding": "gzip"})
        for s in (left, right):
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)

        with self.assertRaisesRegex(ValueError, "encoded"):
            fetch(right.server_port, "GET", "/ok")

        proc = subprocess.run(
            [sys.executable, str(ROOT / "bin/transfusion"), "http-compare", "--json",
             "--original", str(left.server_port), "--candidate", str(left.server_port),
             "--path", "/ok"],
            capture_output=True, text=True, timeout=30, check=True,
        )
        doc = json.loads(proc.stdout)
        self.assertEqual(doc["status"], "matched")

    def test_canary_server_rolls_back_on_mismatch(self):
        left = _serve({"/v1": (200, b"orig")})
        right = _serve({"/v1": (200, b"diff")})
        events = []
        proxy = HttpDiffServer(0, left.server_port, right.server_port, ["/v1"],
                               every=1, canary_every=1, sink=events.append)
        t = threading.Thread(target=proxy.serve_forever, daemon=True)
        t.start()
        for s in (proxy, left, right):
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)

        reply = fetch(proxy.server_port, "GET", "/v1")
        self.assertEqual(reply.body, b"orig")
        self.assertTrue(proxy.rolled_back.wait(timeout=5))
        proxy.pool.shutdown(wait=True)
        self.assertEqual(len(events), 1)
        self.assertFalse(events[0]["matched"])


if __name__ == "__main__":
    unittest.main()
