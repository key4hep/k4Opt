"""A study file joined with the files it includes and the problem it names.

A file wins over what it includes, key by key; what it replaced is kept for people to see. Two
included files that say different things are an error until the file that includes them decides.
A problem is joined in the same way, except that what it says holds.

While files are joined, ``None`` marks a key that ``null`` removed.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Container, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

from k4opt.errors import ConfigError
from k4opt.study.errors import Place, StudyError, shown
from k4opt.study.reading import List, Map, Raw, read
from k4opt.study.schema import OWN, STUDY, Entries, Section, Shape, nothing_to_remove
from k4opt.study.schema import read as read_keys
from k4opt.workspace import check_belongs, check_reference, find_root

VERSION = 1
FIXED = ("geometry", "simulation", "reconstruction")
"""What a study with a problem does not write: the problem's author says it, or nobody."""

NAMES = ("include", "problem")
"""The keys that name other files."""

type Keys = tuple[str, ...]
"""The keys that lead to a value."""


@dataclass(frozen=True, slots=True)
class Replaced:
    """A value of an included file that the file including it replaced (``new`` is ``None`` if it
    removed it)."""

    path: str
    old: Raw
    old_place: Place
    new: Raw
    new_place: Place


@dataclass(frozen=True, slots=True)
class Document:
    """All a study says: ``data``, its files joined; ``replaced``, what they took back of one
    another; and ``problem``, the content of the problem it names, already part of ``data``.
    ``files`` are the names of all files it was read from, the study first."""

    name: str
    root: Path
    data: Map
    replaced: tuple[Replaced, ...] = ()
    problem: Map | None = None
    files: tuple[str, ...] = ()


def load(study: str | os.PathLike[str], whole: bool = True) -> Document:
    """The study file ``study``, joined with all it includes. Raises :class:`StudyError`. If it is
    not ``whole``, but a file that studies include, it may lack what a study needs."""
    try:
        path = Path(study).expanduser()
        real = os.path.realpath(path)
    except (RuntimeError, ValueError) as exc:  # ~nobody, or a character no path has
        raise StudyError("file-unreadable", f"{shown(os.fspath(study))}: {exc}") from None
    root = find_root(path)
    name = os.path.relpath(real, os.path.realpath(root))
    files = _Files(root)
    own = files.composed(name, path, (), None)
    data, problem = _without(own.data, NAMES), None
    if (reference := own.data.get("problem")) is not None:
        problem = files.included(str(reference), own.data.places["problem"], (real,)).data
        problem = _unmarked(_without(problem, NAMES), files.removed)
        data = _under(_without(problem, OWN), own, name, files.removed)
        problem = _options(problem, file_name(str(reference)), files.taken)
    elif own.empty:
        raise nothing_to_remove(".".join(own.empty[0][0]), own.empty[0][1])
    data = _options(_unmarked(data, files.removed), name, files.taken)
    data = read_keys(data, Place(name, 1, 1), whole=whole)
    return Document(name, root, data, tuple(files.replaced), problem, tuple(files.names))


def file_name(reference: str) -> str:
    """The name of the file a study names as ``reference``: its path from the workspace, the same
    for ``./problems/p.yaml`` and ``problems/p.yaml``."""
    return os.path.normpath(reference)


type Given = tuple[Raw, Place]
"""What one file says, and where."""


@dataclass
class _Composed:
    """A file joined with what it includes, and where it has ``null`` and nothing to remove."""

    data: Map
    empty: list[tuple[Keys, Place]] = field(default_factory=list)
    included: list[tuple[str, Place, set[str]]] = field(default_factory=list)
    """The files it names: as it is written, where, and the names of all files read for it."""


class _Files:
    """The files of one study, each composed once."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.names: list[str] = []
        self.replaced: list[Replaced] = []
        self.taken: set[Place] = set()
        self.removed: dict[tuple[Place, Keys], Map] = {}
        self._composed: dict[str, _Composed] = {}

    def included(self, reference: str, at: Place, chain: tuple[str, ...]) -> _Composed:
        """The file ``reference``, named at ``at`` by the last of the files ``chain``."""
        path = self.root / reference
        problem = check_reference(reference, external=False)
        if problem is not None:
            raise StudyError("include-invalid", f"{reference} {problem}", at)
        real = os.path.realpath(path)
        if real in chain:
            names = [os.path.relpath(each, os.path.realpath(self.root)) for each in chain]
            cycle = " > ".join([*names[chain.index(real) :], reference])
            raise StudyError("include-invalid", f"files include each other: {cycle}", at)
        if not path.is_file():
            hint = f"paths start at the workspace, {self.root}"
            raise StudyError("include-invalid", f"{reference} does not exist", at, hint)
        try:
            check_belongs(self.root, path, reference)
        except ConfigError as exc:
            raise StudyError("include-invalid", str(exc), at) from None
        composed = self.composed(file_name(reference), path, chain, at)
        if composed.empty:
            keys, place = composed.empty[0]
            raise nothing_to_remove(".".join(keys), place)
        return composed

    def composed(
        self, name: str, path: Path, chain: tuple[str, ...], named: Place | None
    ) -> _Composed:
        """The file ``path``, called ``name``, joined with what it includes; ``named`` is where
        another file names it, ``None`` for the study itself."""
        real = os.path.realpath(path)
        if real in self._composed:
            return self._composed[real]
        self.names.append(name)
        own = _part(read(path, name), name)
        if named is not None and "problem" in own:
            message = "only the study itself names a problem"
            raise StudyError("include-invalid", message, own.places["problem"])

        given: list[Map] = []
        included: list[tuple[str, Place, set[str]]] = []
        includes = own.get("include")
        places = includes.places if isinstance(includes, List) else [own.places.get("include")]
        for reference, at in zip(
            includes if isinstance(includes, List) else [includes], places, strict=True
        ):
            if reference is not None and at is not None:
                file = self.included(str(reference), at, (*chain, real))
                given.append(_without(file.data, (*OWN, *NAMES)))
                names = {file_name(str(reference))}.union(*(names for _, _, names in file.included))
                included.append((str(reference), at, names))

        def disagree(keys: Keys, first: Given, second: Given) -> StudyError:
            message = f"{'.'.join(keys)} is also given at {first[1]}"
            hint = f"say in {name} which one holds"
            for one, other in ((first, second), (second, first)):
                if one[0] is None:
                    message = f"{'.'.join(keys)} is removed at {one[1]}, and given here"
                    hint = f"in {name}, write null to leave it out, or write it out to keep it"
                    return StudyError("include-conflict", message, other[1], hint)
            return StudyError("include-conflict", message, second[1], hint)

        join = _Join(disagree, self.removed)
        composed = _Composed(join.over(given, own, STUDY, ()), join.empty, included)
        self.replaced += join.replaced
        self.taken |= join.taken
        self._composed[real] = composed
        return composed


def _part(raw: Map, name: str) -> Map:
    """The keys of one file, checked."""
    version = raw.get("k4opt")
    if version is None:
        start = Place(name, 1, 1)
        raise StudyError("version-unknown", f"start the file with k4opt: {VERSION}", start)
    if version != VERSION or isinstance(version, bool):
        message = f"this k4Opt reads k4opt: {VERSION}"
        raise StudyError("version-unknown", message, raw.places["k4opt"])
    return read_keys(raw, Place(name, 1, 1))


def _joins(shape: Shape | None) -> bool:
    return isinstance(shape, Section | Entries)


def _without(data: Map, keys: Container[str]) -> Map:
    result = Map()
    for key, value in data.items():
        if key not in keys:
            result.put(key, value, data.places[key])
    return result


def _choice(shape: Shape) -> tuple[str, ...]:
    """The keys that say what an entry is."""
    return shape.choice if isinstance(shape, Section) else ()


def _choices(shape: Shape, entries: Iterable[Raw]) -> set[object]:
    """What ``entries`` say they are (their class, their file, or for a sample its kind of source):
    nothing if none says so."""
    keys = _choice(shape)
    return {
        entry[key] if len(keys) == 1 else key
        for entry in entries
        if isinstance(entry, Map)
        for key in keys
        if entry.get(key) is not None
    }


def _same(a: Raw, b: Raw) -> bool:
    """Whether both are written alike: ``1`` is not ``true``, which Python takes for equal."""
    if isinstance(a, Map) and isinstance(b, Map):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, List) and isinstance(b, List):
        return len(a) == len(b) and all(map(_same, a, b))
    return type(a) is type(b) and a == b


@dataclass
class _Join:
    """Joins what a file says itself with what its included files say, which are kept apart until
    it is known what the file decides."""

    disagree: Callable[[Keys, Given, Given], StudyError]
    removed: dict[tuple[Place, Keys], Map]
    """For ``null`` in the place of a mapping, by where it is written and the keys that lead to it:
    ``null`` for each of the keys that were there. It does not speak of what another file has."""
    replaced: list[Replaced] = field(default_factory=list)
    empty: list[tuple[Keys, Place]] = field(default_factory=list)
    taken: set[Place] = field(default_factory=set)
    """Where ``null`` removed something."""

    def over(
        self, given: Sequence[Map], own: Map, shape: Shape, path: Keys, gone: Sequence[Map] = ()
    ) -> Map:
        """``own`` over ``given``. ``gone``: what was there and is replaced as a whole, so that
        ``null`` for a part of it removes something."""
        result = Map()
        for key in dict.fromkeys(key for each in (*given, own) for key in each):
            keys, inner = (*path, key), shape.inner(key)
            said: list[Given] = []
            for each in given:
                if key in each and (each[key], each.places[key]) not in said:
                    said.append((each[key], each.places[key]))
            if key in own:
                lost = [each[key] for each in gone if each.get(key) is not None]
                value = self._decided(keys, said, own[key], own.places[key], inner, lost)
                result.put(key, value, own.places[key])
            else:
                value = self._agreed(keys, said, inner)
                written = [at for _, at in said if not _implied(self.removed, keys, at)]
                result.put(key, value, (written or [said[-1][1]])[-1])
        return result

    def _agreed(self, keys: Keys, said: list[Given], shape: Shape | None) -> Raw:
        spelled = self._spelled_out(keys, said, shape)
        if all(old is None for old, _ in said):
            self._remove(
                keys, [old for old, _ in spelled if isinstance(old, Map)], shape, said[-1][1]
            )
            return None
        if maps := _alike(spelled, shape):
            try:
                return self.over(maps, Map(), cast(Shape, shape), keys)
            except StudyError:
                if any(old is None for old, _ in said) and not _independent(keys):
                    self._check(keys, said)  # null for it decides all of it at once
                raise
        self._check(keys, said)
        return said[-1][0]

    def _check(self, keys: Keys, said: list[Given]) -> None:
        # one that was removed is the first to name, whatever the order of the files
        one = next((at for at, each in enumerate(said) if each[0] is None), 0)
        for other, each in enumerate(said):
            if not _same(said[one][0], each[0]):
                raise self.disagree(keys, said[min(one, other)], said[max(one, other)])

    def _spelled_out(self, keys: Keys, said: list[Given], shape: Shape | None) -> list[Given]:
        """``said``, with ``null`` for a mapping that is joined key by key written as ``null`` for
        each of its keys."""
        if shape is None or not _joins(shape) or _choice(shape):
            return said
        return [(self.removed.get((at, keys)) if old is None else old, at) for old, at in said]

    def _remove(self, keys: Keys, maps: list[Map], shape: Shape | None, at: Place) -> None:
        """Note what ``null``, written at ``at``, removes of ``maps``, which are joined."""
        if shape is None or not _joins(shape) or _choice(shape) or not maps:
            return
        nulls = self.removed[at, keys] = Map()
        for key in dict.fromkeys(key for each in maps for key in each):
            nulls.put(key, None, at)
            path, inner = (*keys, key), shape.inner(key)
            said = [(each[key], each.places[key]) for each in maps if key in each]
            below = [old for old, _ in self._spelled_out(path, said, inner) if isinstance(old, Map)]
            self._remove(path, below, inner, at)

    def _decided(
        self,
        keys: Keys,
        said: list[Given],
        new: Raw,
        at: Place,
        shape: Shape | None,
        gone: list[Raw],
    ) -> Raw:
        """``new``, over what the included files say in its place."""
        if isinstance(new, Map) and shape is not None and _joins(shape):
            maps = _alike(self._spelled_out(keys, said, shape), shape)
            kind = _choices(shape, [new])
            if maps and (not kind or _choices(shape, maps) <= kind):
                return self.over(maps, new, shape, keys)
            if not kind:  # an option more does not say which of the entries it belongs to
                self._check(keys, said)
            before = [each for each in (*(old for old, _ in said), *gone) if isinstance(each, Map)]
            new = self.over((), new, shape, keys, before)
        elif new is None:
            if gone or any(old is not None for old, _ in said):
                self.taken.add(at)
                spelled = self._spelled_out(keys, said, shape)
                self._remove(keys, [old for old, _ in spelled if isinstance(old, Map)], shape, at)
            elif not _sample_option(keys):
                self.empty.append((keys, at))
        for old, old_at in said:
            if old is not None and not _same(old, new):
                self.replaced.append(Replaced(".".join(keys), old, old_at, new, at))
        return new


def _alike(said: list[Given], shape: Shape | None) -> list[Map]:
    """The values of ``said`` if they are joined key by key: all are entries of one kind."""
    maps = [value for value, _ in said if isinstance(value, Map)]
    if shape is None or not _joins(shape) or len(maps) != len(said):
        return []
    return maps if len(_choices(shape, maps)) <= 1 else []


def _independent(keys: Keys) -> bool:
    """Whether ``keys`` lead to entries that say nothing of each other: one can go alone."""
    return keys[-1] in ("samples", "parameters", "measurements", "with")


def _sample_option(keys: Keys) -> bool:
    """Whether ``keys`` lead to an option of one sample, where ``null`` also removes the option
    given for all samples."""
    return len(keys) == 5 and keys[0] == "samples" and keys[2] in FIXED and keys[3] == "with"


def _implied(removed: dict[tuple[Place, Keys], Map], keys: Keys, at: Place) -> bool:
    """Whether the ``null`` at ``keys`` was not written, but follows from the one written at ``at``
    for the mapping it was in."""
    return (at, keys[:-1]) in removed


def _unmarked(data: Map, removed: dict[tuple[Place, Keys], Map], path: Keys = ()) -> Map:
    """``data`` without the marks of what it removed. An option that one sample does without stays
    marked, if ``null`` was written for the option itself."""
    result = Map()
    for key, value in data.items():
        keys, at = (*path, key), data.places[key]
        if isinstance(value, Map):
            result.put(key, _unmarked(value, removed, keys), at)
        elif value is not None or (_sample_option(keys) and not _implied(removed, keys, at)):
            result.put(key, value, at)
    return result


def _options(
    data: Map, file: str, taken: set[Place], path: Keys = (), top: Map | None = None
) -> Map:
    """``data``, where only a sample's option that is given for all samples can be ``None``. One in
    ``file`` itself that removes nothing is an error, unless it is one of ``taken``, which took back
    what an included file says; an included file cannot know."""
    top = data if top is None else top
    result = Map()
    for key, value in data.items():
        keys, at = (*path, key), data.places[key]
        if isinstance(value, Map):
            value = _options(value, file, taken, keys, top)
        elif value is None:
            section = top.get(keys[2])
            options = section.get("with") if isinstance(section, Map) else None
            if not isinstance(options, Map) or key not in options:
                if at.file == file and at not in taken:
                    raise nothing_to_remove(".".join(keys), at)
                continue
        result.put(key, value, at)
    return result


ANOTHER_QUESTION = "to ask another question, include: the file instead of naming it as the problem"


def _under(problem: Map, own: _Composed, name: str, removed: dict[tuple[Place, Keys], Map]) -> Map:
    """What the study ``name`` adds to ``problem``, joined with it; raises for what it changes."""
    study = _without(own.data, NAMES)

    def fixed(keys: Keys, given: Place | None, at: Place, says: str = "says") -> StudyError:
        what = ".".join(keys)
        if at.file == name:
            where = f", at {given}" if given else ", which leaves it as it is"
            message = f"{what} is fixed by the problem{where}"
            return StudyError("problem-fixed", message, at, ANOTHER_QUESTION)
        file, place = next((file, at_) for file, at_, names in own.included if at.file in names)
        message = f"{at} {says} {what}, which is fixed by the problem"
        return StudyError("problem-fixed", message, place, f"leave {file} out of include:")

    for key in FIXED:
        if study.get(key) is not None:
            raise fixed((key,), problem.places.get(key), study.places[key])
    for ours, theirs in (("scan", "optimize"), ("optimize", "scan")):
        if study.get(ours) is not None and theirs in problem:
            raise fixed((theirs,), problem.places[theirs], study.places[ours])
    entries = _unmarked(study, removed)
    for section in ("samples", "parameters", "measurements"):
        added, given = entries.get(section), problem.get(section)
        if isinstance(added, Map) and isinstance(given, Map):
            for entry in added:
                if entry in given and not _same(added[entry], given[entry]):
                    raise fixed((section, entry), given.places[entry], added.places[entry])
    for keys, at in own.empty:
        found: Raw = problem
        place = at
        for key in keys:
            if not isinstance(found, Map) or key not in found:
                raise nothing_to_remove(".".join(keys), at)
            place, found = found.places[key], found[key]
        raise fixed(keys, place, at)

    def disagree(keys: Keys, first: Given, second: Given) -> StudyError:
        return fixed(keys, first[1], second[1], "removes" if second[0] is None else "says")

    join = _Join(disagree, removed)
    return join.over((problem, study), Map(), STUDY, ())
