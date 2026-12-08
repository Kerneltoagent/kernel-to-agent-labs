#!/usr/bin/env python3
"""Lab 2 sample app: a tiny HTTP service with a Redis visit counter.

Standard library only (no pip install needed).

  GET /healthz  -> 200 "ok"
  GET /         -> JSON: greeting, version, hostname, visits

Settings (environment variables):
  PORT        port to listen on (default 8080)
  GREETING    text to return (default "Hello")
  APP_VERSION version label, set at build time (default "dev")
  REDIS_HOST  Redis host for the visit counter (optional)
  REDIS_PORT  Redis port (default 6379)
"""
import json
import os
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def redis_incr(host, port, key="visits"):
    """Send INCR to Redis using the raw RESP protocol. Returns int or None."""
    cmd = f"*2\r\n$4\r\nINCR\r\n${len(key)}\r\n{key}\r\n".encode()
    try:
        with socket.create_connection((host, port), timeout=2) as s:
            s.sendall(cmd)
            reply = s.recv(64).decode()
        return int(reply[1:].strip()) if reply.startswith(":") else None
    except (OSError, ValueError):
        return None


def redis_port():
    """REDIS_PORT as an int. Kubernetes injects REDIS_PORT=tcp://<ip>:6379 into every pod in a
    namespace that has a Service called "redis" (service links), so accept that form too."""
    raw = os.environ.get("REDIS_PORT", "6379").strip()
    try:
        return int(raw.rsplit(":", 1)[-1]) if raw.startswith("tcp://") else int(raw)
    except ValueError:
        return 6379


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        data = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/healthz":
            self._send(200, "ok\n", "text/plain")
            return
        if self.path != "/":
            self._send(404, "not found\n", "text/plain")
            return
        host = os.environ.get("REDIS_HOST")
        visits = redis_incr(host, redis_port()) if host else None
        body = {
            "greeting": os.environ.get("GREETING", "Hello"),
            "version": os.environ.get("APP_VERSION", "dev"),
            "hostname": socket.gethostname(),
            "visits": visits,
        }
        if host and visits is None:
            body["redis"] = "unreachable"
        self._send(200, json.dumps(body) + "\n", "application/json")

    def log_message(self, fmt, *args):  # one line per request on stdout
        print(f"{self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"listening on 0.0.0.0:{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
