"""A publication served over HTTP on 127.0.0.1, as a static web server serves one, with the faults
a real one shows now and then: a missing file, a server error, a redirect to a login page, an
answer cut short, an answer that never comes."""

from __future__ import annotations

import http.server
import socket
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Server:
    """Where the publication is served, and the fault to answer each path with, by path relative
    to it: ``missing``, ``error``, ``redirect``, ``cut`` (a ``Content-Length`` the body does not
    reach), ``short`` (fewer bytes, no ``Content-Length``), ``stall`` (no answer for 2 s),
    ``trickle`` (a byte of the body every 0.1 s, each in time, the whole never) or ``headers``
    (likewise a byte of the headers every 0.1 s)."""

    url: str
    faults: dict[str, str] = field(default_factory=dict)
    requests: list[str] = field(default_factory=list)


@contextmanager
def served(root: Path) -> Iterator[Server]:
    server: Server

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            relative = self.path.lstrip("/")
            server.requests.append(relative)
            fault = server.faults.get(relative)
            if fault == "stall":
                time.sleep(2)
            if fault == "headers":
                for byte in b"HTTP/1.0 200 OK\r\nX-Padding: " + b"a" * 30:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    time.sleep(0.1)
                return
            if fault == "error":
                self.send_error(503)
                return
            if fault == "redirect":
                self.send_response(302)
                self.send_header("Location", "https://auth.example.org/login")
                self.end_headers()
                return
            path = root / relative
            if fault == "missing" or not path.is_file():
                self.send_error(404)
                return
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            if fault != "short":
                self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if fault == "trickle":
                for byte in data[:30]:
                    self.wfile.write(bytes([byte]))
                    self.wfile.flush()
                    time.sleep(0.1)
                return
            self.wfile.write(data[: len(data) // 2] if fault in ("cut", "short") else data)

        def log_message(self, *args: object) -> None:
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.daemon_threads = True
    server = Server(f"http://127.0.0.1:{httpd.server_address[1]}")
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        httpd.shutdown()
        httpd.server_close()


@contextmanager
def trickling_proxy() -> Iterator[str]:
    """The URL of an HTTP proxy on 127.0.0.1 that answers each ``CONNECT`` a byte every 0.1 s, each
    in time, the whole never: a tunnel that is never made."""
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()

    def answer(client: socket.socket) -> None:
        with client:
            client.recv(65536)  # the CONNECT request
            for byte in b"HTTP/1.1 200 Connection established\r\nX-Padding: " + b"a" * 30:
                if stop.is_set():
                    return
                try:
                    client.sendall(bytes([byte]))
                except OSError:
                    return
                time.sleep(0.1)

    def serve() -> None:
        while not stop.is_set():
            try:
                client, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=answer, args=(client,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{listener.getsockname()[1]}"
    finally:
        stop.set()
        listener.close()
