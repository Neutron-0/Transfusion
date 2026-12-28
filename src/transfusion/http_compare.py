"""Loopback HTTP differential comparator for side-effect-free GET/HEAD routes."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import itertools
import json
import re
import threading
import time

MAX_BYTES = 2 * 1024 * 1024
_PLAIN_PATH = re.compile(r"/[a-zA-Z0-9_/-]*")


@dataclass
class Reply:
    status: int
    content_type: str
    body: bytes
    length: str
    ms: float


def validate_path(path: str) -> str:
    if not _PLAIN_PATH.fullmatch(path) or "//" in path:
        raise ValueError(f"supply an exact plain path without queries or traversal: {path!r}")
    return path


def fetch(port: int, method: str, path: str, timeout: float = 3.0) -> Reply:
    if method not in ("GET", "HEAD"):
        raise ValueError(f"only GET and HEAD are supported, got {method!r}")
    validate_path(path)
    conn = HTTPConnection("127.0.0.1", port, timeout=timeout)
    start = time.monotonic()
    try:
        conn.request(method, path, headers={"Connection": "close", "Accept": "*/*"})
        resp = conn.getresponse()
        size = resp.getheader("Content-Length")
        if size is not None and (not size.isdecimal() or len(size) > 12):
            raise ValueError("invalid Content-Length")
        if resp.getheader("Content-Encoding", "identity") != "identity":
            raise ValueError("encoded responses are unsupported")
        content_type = resp.getheader("Content-Type", "")
        if not content_type.isprintable():
            raise ValueError("invalid Content-Type")
        body = resp.read(MAX_BYTES + 1)
        if len(body) > MAX_BYTES or (
            method == "GET" and size is not None and resp.status not in (204, 304) and len(body) != int(size)
        ):
            raise ValueError("oversize or incomplete response")
        return Reply(
            status=resp.status,
            content_type=content_type,
            body=body,
            length=size if method == "HEAD" and size is not None else str(len(body)),
            ms=round((time.monotonic() - start) * 1000, 3),
        )
    finally:
        conn.close()


def compare_once(original_port: int, candidate_port: int, method: str, path: str, timeout: float = 3.0) -> dict:
    left = fetch(original_port, method, path, timeout)
    right = fetch(candidate_port, method, path, timeout)
    diffs = []
    if left.status != right.status:
        diffs.append("status")
    if left.content_type != right.content_type:
        diffs.append("content_type")
    if left.length != right.length:
        diffs.append("length")
    if method == "GET" and left.body != right.body:
        diffs.append("body")
    return {
        "method": method,
        "path": path,
        "matched": not diffs,
        "differences": diffs,
        "original": {"status": left.status, "length": left.length, "ms": left.ms},
        "candidate": {"status": right.status, "length": right.length, "ms": right.ms},
    }


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self._serve("GET")

    def do_HEAD(self):
        self._serve("HEAD")

    def _serve(self, method: str):
        srv: HttpDiffServer = self.server  # type: ignore[assignment]
        if self.path not in srv.paths:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        reply = fetch(srv.original, method, self.path, srv.deadline)
        self.send_response(reply.status)
        if reply.content_type:
            self.send_header("Content-Type", reply.content_type)
        self.send_header("Content-Length", str(len(reply.body)))
        self.end_headers()
        if method == "GET":
            self.wfile.write(reply.body)
        seq = next(srv.sequence)
        if not srv.rolled_back.is_set() and seq % srv.every == 0:
            if srv.slots.acquire(blocking=False):
                srv.pool.submit(srv._shadow, seq, method, self.path, reply)

    def log_message(self, format, *args):
        return


class HttpDiffServer(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(
        self,
        listen: int,
        original: int,
        candidate: int,
        paths: list[str] | set[str],
        *,
        every: int = 1,
        timeout: float = 3.0,
        workers: int = 4,
        sink=None,
        canary_every: int = 0,
    ):
        if not (0 <= listen <= 65535 and 1 <= original <= 65535 and 1 <= candidate <= 65535):
            raise ValueError("ports must be in 0..65535")
        if len({listen, original, candidate}) != 3:
            raise ValueError("choose distinct loopback ports")
        if not paths:
            raise ValueError("supply at least one plain path")
        self.paths = {validate_path(p) for p in paths}
        if not (1 <= workers <= 32 and every >= 1 and 0.01 <= timeout <= 60):
            raise ValueError("invalid limits")
        if canary_every < 0 or (canary_every and every != 1):
            raise ValueError("canary requires every=1 and a positive interval")
        self.original = original
        self.candidate = candidate
        self.every = every
        self.deadline = timeout
        self.canary_every = canary_every
        self.rolled_back = threading.Event()
        self.sequence = itertools.count(1)
        self.slots = threading.BoundedSemaphore(workers)
        self.pool = ThreadPoolExecutor(max_workers=workers)
        self.sink = sink or (lambda event: print(json.dumps(event), flush=True))
        super().__init__(("127.0.0.1", listen), _Handler)
        if self.server_port in (original, candidate):
            self.server_close()
            raise ValueError("loopback port collision")

    def _shadow(self, seq: int, method: str, path: str, left: Reply):
        try:
            right = fetch(self.candidate, method, path, self.deadline)
            matched = (
                left.status == right.status
                and left.content_type == right.content_type
                and left.length == right.length
                and (method == "HEAD" or left.body == right.body)
            )
            if not matched and self.canary_every:
                self.rolled_back.set()
            self.sink({"seq": seq, "method": method, "path": path, "matched": matched})
        except Exception as exc:
            if self.canary_every:
                self.rolled_back.set()
            self.sink({"seq": seq, "method": method, "path": path, "matched": False, "error": str(exc)})
        finally:
            self.slots.release()

    def server_close(self):
        super().server_close()
        self.pool.shutdown(wait=False)
