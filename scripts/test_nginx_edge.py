#!/usr/bin/env python3
"""Isolated Docker verification suite for the Nginx edge reverse-proxy and media layer.

Runs against disposable mock HTTP/WebSocket containers on a temporary Docker network;
never touches application databases, Neon, or running local services.
"""

from __future__ import annotations

import base64
import http.client
import json
import os
import secrets
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NGINX_IMAGE = "nginx:1.27-alpine"
PYTHON_IMAGE = "python:3.12-slim"

MOCK_GATEWAY_SCRIPT = r"""
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

STATE = {
    "mutate_calls": 0,
    "avatar_calls": 0,
    "gif_get_calls": 0,
    "gif_post_calls": 0,
    "missing_avatar_ready": False,
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def _send(self, status, body, content_type="application/json", extra_headers=None):
        if isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _read_body(self):
        length = int(self.headers.get("Content-Length") or "0")
        return self.rfile.read(length) if length > 0 else b""

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "*")
        self._send(
            204,
            b"",
            content_type="text/plain",
            extra_headers={
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
                "Access-Control-Allow-Headers": "Authorization, Content-Type, X-User-Id",
            },
        )

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path_only = self.path.split("?", 1)[0]
        if path_only == "/api/v1/health":
            return self._send(200, json.dumps({"status": "ok"}))
        if path_only == "/metrics":
            return self._send(200, "# HELP test_metric 1\ntest_metric 1\n", content_type="text/plain")
        if path_only == "/api/v1/echo":
            headers = {k.lower(): v for k, v in self.headers.items()}
            return self._send(200, json.dumps({"path": self.path, "headers": headers}))
        if path_only == "/api/v1/cors-test":
            origin = self.headers.get("Origin", "*")
            return self._send(
                200,
                json.dumps({"cors": "ok"}),
                extra_headers={"Access-Control-Allow-Origin": origin},
            )
        if path_only == "/api/v1/protected":
            if self.headers.get("X-Internal-Secret") == "test-secret":
                return self._send(200, json.dumps({"bypassed": True}))
            return self._send(401, json.dumps({"detail": "Not authenticated"}))
        if path_only == "/api/v1/avatars/u1.png":
            STATE["avatar_calls"] += 1
            payload = f"PNG:{self.path}:call={STATE['avatar_calls']}".encode("utf-8")
            return self._send(200, payload, content_type="image/png")
        if path_only == "/api/v1/avatars/missing.png":
            if not STATE["missing_avatar_ready"]:
                STATE["missing_avatar_ready"] = True
                return self._send(404, json.dumps({"detail": "Avatar not found"}))
            return self._send(200, b"PNG:NOW_EXISTS", content_type="image/png")
        if path_only == "/api/v1/exercises/definitions/7/media/gif":
            STATE["gif_get_calls"] += 1
            payload = f"GIF89a:call={STATE['gif_get_calls']}".encode("utf-8")
            return self._send(200, payload, content_type="image/gif")
        if path_only in {"/payment/success", "/stripe/connect/return"}:
            return self._send(200, "<html><body>ok</body></html>", content_type="text/html")
        if path_only == "/openapi.json":
            return self._send(200, json.dumps({"openapi": "3.0.3"}))
        if path_only == "/__stats":
            return self._send(200, json.dumps(STATE))
        return self._send(404, json.dumps({"detail": "Not found"}))

    def do_POST(self):
        path_only = self.path.split("?", 1)[0]
        body = self._read_body()
        if path_only == "/api/v1/mutate-fail":
            STATE["mutate_calls"] += 1
            # Drop the connection abruptly to ensure Nginx does not retry POST.
            self.close_connection = True
            return
        if path_only == "/api/v1/exercises/definitions/7/media/gif":
            STATE["gif_post_calls"] += 1
            return self._send(200, json.dumps({"uploaded_bytes": len(body), "calls": STATE["gif_post_calls"]}))
        if path_only.startswith("/api/v1/plans/applied-plans/apply/"):
            time.sleep(1.2)
            return self._send(200, json.dumps({"applied": True, "path": path_only}))
        return self._send(404, json.dumps({"detail": "Not found"}))


ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
"""

MOCK_OPTIONAL_SCRIPT = r"""
import base64
import hashlib
import json
import socket
import struct
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RUSTFS_LOG = []
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


def handle_ws_client(conn, service_name):
    try:
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = conn.recv(4096)
            if not chunk:
                return
            raw += chunk
        header_text = raw.split(b"\r\n\r\n", 1)[0].decode("latin1")
        lines = header_text.split("\r\n")
        req_path = lines[0].split(" ")[1]
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        ws_key = headers.get("sec-websocket-key", "")
        accept = base64.b64encode(hashlib.sha1((ws_key + GUID).encode("ascii")).digest()).decode("ascii")
        resp = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        )
        conn.sendall(resp.encode("ascii"))

        # Read one masked client text frame and echo back service + path + payload.
        first2 = conn.recv(2)
        if len(first2) < 2:
            return
        length = first2[1] & 0x7F
        if length == 126:
            length = struct.unpack("!H", conn.recv(2))[0]
        mask = conn.recv(4)
        payload = bytearray()
        while len(payload) < length:
            payload.extend(conn.recv(length - len(payload)))
        decoded = bytes(payload[i] ^ mask[i % 4] for i in range(length)).decode("utf-8")
        reply = json.dumps({"service": service_name, "path": req_path, "echo": decoded}).encode("utf-8")
        if len(reply) < 126:
            frame = bytes([0x81, len(reply)]) + reply
        else:
            frame = bytes([0x81, 126]) + struct.pack("!H", len(reply)) + reply
        conn.sendall(frame)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def run_ws_server(port, service_name):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(16)
    while True:
        conn, _ = srv.accept()
        threading.Thread(target=handle_ws_client, args=(conn, service_name), daemon=True).start()


class RustFSHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        return

    def _send(self, status, body, content_type="application/octet-stream"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if self.path == "/__rustfs_log":
            return self._send(200, json.dumps(RUSTFS_LOG), content_type="application/json")
        RUSTFS_LOG.append({"method": self.command, "path": self.path, "host": self.headers.get("Host")})
        if self.path == "/workout-media/exercises/demo.gif":
            return self._send(200, b"GIF89a:RUSTFS_OBJECT", content_type="image/gif")
        return self._send(404, b"NoSuchKey", content_type="text/plain")


threading.Thread(target=run_ws_server, args=(8006, "agent-service"), daemon=True).start()
threading.Thread(target=run_ws_server, args=(8002, "messaging-service"), daemon=True).start()
ThreadingHTTPServer(("0.0.0.0", 9000), RustFSHandler).serve_forever()
"""


def run(cmd: list[str], *, check: bool = True, capture: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=ROOT,
        check=check,
        text=True,
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
    )


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def http_req(
    port: int,
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 10.0,
) -> tuple[int, list[tuple[str, str]], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        resp = conn.getresponse()
        data = resp.read()
        return resp.status, resp.getheaders(), data
    finally:
        conn.close()


def ws_roundtrip(port: int, path: str, message: str) -> dict:
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    with socket.create_connection(("127.0.0.1", port), timeout=10.0) as sock:
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: localhost:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = sock.recv(4096)
            if not chunk:
                raise AssertionError(f"WS handshake closed unexpectedly for {path}: {raw!r}")
            raw += chunk
        status_line = raw.split(b"\r\n", 1)[0].decode("latin1")
        assert " 101 " in status_line, f"Expected 101 Switching Protocols for {path}, got: {status_line}"
        rest = raw.split(b"\r\n\r\n", 1)[1]

        payload = message.encode("utf-8")
        mask = os.urandom(4)
        masked = bytes(payload[i] ^ mask[i % 4] for i in range(len(payload)))
        assert len(payload) < 126
        frame = bytes([0x81, 0x80 | len(payload)]) + mask + masked
        sock.sendall(frame)

        buf = rest
        while len(buf) < 2:
            buf += sock.recv(4096)
        length = buf[1] & 0x7F
        offset = 2
        if length == 126:
            while len(buf) < 4:
                buf += sock.recv(4096)
            length = struct.unpack("!H", buf[2:4])[0]
            offset = 4
        while len(buf) < offset + length:
            buf += sock.recv(4096)
        return json.loads(buf[offset : offset + length].decode("utf-8"))


def raw_http_status(port: int, raw_path: str) -> int:
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as sock:
        req = f"GET {raw_path} HTTP/1.1\r\nHost: localhost:{port}\r\nConnection: close\r\n\r\n"
        sock.sendall(req.encode("ascii"))
        data = b""
        while b"\r\n" not in data:
            chunk = sock.recv(1024)
            if not chunk:
                break
            data += chunk
        status_line = data.split(b"\r\n", 1)[0].decode("latin1")
        return int(status_line.split(" ")[1])


def wait_until(predicate, timeout: float = 15.0, desc: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    last_exc: Exception | None = None
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except Exception as exc:
            last_exc = exc
        time.sleep(0.2)
    raise AssertionError(f"Timed out waiting for {desc}; last error: {last_exc}")


def verify_compose_config() -> None:
    res = run(["docker", "compose", "config", "--format", "json"], capture=True)
    cfg = json.loads(res.stdout)
    services = cfg["services"]
    assert "nginx" in services, "nginx service missing from docker-compose.yml"
    assert "gateway" in services, "gateway service missing from docker-compose.yml"
    gateway_ports = {str(p.get("published")) for p in services["gateway"].get("ports", [])}
    assert "8000" in gateway_ports, f"gateway port 8000 must stay intact, got {gateway_ports}"
    nginx_env = services["nginx"].get("environment", {})
    assert nginx_env.get("NGINX_CLIENT_MAX_BODY_SIZE") == "30m"
    assert nginx_env.get("NGINX_PLANS_APPLY_READ_TIMEOUT") == "190s"
    assert nginx_env.get("MEDIA_S3_BUCKET") == "workout-media"


def main() -> int:
    verify_compose_config()

    suffix = secrets.token_hex(4)
    net_name = f"nginx-edge-test-{suffix}"
    gw_name = f"nginx-edge-gw-{suffix}"
    opt_name = f"nginx-edge-opt-{suffix}"
    nginx_name = f"nginx-edge-proxy-{suffix}"

    gw_port = free_port()
    opt_rustfs_port = free_port()
    nginx_port = free_port()

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        gw_script = tmp / "mock_gateway.py"
        opt_script = tmp / "mock_optional.py"
        gw_script.write_text(MOCK_GATEWAY_SCRIPT, encoding="utf-8")
        opt_script.write_text(MOCK_OPTIONAL_SCRIPT, encoding="utf-8")

        try:
            run(["docker", "network", "create", net_name], capture=True)

            # 1. Start mock gateway ONLY (optional upstreams intentionally absent).
            run(
                [
                    "docker",
                    "run",
                    "-d",
                    "--rm",
                    "--name",
                    gw_name,
                    "--network",
                    net_name,
                    "--network-alias",
                    "gateway",
                    "-p",
                    f"127.0.0.1:{gw_port}:8000",
                    "-v",
                    f"{gw_script}:/mock_gateway.py:ro",
                    PYTHON_IMAGE,
                    "python",
                    "/mock_gateway.py",
                ],
                capture=True,
            )
            wait_until(lambda: http_req(gw_port, "GET", "/api/v1/health")[0] == 200, desc="mock gateway")

            # 2. Start nginx with real repository configs and short DNS TTL / test limits.
            run(
                [
                    "docker",
                    "run",
                    "-d",
                    "--rm",
                    "--name",
                    nginx_name,
                    "--network",
                    net_name,
                    "-p",
                    f"127.0.0.1:{nginx_port}:80",
                    "-e",
                    "NGINX_DNS_RESOLVER=127.0.0.11",
                    "-e",
                    "NGINX_DNS_VALID=1s",
                    "-e",
                    "NGINX_CLIENT_MAX_BODY_SIZE=3m",
                    "-e",
                    "NGINX_PLANS_APPLY_READ_TIMEOUT=190s",
                    "-e",
                    "NGINX_EXERCISE_MEDIA_CACHE_TTL=10m",
                    "-e",
                    "NGINX_API_RATE_LIMIT=10r/s",
                    "-e",
                    "NGINX_API_RATE_BURST=10",
                    "-e",
                    "NGINX_GATEWAY_UPSTREAM=http://gateway:8000",
                    "-e",
                    "NGINX_AGENT_UPSTREAM=http://agent-service:8006",
                    "-e",
                    "NGINX_MESSAGING_UPSTREAM=http://messaging-service:8002",
                    "-e",
                    "NGINX_RUSTFS_UPSTREAM=http://rustfs:9000",
                    "-e",
                    "MEDIA_S3_BUCKET=workout-media",
                    "-v",
                    f"{ROOT / 'nginx' / 'nginx.conf'}:/etc/nginx/nginx.conf:ro",
                    "-v",
                    f"{ROOT / 'nginx' / 'includes'}:/etc/nginx/includes:ro",
                    "-v",
                    f"{ROOT / 'nginx' / 'templates'}:/etc/nginx/templates:ro",
                    NGINX_IMAGE,
                ],
                capture=True,
            )
            wait_until(lambda: http_req(nginx_port, "GET", "/nginx-health")[0] == 200, desc="nginx health")

            # 3. Validate nginx -t and rendered plan apply timeout inside container.
            run(["docker", "exec", nginx_name, "nginx", "-t"], capture=True)
            rendered = run(["docker", "exec", nginx_name, "cat", "/etc/nginx/conf.d/default.conf"], capture=True).stdout
            assert "proxy_read_timeout 190s;" in rendered, "Expected 190s timeout in rendered default.conf"

            # 4. Minimal startup & health checks (direct gateway:8000 parity + optional absent).
            status_nh, hdrs_nh, body_nh = http_req(nginx_port, "GET", "/nginx-health")
            assert status_nh == 200 and body_nh.strip() == b"ok"
            hdrs_nh_map = {k.lower(): v for k, v in hdrs_nh}
            assert hdrs_nh_map.get("x-content-type-options") == "nosniff"
            assert hdrs_nh_map.get("x-frame-options") == "SAMEORIGIN"

            s_gw, _, b_gw = http_req(gw_port, "GET", "/api/v1/health")
            s_nx, _, b_nx = http_req(nginx_port, "GET", "/api/v1/health")
            assert s_gw == 200 and s_nx == 200 and b_gw == b_nx

            for absent_path in ("/chat/ws", "/messaging/ws", "/media/exercises/demo.gif"):
                st, _, _ = http_req(nginx_port, "GET", absent_path)
                assert st in (502, 503), f"Expected 502/503 for absent upstream {absent_path}, got {st}"
            assert http_req(nginx_port, "GET", "/api/v1/health")[0] == 200

            # 5. Proxy headers, X-Forwarded-* preservation, X-Internal-Secret strip, X-User-Id kept.
            st, _, body = http_req(
                nginx_port,
                "GET",
                "/api/v1/echo?a=1",
                headers={
                    "X-Request-ID": "req-edge-123",
                    "traceparent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01",
                    "X-User-Id": "user-grpc-42",
                    "X-Internal-Secret": "test-secret",
                },
            )
            assert st == 200
            echo = json.loads(body)
            eh = echo["headers"]
            assert echo["path"] == "/api/v1/echo?a=1"
            assert eh["x-request-id"] == "req-edge-123"
            assert eh["traceparent"].startswith("00-4bf92f3577b34da6a3ce929d0e0e4736")
            assert eh["x-forwarded-proto"] == "http"
            assert f":{nginx_port}" in eh["x-forwarded-host"]
            assert eh["x-real-ip"]
            assert eh["x-forwarded-for"]
            assert eh.get("x-user-id") == "user-grpc-42"
            assert not eh.get(
                "x-internal-secret"
            ), f"X-Internal-Secret must be stripped, got {eh.get('x-internal-secret')!r}"

            # External proxy header preservation (Coolify/Traefik compatibility).
            st, _, body = http_req(
                nginx_port,
                "GET",
                "/api/v1/echo",
                headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "api.workoutapp.example"},
            )
            assert st == 200
            eh2 = json.loads(body)["headers"]
            assert eh2["x-forwarded-proto"] == "https"
            assert eh2["x-forwarded-host"] == "api.workoutapp.example"

            # 6. No CORS duplication.
            for method, path in (("OPTIONS", "/api/v1/cors-test"), ("GET", "/api/v1/cors-test")):
                st, hdrs, _ = http_req(nginx_port, method, path, headers={"Origin": "http://localhost:3000"})
                assert st in (200, 204)
                acao = [v for k, v in hdrs if k.lower() == "access-control-allow-origin"]
                assert acao == ["http://localhost:3000"], f"Expected single ACAO header, got {acao}"

            # 7. No automatic retry of mutations on upstream failure.
            st, _, _ = http_req(nginx_port, "POST", "/api/v1/mutate-fail", body=b"{}")
            assert st in (502, 503, 504), f"Expected 502/503/504 on dropped POST, got {st}"
            stats = json.loads(http_req(gw_port, "GET", "/__stats")[2])
            assert stats["mutate_calls"] == 1, f"POST must not be retried, got {stats['mutate_calls']} calls"

            # 8. Perimeter blocks (/metrics, /internal/*) + stripped X-Internal-Secret -> 401.
            for blocked in ("/metrics", "/metrics/", "/internal", "/internal/users/test/purge-all"):
                st, _, _ = http_req(nginx_port, "POST" if "purge" in blocked else "GET", blocked)
                assert st == 403, f"Expected 403 for {blocked}, got {st}"
            assert http_req(gw_port, "GET", "/metrics")[0] == 200

            st, _, _ = http_req(nginx_port, "GET", "/api/v1/protected", headers={"X-Internal-Secret": "test-secret"})
            assert st == 401, f"Expected 401 when X-Internal-Secret stripped at edge, got {st}"

            # 9. Stripe HTML & OpenAPI routes.
            for p in ("/payment/success", "/stripe/connect/return", "/openapi.json"):
                assert http_req(nginx_port, "GET", p)[0] == 200, f"Expected 200 for {p}"

            # 10. Large upload > 1MB allowed; > 3MB rejected with 413; slow plan apply passes.
            st, _, body = http_req(
                nginx_port,
                "POST",
                "/api/v1/exercises/definitions/7/media/gif",
                body=b"A" * (2 * 1024 * 1024),
                headers={"Content-Type": "application/octet-stream"},
            )
            assert st == 200 and json.loads(body)["uploaded_bytes"] == 2 * 1024 * 1024

            st, _, _ = http_req(
                nginx_port,
                "POST",
                "/api/v1/exercises/definitions/7/media/gif",
                body=b"B" * (3500 * 1024),
                headers={"Content-Type": "application/octet-stream"},
            )
            assert st == 413, f"Expected 413 for oversized payload, got {st}"

            st, _, body = http_req(nginx_port, "POST", "/api/v1/plans/applied-plans/apply/42", body=b"{}")
            assert st == 200 and json.loads(body)["applied"] is True

            # 11. Media caching: avatars (?v= invalidation), exercise GIF GET vs POST, 404 not cached.
            st1, h1, b1 = http_req(nginx_port, "GET", "/api/v1/avatars/u1.png?v=100")
            h1m = {k.lower(): v for k, v in h1}
            assert st1 == 200 and h1m.get("x-cache-status") == "MISS"
            assert h1m.get("x-content-type-options") == "nosniff"

            st2, h2, b2 = http_req(nginx_port, "GET", "/api/v1/avatars/u1.png?v=100")
            h2m = {k.lower(): v for k, v in h2}
            assert st2 == 200 and h2m.get("x-cache-status") == "HIT" and b2 == b1

            st3, h3, b3 = http_req(nginx_port, "GET", "/api/v1/avatars/u1.png?v=200")
            h3m = {k.lower(): v for k, v in h3}
            assert st3 == 200 and h3m.get("x-cache-status") == "MISS" and b3 != b1

            st_g1, hg1, bg1 = http_req(nginx_port, "GET", "/api/v1/exercises/definitions/7/media/gif")
            st_g2, hg2, bg2 = http_req(nginx_port, "GET", "/api/v1/exercises/definitions/7/media/gif")
            assert st_g1 == 200 and dict((k.lower(), v) for k, v in hg1).get("x-cache-status") == "MISS"
            assert st_g2 == 200 and dict((k.lower(), v) for k, v in hg2).get("x-cache-status") == "HIT" and bg2 == bg1

            st_m1, _, _ = http_req(nginx_port, "GET", "/api/v1/avatars/missing.png?v=1")
            st_m2, _, bm2 = http_req(nginx_port, "GET", "/api/v1/avatars/missing.png?v=1")
            assert st_m1 == 404 and st_m2 == 200 and bm2 == b"PNG:NOW_EXISTS"

            # 12. Start optional upstreams AFTER nginx startup -> verify dynamic DNS recovery!
            run(
                [
                    "docker",
                    "run",
                    "-d",
                    "--rm",
                    "--name",
                    opt_name,
                    "--network",
                    net_name,
                    "--network-alias",
                    "agent-service",
                    "--network-alias",
                    "messaging-service",
                    "--network-alias",
                    "rustfs",
                    "-p",
                    f"127.0.0.1:{opt_rustfs_port}:9000",
                    "-v",
                    f"{opt_script}:/mock_optional.py:ro",
                    PYTHON_IMAGE,
                    "python",
                    "/mock_optional.py",
                ],
                capture=True,
            )
            wait_until(
                lambda: http_req(opt_rustfs_port, "GET", "/__rustfs_log")[0] == 200, desc="mock optional upstreams"
            )
            # Wait past NGINX_DNS_VALID=1s so negative DNS cache expires without restarting nginx.
            time.sleep(1.5)

            # 13. WebSocket upgrade + bidirectional frame roundtrip.
            ws_chat = ws_roundtrip(nginx_port, "/chat/ws?token=jwt-demo", "hello-agent")
            assert ws_chat == {"service": "agent-service", "path": "/chat/ws?token=jwt-demo", "echo": "hello-agent"}

            ws_simple = ws_roundtrip(nginx_port, "/chat/simple?token=jwt-demo", "hello-simple")
            assert ws_simple == {
                "service": "agent-service",
                "path": "/chat/simple?token=jwt-demo",
                "echo": "hello-simple",
            }

            ws_msg = ws_roundtrip(nginx_port, "/messaging/ws?user_id=00000000-0000-0000-0000-000000000001", "hello-msg")
            assert ws_msg["service"] == "messaging-service" and ws_msg["echo"] == "hello-msg"

            # 14. Read-only /media/ -> rustfs/workout-media + method & bucket isolation.
            st_r1, hr1, br1 = http_req(nginx_port, "GET", "/media/exercises/demo.gif")
            st_r2, hr2, br2 = http_req(nginx_port, "GET", "/media/exercises/demo.gif")
            assert st_r1 == 200 and br1 == b"GIF89a:RUSTFS_OBJECT"
            assert dict((k.lower(), v) for k, v in hr1).get("x-cache-status") == "MISS"
            assert st_r2 == 200 and br2 == br1 and dict((k.lower(), v) for k, v in hr2).get("x-cache-status") == "HIT"

            for bad_method in ("PUT", "POST", "DELETE"):
                st_m, _, _ = http_req(nginx_port, bad_method, "/media/exercises/demo.gif", body=b"x")
                assert st_m in (403, 405), f"Expected 403/405 for {bad_method} /media/, got {st_m}"

            trav_status = raw_http_status(nginx_port, "/media/../langfuse/events/secret.json")
            assert trav_status == 404, f"Expected 404 for path traversal, got {trav_status}"
            rustfs_log = json.loads(http_req(opt_rustfs_port, "GET", "/__rustfs_log")[2])
            assert all(
                entry["path"].startswith("/workout-media/") for entry in rustfs_log
            ), f"Bucket leak: {rustfs_log}"

            # 15. Edge rate-limiting returns 429 when rate+burst exceeded.
            statuses = [http_req(nginx_port, "GET", "/api/v1/health")[0] for _ in range(25)]
            assert 429 in statuses, f"Expected at least one 429 from edge rate-limiter, got {statuses}"

            print("OK: all Nginx edge proxy, WebSocket, security, readiness, and media checks passed.")
            return 0
        finally:
            for name in (nginx_name, opt_name, gw_name):
                run(["docker", "rm", "-f", name], check=False, capture=True)
            run(["docker", "network", "rm", net_name], check=False, capture=True)


if __name__ == "__main__":
    sys.exit(main())
