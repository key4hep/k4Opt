"""k4Opt Studio's container, started as OpenShift starts it beside a small publication: what it
serves and passes on, and what it does not. Only where ``K4OPT_STUDIO_IMAGE`` names its image:

    docker build -t k4opt-studio studio
    K4OPT_STUDIO_IMAGE=k4opt-studio python -m pytest tests/unit/test_studio_container.py
"""

from __future__ import annotations

import functools
import http.client
import http.server
import os
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

IMAGE = os.environ.get("K4OPT_STUDIO_IMAGE")
PORT = 8080

pytestmark = pytest.mark.skipif(not IMAGE, reason="K4OPT_STUDIO_IMAGE names no image to start")


class Publication(http.server.ThreadingHTTPServer):
    """The files of a directory, each answer with a cookie, and what was asked for: the path and
    the names of the headers of every request. While ``down``, it answers every request with a
    page that says so (status 200), or with a redirect to one (302)."""

    def __init__(self, directory: Path) -> None:
        asked: list[tuple[str, set[str]]] = []
        self.down: int | None = None
        self.down_type = "text/html"
        publication = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            def do_GET(self) -> None:
                asked.append((self.path, {name.lower() for name in self.headers}))
                if publication.down is None:
                    super().do_GET()
                    return
                self.send_response(publication.down)
                self.send_header("Content-Type", publication.down_type)
                self.send_header("Content-Length", "4")
                if publication.down == 302:
                    self.send_header("Location", "/maintenance")
                self.end_headers()
                self.wfile.write(b"down")

            def end_headers(self) -> None:
                self.send_header("Set-Cookie", "session=1")
                self.send_header("Strict-Transport-Security", "max-age=1")
                super().end_headers()

        super().__init__(("127.0.0.1", 0), functools.partial(Handler, directory=str(directory)))
        self.asked = asked
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def stop(self) -> None:
        self.shutdown()
        self.server_close()


@contextmanager
def container(publication: str, hub: str) -> Iterator[None]:
    """The image run by an arbitrary user with nothing writable but ``/tmp``, once it answers."""
    name = f"k4opt-studio-{uuid.uuid4()}"
    options = ["--network", "host", "--user", "54321:0", "--read-only", "--tmpfs", "/tmp"]
    options += ["--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    options += ["-e", f"STUDIO_PUBLICATION={publication}", "-e", f"STUDIO_HUB={hub}"]
    try:
        subprocess.run(["docker", "run", "-d", "--name", name, *options, str(IMAGE)], check=True)
        for _ in range(60):
            try:
                if ask("/healthz")[:2] == (200, "ok\n"):
                    break
            except OSError:
                pass
            time.sleep(0.5)
        else:
            subprocess.run(["docker", "logs", name])
            raise AssertionError("the container does not answer its health probe")
        yield
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def ask(path: str, method: str = "GET", **headers: str) -> tuple[int, str, http.client.HTTPMessage]:
    """The container's answer to ``path``, which is sent as it is written."""
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    try:
        connection.request(method, path, headers=headers)
        answer = connection.getresponse()
        return answer.status, answer.read().decode(), answer.headers
    finally:
        connection.close()


def test_the_container_serves_studio_and_passes_on_the_publication_alone(tmp_path: Path) -> None:
    study = f"studies/{uuid.uuid4()}"
    snapshot = f"{study}/snapshots/0123456789abcdef.json"
    # each kind of file k4opt publishes that Studio asks for: one not passed on is a 404 there alone
    beside = [f"{study}/commands/fedcba9876543210.json", f"{study}/software/0123456789abcdef.json"]
    files = {"catalog.json": "{}", snapshot: '{"a": "study"}'}
    files |= {path: f'{{"of": "{path}"}}' for path in beside}
    files["private/notes.json"] = "secret"
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    (tmp_path / "docs" / "of").mkdir(parents=True)
    (tmp_path / "docs" / "of" / "catalog.json").write_text('{"the": "hub"}')
    publication, docs = Publication(tmp_path), Publication(tmp_path / "docs")
    addresses = [f"http://127.0.0.1:{server.server_port}" for server in (publication, docs)]
    try:
        with container(addresses[0], f"{addresses[1]}/of/catalog.json"):
            assert [ask(page)[0] for page in ("/", "/local.html")] == [200, 200]

            # nothing of the reader reaches the publication, and no cookie of it the reader
            found = ask("/data/catalog.json?reader=1", Cookie="reader=1", Authorization="reader")
            assert found[:2] == (200, "{}")
            ((path, names),) = publication.asked
            assert path == "/catalog.json" and names <= {"host", "user-agent", "connection"}

            # what comes in place of a study is kept neither here nor by the reader
            html = "text/html"
            for down, kind in ((200, html), (200, "application/json-seq"), (302, html)):
                publication.down, publication.down_type = down, kind
                status, text, headers = ask(f"/data/{snapshot}")
                assert (status, text) == (down, "down")
                assert headers["Cache-Control"] == "no-cache" and "Location" not in headers
            publication.down = None
            status, text, headers = ask(f"/data/{snapshot}")
            assert (status, text) == (200, files[snapshot])
            assert headers["Cache-Control"] == "public, max-age=31536000, immutable"
            assert "Set-Cookie" not in headers
            for path in beside:
                assert ask(f"/data/{path}")[:2] == (200, files[path])
            # a file an author published is downloaded, never shown as a page
            (tmp_path / study / "files").mkdir()
            (tmp_path / study / "files" / "0123456789abcdef").write_text("<script>x</script>")
            status, text, headers = ask(f"/data/{study}/files/0123456789abcdef")
            assert (status, text) == (200, "<script>x</script>")
            assert headers.get_all("Content-Type") == ["application/octet-stream"]
            assert headers["Content-Disposition"] == "attachment"
            assert "sandbox" in headers["Content-Security-Policy"]
            # the ids k4opt gives studies: 32 digits
            plain = f"studies/{'0' * 32}/snapshots/0123456789abcdef.json"
            (tmp_path / plain).parent.mkdir(parents=True)
            (tmp_path / plain).write_text('{"a": "study"}')
            assert ask(f"/data/{plain}")[:2] == (200, '{"a": "study"}')

            for other in (
                "",
                "private/notes.json",
                f"{study}/",
                f"{study}/snapshots/ffffffffffffffff.json",  # there is none
                f"{study}/../../private/notes.json",
                f"{study}/snapshots/..%2f..%2f..%2fprivate%2fnotes.json",
            ):
                assert ask(f"/data/{other}")[0] == 404, other
            for method, name in (("POST", "catalog.json"), ("PUT", snapshot)):
                assert ask(f"/data/{name}", method)[0] == 403, method

            # the catalog of k4OptHub, from where that is: asked for as little of the reader, not
            # kept while something else comes in its place, and read while the publication is down
            publication.down = 200
            for down in (302, 200):
                docs.down = down
                status, text, headers = ask("/data/hub.json")
                assert (status, text) == (down, "down") and "Location" not in headers
            docs.down = None
            docs.asked.clear()
            found = ask("/data/hub.json?reader=1", Cookie="reader=1", Authorization="reader")
            assert found[:2] == (200, '{"the": "hub"}') and "Set-Cookie" not in found[2]
            assert found[2]["Cache-Control"] == "no-cache"
            assert "Strict-Transport-Security" not in found[2]
            ((path, names),) = docs.asked
            assert path == "/of/catalog.json" and names <= {"host", "user-agent", "connection"}
            assert ask("/data/hub.json", "POST")[0] == 403
            publication.down = None
            docs.stop()  # the publication does not need it
            assert ask("/data/catalog.json")[:2] == (200, "{}")

            publication.stop()  # what was read stays at hand, and the rest of Studio works
            assert ask(f"/data/{snapshot}")[:2] == (200, files[snapshot])
            assert ask("/data/hub.json")[:2] == (200, '{"the": "hub"}')
            assert ask("/local.html")[0] == 200
    finally:
        publication.stop()
        docs.stop()
