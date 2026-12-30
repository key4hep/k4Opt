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
    another; and ``problem``, the content of the problem it names, already part of ``data``."""

    name: str
    root: Path
    data: Map
    replaced: tuple[Replaced, ...] = ()
    problem: Map | None = None


def load(study: str | os.PathLike[str]) -> Document:
    """The study file ``study``, joined with all it includes. Raises :class:`StudyError`."""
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
        problem = _unmarked(_without(problem, NAMES))
        data = _under(_without(problem, OWN), own, name)
        problem = _options(problem, str(reference), files.taken)
    elif own.empty:
        raise nothing_to_remove(".".join(own.empty[0][0]), own.empty[0][1])
    data = _options(_unmarked(data), name, files.taken)
    whole = read_keys(data, Place(name, 1, 1), whole=True)
    return Document(name, root, whole, tuple(files.replaced), problem)


type Given = tuple[Raw, Place]
"""What one file says, and where."""


@dataclass
class _Composed:
    """A file joined with what it includes, and where it has ``null`` and nothing to remove."""

    data: Map
    empty: list[tuple[Keys, Place]] = field(default_factory=list)


class _Files:
    """The files of one study, each composed once."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.replaced: list[Replaced] = []
        self.taken: set[Place] = set()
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
        composed = self.composed(reference, path, chain, at)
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
        own = _part(read(path, name), name)
        if named is not None and "problem" in own:
            message = "only the study itself names a problem"
            raise StudyError("include-invalid", message, own.places["problem"])

        given: list[Map] = []
        includes = own.get("include")
        places = includes.places if isinstance(includes, List) else [own.places.get("include")]
        for reference, at in zip(
            includes if isinstance(includes, List) else [includes], places, strict=True
        ):
            if reference is not None and at is not None:
                data = self.included(str(reference), at, (*chain, real)).data
                given.append(_without(data, (*OWN, *NAMES)))

        def disagree(keys: Keys, first: Given, second: Given) -> StudyError:
            message = f"{'.'.join(keys)} is also given at {first[1]}"
            hint = f"say in {name} which one holds"
            for one, other in ((first, second), (second, first)):
                if one[0] is None:
                    message = f"{'.'.join(keys)} is removed at {one[1]}, and given here"
                    hint = f"to leave it out, write null for it in {name}"
                    return StudyError("include-conflict", message, other[1], hint)
            return StudyError("include-conflict", message, second[1], hint)

        join = _Join(disagree)
        composed = _Composed(join.over(given, own, STUDY, ()), join.empty)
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


def _choices(shape: Shape, entries: Iterable[Raw]) -> set[object]:
    """What ``entries`` say they are (their class, their file, or for a sample its kind of source):
    nothing if none says so."""
    keys = shape.choice if isinstance(shape, Section) else ()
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
                result.put(key, self._agreed(keys, said, inner), said[-1][1])
        return result

    def _agreed(self, keys: Keys, said: list[Given], shape: Shape | None) -> Raw:
        if maps := _alike(said, shape):
            return self.over(maps, Map(), cast(Shape, shape), keys)
        self._check(keys, said)
        return said[-1][0]

    def _check(self, keys: Keys, said: list[Given]) -> None:
        for each in said[1:]:
            if not _same(said[0][0], each[0]):
                raise self.disagree(keys, said[0], each)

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
            maps, kind = _alike(said, shape), _choices(shape, [new])
            if maps and (not kind or _choices(shape, maps) <= kind):
                return self.over(maps, new, shape, keys)
            if not kind:  # an option more does not say which of the entries it belongs to
                self._check(keys, said)
            before = [each for each in (*(old for old, _ in said), *gone) if isinstance(each, Map)]
            new = self.over((), new, shape, keys, before)
        elif new is None:
            if gone or any(old is not None for old, _ in said):
                self.taken.add(at)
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


def _sample_option(keys: Keys) -> bool:
    """Whether ``keys`` lead to an option of one sample, where ``null`` also removes the option
    given for all samples."""
    return len(keys) == 5 and keys[0] == "samples" and keys[2] in FIXED and keys[3] == "with"


def _unmarked(data: Map, path: Keys = ()) -> Map:
    """``data`` without the marks of what it removed; an option that one sample does without stays
    marked."""
    result = Map()
    for key, value in data.items():
        keys, at = (*path, key), data.places[key]
        if isinstance(value, Map):
            result.put(key, _unmarked(value, keys), at)
        elif value is not None or _sample_option(keys):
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


_ASK = "to ask another question, include: the file instead of naming it as the problem"


def _under(problem: Map, own: _Composed, name: str) -> Map:
    """What the study ``name`` adds to ``problem``, joined with it; raises for what it changes."""
    study = _without(own.data, NAMES)
    for key in FIXED:
        if study.get(key) is not None:
            at = study.places[key]
            if at.file != name:
                message = f"{at} says {key}, which is fixed by the problem"
                hint = f"leave {at.file} out of include:"
                raise StudyError("problem-fixed", message, own.data.places["include"], hint)
            given = (
                f", at {problem.places[key]}" if key in problem else ", which leaves it as it is"
            )
            raise StudyError("problem-fixed", f"{key} is fixed by the problem{given}", at, _ASK)
    for ours, theirs in (("scan", "optimize"), ("optimize", "scan")):
        if study.get(ours) is not None and theirs in problem:
            raise _fixed((theirs,), problem.places[theirs], study.places[ours])
    for section in ("samples", "parameters", "measurements"):
        added, fixed = study.get(section), problem.get(section)
        if isinstance(added, Map) and isinstance(fixed, Map):
            for entry in added:
                if entry in fixed and not _same(added[entry], fixed[entry]):
                    raise _fixed((section, entry), fixed.places[entry], added.places[entry])
    for keys, at in own.empty:
        found: Raw = problem
        place = at
        for key in keys:
            if not isinstance(found, Map) or key not in found:
                raise nothing_to_remove(".".join(keys), at)
            place, found = found.places[key], found[key]
        raise _fixed(keys, place, at)
    join = _Join(lambda keys, first, second: _fixed(keys, first[1], second[1]))
    return join.over((problem, study), Map(), STUDY, ())


def _fixed(keys: Keys, given: Place, at: Place) -> StudyError:
    message = f"{'.'.join(keys)} is fixed by the problem, at {given}"
    return StudyError("problem-fixed", message, at, _ASK)
