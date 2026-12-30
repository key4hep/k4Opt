"""A study file joined with the files it includes and the problem it names.

A file wins over what it includes, key by key; what it replaced is kept for people to see. Two
included files that say different things are an error until the file that includes them decides.
A problem is joined in the same way, except that what it says holds.

While files are joined, ``None`` marks a key that ``null`` removed.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from k4opt.errors import ConfigError
from k4opt.study.errors import Place, StudyError
from k4opt.study.reading import List, Map, Raw, read
from k4opt.study.schema import OWN, STUDY, Entries, Section, Shape
from k4opt.study.schema import read as read_keys
from k4opt.workspace import check_belongs, check_reference, find_root

VERSION = 1
FIXED = ("geometry", "simulation", "reconstruction")
"""What a study with a problem does not write: the problem's author says it, or nobody."""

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
    root = find_root(study)
    name = os.path.relpath(os.path.realpath(study), os.path.realpath(root))
    files = _Files(root)
    own = files.composed(name, Path(study).expanduser(), (), None)
    data, problem = Map(), None
    for key, value in own.data.items():
        if key not in ("include", "problem"):
            data.put(key, value, own.data.places[key])
    if (reference := own.data.get("problem")) is not None:
        at = own.data.places["problem"]
        problem = files.included(str(reference), at, (os.path.realpath(study),)).data
        data = _under(problem, own, data)
    elif own.empty:
        path, at = own.empty[0]
        raise _nothing_to_remove(path, at)
    replaced = tuple(files.replaced)
    data = _cleaned(data, {each.path for each in replaced if each.new is None})
    return Document(name, root, read_keys(data, whole=True), replaced, problem)


type Differs = Callable[[Keys, Raw, Place, Raw, Place], None]
"""Called with a path and what two files say there: the first, its place, the second, its place."""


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
            raise _nothing_to_remove(*composed.empty[0])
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

        base, open_ = Map(), dict[Keys, Replaced]()

        def disagree(keys: Keys, old: Raw, old_at: Place, new: Raw, new_at: Place) -> None:
            open_[keys] = Replaced(".".join(keys), old, old_at, new, new_at)

        includes = own.get("include")
        places = includes.places if isinstance(includes, List) else [own.places.get("include")]
        for reference, at in zip(
            includes if isinstance(includes, List) else [includes], places, strict=True
        ):
            if reference is None or at is None:
                continue
            other = Map()
            data = self.included(str(reference), at, (*chain, real)).data
            for key, value in data.items():
                if key not in (*OWN, "include", "k4opt"):
                    other.put(key, value, data.places[key])
            base = _join(base, other, STUDY, (), disagree)

        composed = _Composed(Map())
        composed.data = _Own(open_, self.replaced, composed.empty).over(base, own, STUDY, ())
        for conflict in open_.values():
            message = f"{conflict.path} is also given at {conflict.old_place}"
            hint = f"say in {name} which one holds"
            raise StudyError("include-conflict", message, conflict.new_place, hint)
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
    return read_keys(raw)


def _joins(shape: Shape | None) -> bool:
    return isinstance(shape, Section | Entries)


def _choice(shape: Shape, entry: Map) -> object:
    """What ``entry`` says it is (its class, its file, or for a sample its kind of source), if it
    says so."""
    keys = shape.choice if isinstance(shape, Section) else ()
    given = [key for key in keys if entry.get(key) is not None]
    if not given:
        return None
    return entry[given[0]] if len(keys) == 1 else given[0]


def _same(a: Raw, b: Raw) -> bool:
    """Whether both are written alike: ``1`` is not ``true``, which Python takes for equal."""
    if isinstance(a, Map) and isinstance(b, Map):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, List) and isinstance(b, List):
        return len(a) == len(b) and all(map(_same, a, b))
    return type(a) is type(b) and a == b


def _join(first: Map, second: Map, shape: Shape, path: Keys, differs: Differs) -> Map:
    """Both, neither of which wins: ``differs`` hears of all they do not agree on."""
    result = Map()
    for key, value in first.items():
        result.put(key, value, first.places[key])
    for key, new in second.items():
        keys, at, inner = (*path, key), second.places[key], shape.inner(key)
        if key not in first:
            result.put(key, new, at)
            continue
        old, old_at = first[key], first.places[key]
        if isinstance(old, Map) and isinstance(new, Map) and inner is not None and _joins(inner):
            said = _choice(inner, old), _choice(inner, new)
            if None in said or said[0] == said[1]:
                result.put(key, _join(old, new, inner, keys, differs), at)
                continue
        if not _same(old, new):
            differs(keys, old, old_at, new, at)
        result.put(key, new, at)
    return result


@dataclass
class _Own:
    """What a file says itself, over what it includes. ``open``: what its included files do not
    agree on; what it decides is taken from there."""

    open: dict[Keys, Replaced]
    replaced: list[Replaced]
    empty: list[tuple[Keys, Place]]

    def over(self, base: Map, own: Map, shape: Shape, path: Keys) -> Map:
        result = Map()
        for key, value in base.items():
            result.put(key, value, base.places[key])
        for key, new in own.items():
            keys, at, inner = (*path, key), own.places[key], shape.inner(key)
            old = base.get(key)
            value = new
            if isinstance(new, Map) and inner is not None and _joins(inner):
                chosen = _choice(inner, new)
                if isinstance(old, Map) and (
                    chosen is None
                    or (keys not in self.open and _choice(inner, old) in (None, chosen))
                ):
                    result.put(key, self.over(old, new, inner, keys), at)
                    continue
                value = self.over(Map(), new, inner, keys)
            elif new is None and old is None and not _sample_option(keys):
                self.empty.append((keys, at))
            self._decided(keys, value, at)
            if old is not None and not _same(old, value):
                self.replaced.append(Replaced(".".join(keys), old, base.places[key], value, at))
            result.put(key, value, at)
        return result

    def _decided(self, keys: Keys, value: Raw, at: Place) -> None:
        for path in [each for each in self.open if each[: len(keys)] == keys]:
            conflict = self.open.pop(path)
            if path == keys and not _same(conflict.old, value) and conflict.old is not None:
                self.replaced.append(
                    Replaced(conflict.path, conflict.old, conflict.old_place, value, at)
                )


def _sample_option(keys: Keys) -> bool:
    """Whether ``keys`` lead to an option of one sample, where ``null`` also removes the option
    given for all samples."""
    return len(keys) == 5 and keys[0] == "samples" and keys[2] in FIXED and keys[3] == "with"


def _nothing_to_remove(keys: Keys, at: Place) -> StudyError:
    message = f"{'.'.join(keys)}: null removes something, and there is nothing to remove"
    return StudyError("removal-empty", message, at, "leave out the key, or give it a value")


def _cleaned(data: Map, removed: set[str], path: Keys = (), top: Map | None = None) -> Map:
    """``data`` without the marks of removed keys, except where a sample does without an option
    that is given for all samples."""
    top = data if top is None else top
    result = Map()
    for key, value in data.items():
        keys, at = (*path, key), data.places[key]
        if isinstance(value, Map):
            result.put(key, _cleaned(value, removed, keys, top), at)
        elif value is not None:
            result.put(key, value, at)
        elif _sample_option(keys):
            section = top.get(keys[2])
            options = section.get("with") if isinstance(section, Map) else None
            if isinstance(options, Map) and options.get(key) is not None:
                result.put(key, None, at)
            elif ".".join(keys) not in removed:
                raise _nothing_to_remove(keys, at)
    return result


_ASK = "to ask another question, include: the file instead of naming it as the problem"


def _under(problem: Map, own: _Composed, study: Map) -> Map:
    """What ``study`` adds to ``problem``, joined with it; raises for what it changes. ``own`` is
    the study's file as composed, with what it could not remove."""
    for key in FIXED:
        if key in study:
            given = (
                f", at {problem.places[key]}" if key in problem else ", which leaves it as it is"
            )
            message = f"{key} is fixed by the problem{given}"
            raise StudyError("problem-fixed", message, study.places[key], _ASK)
    for section in ("samples", "parameters", "measurements"):
        ours, theirs = study.get(section), problem.get(section)
        if isinstance(ours, Map) and isinstance(theirs, Map):
            for name in ours:
                if name in theirs:
                    raise _fixed((section, name), theirs.places[name], ours.places[name])
    for keys, at in own.empty:
        found: Raw = problem
        place = at
        for key in keys:
            if not isinstance(found, Map) or key not in found:
                raise _nothing_to_remove(keys, at)
            place, found = found.places[key], found[key]
        raise _fixed(keys, place, at)

    def differs(keys: Keys, old: Raw, old_at: Place, new: Raw, new_at: Place) -> None:
        raise _fixed(keys, old_at, new_at)

    base = Map()
    for key, value in problem.items():
        if key not in (*OWN, "include"):
            base.put(key, value, problem.places[key])
    return _join(base, study, STUDY, (), differs)


def _fixed(keys: Keys, given: Place, at: Place) -> StudyError:
    message = f"{'.'.join(keys)} is fixed by the problem, at {given}"
    return StudyError("problem-fixed", message, at, _ASK)
