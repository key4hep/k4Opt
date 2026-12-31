"""Reading EDM4hep files, for measurements and evaluators.

``podio`` comes from the Key4hep stack and is imported only when a file is opened, so this
module imports without it. Every problem with a file (``podio`` missing, a file that cannot be
opened, a missing category or collection, an unexpected element type, an exception of the C++
reader) is an :class:`EvaluationFailed`, which ``k4opt`` reports as a ``failed`` result: a file
the reader could not read is a :class:`FileUnread`, which ``k4opt`` reports so only where the
filesystem gives the file's bytes as its task made them (otherwise the attempt is lost and run
again), and ``podio`` that cannot be loaded a :class:`ReaderUnavailable`, never a verdict.
"""

from __future__ import annotations

import contextlib
import itertools
from collections.abc import Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, overload

from k4opt.errors import EvaluationFailed, FileUnread, ReaderUnavailable
from k4opt.event_files import podio_type, type_name
from k4opt.study.schema import near


def _frames(path: Path) -> Any:
    """The events (podio frames) of an EDM4hep file, iterable and with a ``len``.

    Imports the Key4hep ``podio``. Counting asks the reader for the number of entries; only
    iterating reads the frames.
    """
    try:
        from podio.reading import get_reader
    except ImportError as exc:
        raise ReaderUnavailable(
            f"podio is not available (is the Key4hep environment set up?): {exc}"
        ) from exc
    reader = get_reader(str(path))
    if "events" not in reader.categories:
        raise EvaluationFailed(f"{path.name} has no 'events' category")
    return reader.get("events")


@contextlib.contextmanager
def _unreadable(path: Path) -> Iterator[None]:
    try:
        yield
    except ImportError as exc:  # what podio needs, loaded as a file is opened (a ROOT library)
        raise ReaderUnavailable(f"cannot read {path.name}: {type(exc).__name__}: {exc}") from exc
    except Exception as exc:
        # The Key4hep reader raises C++ exceptions (std::runtime_error, ROOT's RException)
        # that are not subclasses of Python's RuntimeError, so no narrower type is enough. They
        # mean an unusable file, or a filesystem that failed the reader (an OSError, or a C++
        # exception that does not say), not a bug in the caller: k4opt asks the filesystem which
        raise FileUnread(f"cannot read {path.name}: {type(exc).__name__}: {exc}", path) from exc


class _Elements(list[Any]):
    """The elements of one collection. podio elements do not own their data, the event (podio
    frame) does, so the list keeps its event alive: lists may be kept after reading on."""

    def __init__(self, elements: Any, event: Any) -> None:
        super().__init__(elements)
        self.event = event


def count_events(path: Path) -> int:
    """The number of events in the EDM4hep file ``path``."""
    with _unreadable(path):
        return len(_frames(path))


def ends_empty(path: Path, last: int = 1) -> bool:
    """Whether one of the ``last`` events of the EDM4hep file ``path`` has a collection of
    simulated particles (``MCParticles``) that holds none."""
    name = "MCParticles"
    with _unreadable(path):
        frames = _frames(path)
        return any(
            name in frame.getAvailableCollections() and len(frame.get(name)) == 0
            for frame in (frames[i] for i in range(max(0, len(frames) - last), len(frames)))
        )


class Event:
    """One event of an EDM4hep file. Each collection read from it is an attribute named after
    its role (``event.hits``): the list of its elements in this event. ``Event(hits=[...])`` makes
    one for a test (:func:`~k4opt.evaluation.measure`)."""

    __slots__ = ("_collections",)

    def __init__(self, /, **collections: list[Any]) -> None:
        self._collections = collections

    def __getattr__(self, role: str) -> list[Any]:
        if role.startswith("_"):  # not a role; also keeps copying and pickling from recursing
            raise AttributeError(role)
        try:
            return self._collections[role]
        except KeyError:
            roles = ", ".join(self._collections)
            raise AttributeError(f"the event has no collection {role!r}; it has {roles}") from None

    def __repr__(self) -> str:
        sizes = ", ".join(f"{role}={len(elements)}" for role, elements in self._collections.items())
        return f"Event({sizes})"


def read_events(path: Path, collections: Mapping[str, tuple[str, str]]) -> Iterator[Event]:
    """Each event of ``path``, in file order, with the collections ``collections`` names.

    ``collections`` maps a role to ``(collection, value_type)``; ``value_type`` is the podio type
    of the elements, ``"SimCalorimeterHit"`` or ``"edm4hep::SimCalorimeterHit"`` (the
    ``edm4hep::`` prefix is implied), or a link, ``"Link<ReconstructedParticle,MCParticle>"``.
    All collections of an :class:`Event` come from the same event (podio frame), so they belong to
    the same physics event; nothing is matched up across files. An existing but empty collection
    is read like any other. A collection that is missing in an event, or holds another type,
    raises :class:`EvaluationFailed` when that event is reached, never an empty result. Each list
    keeps its event in memory, so lists can be kept and used after the next event is read. A file
    that ends before the number of events it
    records raises once the last event was read.
    """
    wanted = {
        role: (name, podio_type(value_type)) for role, (name, value_type) in collections.items()
    }
    with _unreadable(path):
        frames = _frames(path)
        entries, read = len(frames), 0
        for index, event in enumerate(frames):
            read = index + 1
            available = event.getAvailableCollections()
            found: dict[str, list[Any]] = {}
            for role, (name, value_type) in wanted.items():
                if name not in available:
                    raise EvaluationFailed(
                        f"collection {name!r} is missing in event {index} of {path.name}; "
                        f"{near(name, sorted(available))}"
                    )
                elements = event.get(name)
                held = type_name(elements.getValueTypeName())
                if held != value_type:
                    raise EvaluationFailed(
                        f"collection {name!r} holds {held!r}, expected {value_type!r}"
                    )
                # read here, where a failing reader is reported, not where the caller uses them
                found[role] = _Elements(elements, event)
            yield Event(**found)
        # the event count checked by k4opt is the number of entries the file records; a damaged
        # file can stop earlier without raising
        if read != entries:  # as the reader stops where the filesystem fails it, too
            raise FileUnread(f"{path.name} records {entries} events, but {read} were read", path)


class _Joined(list[Any]):
    """The elements of several collections of one event, which are kept as long as this is."""

    def __init__(self, parts: Sequence[Sequence[Any]]) -> None:
        super().__init__(itertools.chain.from_iterable(parts))
        self.parts = parts


class FileEvents(Sequence[Event]):
    """The events of ``files``, read each time they are gone through. ``collections`` maps each
    attribute of an event to the names of the collections it joins, and their type; a class of
    measurements gives them with :meth:`reading`."""

    def __init__(
        self, files: Sequence[Path], collections: Mapping[str, tuple[list[str], str]] | None = None
    ) -> None:
        self.files, self._collections = tuple(files), collections
        self._count: int | None = None

    def reading(self, collections: Mapping[str, tuple[list[str], str]]) -> FileEvents:
        """The same events, with ``collections``."""
        events = FileEvents(self.files, collections)
        events._count = self._count
        return events

    def __iter__(self) -> Iterator[Event]:
        if self._collections is None:
            raise TypeError("give the events to a class: it says which collections it reads")
        wanted = {
            f"{key}/{i}": (name, kind)
            for key, (names, kind) in self._collections.items()
            for i, name in enumerate(names)
        }
        for path in self.files:
            for event in read_events(path, wanted):
                found = {}
                for key, (names, _) in self._collections.items():
                    parts = [event._collections[f"{key}/{i}"] for i in range(len(names))]
                    found[key] = parts[0] if len(parts) == 1 else _Joined(parts)
                yield Event(**found)

    def __len__(self) -> int:
        if self._count is None:
            self._count = sum(map(count_events, self.files))
        return self._count

    @overload
    def __getitem__(self, index: int) -> Event: ...
    @overload
    def __getitem__(self, index: slice) -> list[Event]: ...
    def __getitem__(self, index: int | slice) -> Any:
        places = range(len(self))[index]
        if isinstance(places, range):
            if places.step < 0:
                return list(self)[index]
            return list(itertools.islice(self, places.start, places.stop, places.step))
        return next(itertools.islice(self, places, None))


def available_collections(path: Path) -> tuple[str, ...]:
    """The names of the collections of the first event of ``path``, none of which is read;
    empty for a file without events."""
    with _unreadable(path):
        for event in _frames(path):
            return tuple(str(name) for name in event.getAvailableCollections())
    return ()


def collection_types(path: Path, names: Iterable[str]) -> dict[str, str]:
    """The type of the elements (``edm4hep::SimCalorimeterHit``) of each collection of ``names``
    that the first event of ``path`` holds.

    Only those collections are read: podio unpacks a collection when it is read, so another one
    that cannot be (an unknown datamodel, say) does not matter here.
    """
    with _unreadable(path):
        for event in _frames(path):
            available = {str(name) for name in event.getAvailableCollections()}
            return {
                name: type_name(event.get(name).getValueTypeName())
                for name in names
                if name in available
            }
    return {}
