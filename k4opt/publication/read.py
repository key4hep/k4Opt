"""Reading a publication: from a directory or over HTTP(S), the same files and the same checks.

:func:`open_publication` takes where a publication is: a directory, or the ``http://`` or
``https://`` URL it is served at (by WebEOS, any static web server, an object store's web
endpoint). Either is read file by file, by the paths its catalog gives, never by listing a
directory, and no catalog entry can name a file outside the publication or another URL: its paths
are checked to be the ones the entry's own id and SHA-256 give
(:class:`~k4opt.publication.CatalogEntry`). Over HTTP, TLS certificates are verified, a
redirect is refused (a login page is no catalog) and every read is bounded in time and size. A
snapshot must be exactly the bytes its entry names, so a partial copy is never read as a study.
"""

from __future__ import annotations

import contextlib
import hashlib
import http.client
import os
import socket
import ssl
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any, Protocol

from k4opt import __version__
from k4opt.errors import is_dir, realpath
from k4opt.optimization import OptimizationError, StudyResults
from k4opt.optimization.about import described
from k4opt.publication.catalog import (
    CATALOG_NAME,
    MAX_CATALOG_BYTES,
    Catalog,
    CatalogEntry,
    Snapshot,
    loads,
)
from k4opt.publication.errors import (
    NothingPublishedError,
    PublicationError,
    PublicationUnavailableError,
)
from k4opt.publication.sheet import PublishedArtifact, SoftwareSheet

TIMEOUT = 30.0
"""Seconds a server may take to connect, and between two parts of an answer."""
DEADLINE = 120.0
"""Seconds a whole answer may take to arrive, however steadily it trickles in: once they are up,
its TCP connection is shut down, whatever waits on it (a proxy's tunnel, TLS, the headers, the
body). One that is still being made, at most :data:`TIMEOUT`, is shut down as soon as it is made;
looking the host's name up is the system resolver's, which no deadline here bounds."""
_CHUNK = 2**16


class _MissingFileError(Exception):
    """The file is not there: an answer, unlike a server that does not answer."""


class _Source(Protocol):
    location: str

    def read(self, relative: str, limit: int) -> bytes:
        """The file at ``relative`` (a path its catalog gives, or ``catalog.json``), at most
        ``limit`` bytes; :class:`_MissingFileError` if it is not there."""
        ...


class Publication:
    """A publication, read where it is: :meth:`catalog` says which studies it holds,
    :meth:`study` reads one of them. Nothing is cached here; every call reads again."""

    def __init__(self, source: _Source) -> None:
        self._source = source

    @property
    def location(self) -> str:
        """The directory or URL it is read from."""
        return self._source.location

    def catalog(self) -> Catalog:
        """The catalog, checked. Raises :class:`NothingPublishedError` if there is none,
        :class:`PublicationUnavailableError` if it cannot be read just now and
        :class:`PublicationError` if it is malformed."""
        try:
            data = self._source.read(CATALOG_NAME, MAX_CATALOG_BYTES)
        except _MissingFileError:
            raise NothingPublishedError(
                f"nothing is published at {self.location}: it holds no {CATALOG_NAME}"
            ) from None
        return Catalog.from_json(data)

    def study(self, entry: CatalogEntry) -> StudyResults:
        """The study ``entry`` names, read from its snapshot and checked: its bytes are exactly
        those the entry names, it reads back as the JSON form of a study
        (:meth:`~k4opt.optimization.StudyResults.from_dict`), and it is the study the entry
        describes. What its authors say of it is what the entry says. Raises
        :class:`PublicationUnavailableError` if it cannot be read just now or arrives short, and
        :class:`PublicationError` if it is missing or does not hold up."""
        where = f"{self.location}: {entry.snapshot.path}"
        data = self._checked(entry.snapshot, entry.snapshot.path)
        try:
            results = StudyResults.from_dict(loads(data, where))
        except OptimizationError as exc:
            raise PublicationError(f"{where}: {exc}") from None
        entry.check(results)
        return described(replace(results, corrected=entry.about))

    def software(self, entry: CatalogEntry) -> SoftwareSheet | None:
        """The software sheet ``entry`` names, read and checked; ``None`` if it has none (a study
        published from its JSON form). Raises what :meth:`study` raises for a file."""
        if entry.software is None:
            return None
        data = self._checked(entry.software, entry.software.path)
        where = f"{self.location}: {entry.software.path}"
        return SoftwareSheet.from_json(data, entry.id, entry.snapshot.sha256, where)

    def artifact(self, artifact: PublishedArtifact) -> bytes:
        """The bytes of the file ``artifact`` names, exactly as its sheet says. Raises what
        :meth:`study` raises for a file."""
        where = Snapshot(artifact.path, artifact.sha256, artifact.bytes)
        return self._checked(where, artifact.path)

    def _checked(self, held: Snapshot, path: str) -> bytes:
        """The bytes of the file ``held`` names, exactly its size and SHA-256."""
        where = f"{self.location}: {path}"
        try:
            data = self._source.read(path, held.bytes)
        except _MissingFileError:
            raise PublicationError(
                f"{where} is not there, though the catalog names it: it was moved away, or the "
                "publication was copied in part"
            ) from None
        if len(data) < held.bytes:
            raise PublicationUnavailableError(
                f"{where} arrived with {len(data)} of its {held.bytes} bytes"
            )
        if hashlib.sha256(data).hexdigest() != held.sha256:
            raise PublicationError(f"{where} is not the file its catalog names (other bytes)")
        return data


def open_publication(location: str | os.PathLike[str]) -> Publication:
    """The publication at ``location``: an ``http://`` or ``https://`` URL, or a directory.
    Nothing is read yet. Raises :class:`PublicationError` for a URL of another kind."""
    text = os.fspath(location)
    scheme = urllib.parse.urlsplit(text).scheme if "://" in text else ""
    if scheme in ("http", "https"):
        return Publication(_Http(text))
    if scheme:
        raise PublicationError(
            f"{text}: a publication is read from a directory or an http(s) URL, not {scheme}://"
        )
    return Publication(_Local(Path(text).expanduser()))


class _Local:
    """A publication in a directory."""

    def __init__(self, root: Path) -> None:
        self.root = Path(os.path.abspath(root))
        self.location = str(self.root)

    def read(self, relative: str, limit: int) -> bytes:
        path = self.root / relative
        try:  # a directory that cannot be looked at now is no publication's absence
            published = is_dir(self.root)
            inside = published and Path(realpath(path)).is_relative_to(realpath(self.root))
        except OSError as exc:
            raise PublicationUnavailableError(
                f"cannot look at {path}: {exc.strerror or exc}"
            ) from exc
        if not published:
            raise NothingPublishedError(f"nothing is published at {self.root}: it is no directory")
        if not inside:
            raise PublicationError(f"{path} leads out of the publication {self.root}")
        try:
            with path.open("rb") as handle:
                data = handle.read(limit + 1)
        except FileNotFoundError:
            raise _MissingFileError from None
        except OSError as exc:
            raise PublicationUnavailableError(f"cannot read {path}: {exc.strerror or exc}") from exc
        if len(data) > limit:
            raise PublicationError(f"{path} is larger than the {limit} bytes it may be")
        return data


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None  # the 3xx answer is raised as it is


class _Deadline:
    """The time one answer may take as a whole (:data:`DEADLINE`): once it is up, the connection
    that brings it is shut down, which ends any read that waits on it, however little at a time a
    server sends (a socket's timeout bounds only each wait). Each connection is watched by a
    descriptor of its own, made with it: TLS takes the descriptor it was made with, not the
    connection, and shutting either down shuts the connection down. Started and stopped as a
    context, which closes those descriptors."""

    def __init__(self, seconds: float) -> None:
        self.expired = False
        self._lock = threading.Lock()
        self._sockets: list[socket.socket] = []
        self._timer = threading.Timer(seconds, self._expire)
        self._timer.daemon = True

    def __enter__(self) -> _Deadline:
        self._timer.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._timer.cancel()
        with self._lock:
            for each in self._sockets:
                each.close()
            self._sockets.clear()

    def watch(self, made: socket.socket) -> None:
        """Shut ``made``, a connection just made, down when the time is up: at once if it is.
        Raises :class:`OSError` if it cannot be watched."""
        held = made.dup()  # the connection, whatever takes ``made``'s own descriptor
        with self._lock:
            self._sockets.append(held)
            if self.expired:
                _shut(held)

    def _expire(self) -> None:
        with self._lock:
            self.expired = True
            for each in self._sockets:
                _shut(each)

    def opener(self) -> urllib.request.OpenerDirector:
        """An opener whose connections are watched, which follows no redirect."""
        watch = self.watch

        def watched(connection: http.client.HTTPConnection) -> None:
            # the TCP connection, watched as soon as it is made: before a proxy's tunnel is
            # negotiated over it and TLS is, each of which a server could make last
            # http.client makes it with the instance's own ``_create_connection``
            made: Callable[..., socket.socket] = vars(connection)["_create_connection"]

            def create(*args: Any, **kwargs: Any) -> socket.socket:
                sock = made(*args, **kwargs)
                try:
                    watch(sock)
                except OSError:
                    sock.close()
                    raise
                return sock

            vars(connection)["_create_connection"] = create

        class Http(http.client.HTTPConnection):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                watched(self)

        class Https(http.client.HTTPSConnection):
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                super().__init__(*args, **kwargs)
                watched(self)

        class HttpHandler(urllib.request.HTTPHandler):
            def http_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
                return self.do_open(Http, req)

        class HttpsHandler(urllib.request.HTTPSHandler):
            def __init__(self) -> None:
                self.tls = ssl.create_default_context()  # certificates and host name verified
                super().__init__(context=self.tls)

            def https_open(self, req: urllib.request.Request) -> http.client.HTTPResponse:
                return self.do_open(Https, req, context=self.tls)

        return urllib.request.build_opener(_NoRedirect, HttpHandler, HttpsHandler)


def _shut(made: socket.socket) -> None:
    with contextlib.suppress(OSError):
        made.shutdown(socket.SHUT_RDWR)


class _Http:
    """A publication served at an HTTP(S) URL."""

    def __init__(self, url: str) -> None:
        parts = urllib.parse.urlsplit(url)
        if not parts.netloc or parts.query or parts.fragment:
            raise PublicationError(f"{url}: a publication's URL names a host and no query")
        self.location = url.rstrip("/")

    def read(self, relative: str, limit: int) -> bytes:
        url = f"{self.location}/{relative}"  # a checked path: letters, digits, - . /
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Cache-Control": "no-cache",  # the catalog changes; a snapshot never does
                "User-Agent": f"k4opt/{__version__}",
            },
        )
        late = f"{url} did not arrive within {DEADLINE:g} s"
        parts: list[bytes] = []
        size = 0
        deadline = _Deadline(DEADLINE)
        try:
            with deadline, deadline.opener().open(request, timeout=TIMEOUT) as response:
                while size <= limit and not deadline.expired:
                    part: bytes = response.read(min(_CHUNK, limit + 1 - size))
                    if not part:
                        break
                    parts.append(part)
                    size += len(part)
                if deadline.expired:  # cut short by it: what came is not the whole
                    raise PublicationUnavailableError(f"{late} ({size} bytes so far)")
                data = b"".join(parts)
        except urllib.error.HTTPError as exc:
            exc.close()  # an error answer holds its connection too
            if exc.code in (404, 410):
                raise _MissingFileError from None
            if 300 <= exc.code < 400:
                raise PublicationError(
                    f"{url} redirects to {exc.headers.get('Location')}: a publication is read "
                    "where it is served, and a login page is no catalog; serve it without one"
                ) from None
            if exc.code >= 500 or exc.code in (408, 429):
                raise PublicationUnavailableError(f"{url}: the server answers {exc.code}") from None
            raise PublicationError(f"{url}: the server answers {exc.code} {exc.reason}") from None
        except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
            if deadline.expired:  # the connection it shut down
                raise PublicationUnavailableError(f"{late} ({size} bytes so far)") from None
            reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
            raise PublicationUnavailableError(f"{url} cannot be read just now: {reason}") from None
        if len(data) > limit:
            raise PublicationError(f"{url} is larger than the {limit} bytes it may be")
        return data
