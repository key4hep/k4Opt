"""Reading EDM4hep files for evaluators.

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
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from typing import Any

from k4opt.evaluation.errors import EvaluationFailed, FileUnread, ReaderUnavailable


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


def _type_name(name: Any) -> str:
    """The text of a podio type name, which is a C++ ``string_view`` (not a ``str``) in PyROOT."""
    return name if isinstance(name, str) else str(name.data())[: int(name.size())]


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


def _full_type(value_type: str) -> str:
    """``SimCalorimeterHit`` as podio names it, ``edm4hep::SimCalorimeterHit``."""
    return value_type if "::" in value_type else f"edm4hep::{value_type}"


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
    ``edm4hep::`` prefix is implied). All collections of an :class:`Event` come from the same
    event (podio frame), so they belong to the same physics event; nothing is matched up across
    files. An existing but empty collection is read like any other. A collection that is missing
    in an event, or holds another type, raises :class:`EvaluationFailed` when that event is
    reached, never an empty result. Each list keeps its event in memory, so lists can be kept
    and used after the next event is read. A file that ends before the number of events it
    records raises once the last event was read.
    """
    wanted = {
        role: (name, _full_type(value_type)) for role, (name, value_type) in collections.items()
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
                        f"collection {name!r} is missing in event {index} of {path.name}"
                    )
                elements = event.get(name)
                held = _type_name(elements.getValueTypeName())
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


def read_collection(path: Path, collection: str, value_type: str) -> Iterator[Any]:
    """The collection ``collection`` of each event of ``path`` as a list, in file order.

    The one-collection form of :func:`read_events`, with the same rules.
    """
    for event in read_events(path, {"elements": (collection, value_type)}):
        yield event.elements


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
                name: _type_name(event.get(name).getValueTypeName())
                for name in names
                if name in available
            }
    return {}
