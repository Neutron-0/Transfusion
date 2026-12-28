"""Test loopback HTTP differential comparison."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
import sys
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from transfusion.http_compare import compare_once, validate_path


def _serve(body_map):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            status, body = body_map.get(self.path, (404, b"missing"))
            self.send_response(status)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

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

    def test_compare_once_detects_match_and_body_diff(self):
        left = _serve({"/ok": (200, b"same"), "/diff": (200, b"left")})
        right = _serve({"/ok": (200, b"same"), "/diff": (200, b"rite")})
        self.addCleanup(left.server_close)
        self.addCleanup(left.shutdown)
        self.addCleanup(right.server_close)
        self.addCleanup(right.shutdown)

        ok = compare_once(left.server_port, right.server_port, "GET", "/ok")
        self.assertTrue(ok["matched"])
        self.assertEqual(ok["differences"], [])

        diff = compare_once(left.server_port, right.server_port, "GET", "/diff")
        self.assertFalse(diff["matched"])
        self.assertEqual(diff["differences"], ["body"])


if __name__ == "__main__":
    unittest.main()
