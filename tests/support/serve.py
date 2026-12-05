"""A publication served over HTTP or HTTPS on 127.0.0.1, as a static web server serves one, with
the faults a real one shows now and then: a missing file, a server error, a redirect to a login
page, an answer cut short, an answer that never comes."""

from __future__ import annotations

import http.server
import shutil
import socket
import ssl
import subprocess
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


def certificate(directory: Path) -> tuple[Path, Path] | None:
    """A self-signed certificate for ``127.0.0.1`` and its key, made in ``directory``; ``None`` if
    neither the ``cryptography`` package nor ``openssl`` is there to make one."""
    cert, key = directory / "cert.pem", directory / "key.pem"
    try:
        import datetime
        import ipaddress

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
    except ImportError:
        openssl = shutil.which("openssl")
        if openssl is None:
            return None
        arguments = ["req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256"]
        arguments += ["-nodes", "-days", "1", "-subj", "/CN=127.0.0.1"]
        arguments += ["-addext", "subjectAltName=IP:127.0.0.1"]
        made = subprocess.run(
            [openssl, *arguments, "-keyout", str(key), "-out", str(cert)],
            capture_output=True,
            check=False,
        )
        return (cert, key) if made.returncode == 0 else None
    private = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.datetime.now(datetime.UTC)
    signed = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(private.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .sign(private, hashes.SHA256())
    )
    cert.write_bytes(signed.public_bytes(serialization.Encoding.PEM))
    key.write_bytes(
        private.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert, key


@contextmanager
def served(root: Path, tls: tuple[Path, Path] | None = None) -> Iterator[Server]:
    """The publication in ``root`` served, over HTTPS with the certificate and key ``tls`` if
    given."""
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
    if tls is not None:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(*tls)
        httpd.socket = context.wrap_socket(httpd.socket, server_side=True)
    scheme = "http" if tls is None else "https"
    server = Server(f"{scheme}://127.0.0.1:{httpd.server_address[1]}")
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
    with trickling(b"HTTP/1.1 200 Connection established\r\nX-Padding: " + b"a" * 30) as url:
        yield f"http://{url}"


@contextmanager
def trickling_handshake() -> Iterator[str]:
    """The URL of an HTTPS server on 127.0.0.1 that answers each TLS handshake a byte every 0.1 s,
    each in time, the whole never: the first record of a handshake that is never made."""
    with trickling(b"\x16\x03\x03\x40\x00" + b"\x02" * 30) as url:
        yield f"https://{url}"


@contextmanager
def trickling(answer: bytes) -> Iterator[str]:
    """The ``host:port`` of a server on 127.0.0.1 that answers what each client first sends with
    ``answer``, a byte every 0.1 s, and then closes."""
    listener = socket.create_server(("127.0.0.1", 0))
    stop = threading.Event()

    def answering(client: socket.socket) -> None:
        with client:
            client.recv(65536)  # the request
            for byte in answer:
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
            threading.Thread(target=answering, args=(client,), daemon=True).start()

    threading.Thread(target=serve, daemon=True).start()
    try:
        yield f"127.0.0.1:{listener.getsockname()[1]}"
    finally:
        stop.set()
        listener.close()
