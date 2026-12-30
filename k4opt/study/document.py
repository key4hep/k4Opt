"""A study file joined with the files it includes and the problem it names.

A file wins over what it includes, key by key; what it replaced is kept for people to see. Two
included files that say different things are an error until the file that includes them decides.
A problem is joined in the same way, except that what it says holds.

While files are joined, ``None`` marks a key that ``null`` removed.
"""

from __future__ import annotations

import os
from collections.abc import Container, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from k4opt.errors import ConfigError
from k4opt.study.errors import Place, StudyError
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
    path = Path(study).expanduser()
    root = find_root(path)
    name = os.path.relpath(os.path.realpath(path), os.path.realpath(root))
    files = _Files(root)
    own = files.composed(name, path, (), None)
    data, problem = _unmarked(_without(own.data, NAMES)), None
    if (reference := own.data.get("problem")) is not None:
        at = own.data.places["problem"]
        shared = files.included(str(reference), at, (os.path.realpath(path),))
        problem = _unmarked(_without(shared.data, NAMES))
        data = _under(_without(problem, OWN), own.empty, data)
    elif own.empty:
        raise nothing_to_remove(".".join(own.empty[0][0]), own.empty[0][1])
    removed = {each.path for each in files.replaced if each.new is None}
    whole = read_keys(_options(data, removed), Place(name, 1, 1), whole=True)
    if problem is not None:
        problem = _options(problem, removed)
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

        base, open_ = Map(), dict[Keys, list[Given]]()
        includes = own.get("include")
        places = includes.places if isinstance(includes, List) else [own.places.get("include")]
        for reference, at in zip(
            includes if isinstance(includes, List) else [includes], places, strict=True
        ):
            if reference is None or at is None:
                continue
            data = self.included(str(reference), at, (*chain, real)).data
            base = _join(base, _without(data, (*OWN, *NAMES)), STUDY, (), open_)

        composed = _Composed(Map())
        composed.data = _Own(open_, self.replaced, composed.empty).over(base, own, STUDY, ())
        for keys, given in open_.items():
            message = f"{'.'.join(keys)} is also given at {given[0][1]}"
            hint = f"say in {name} which one holds"
            raise StudyError("include-conflict", message, given[-1][1], hint)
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


def _choices(shape: Shape, entry: Map, path: Keys, open_: dict[Keys, list[Given]]) -> set[object]:
    """What ``entry`` says it is (its class, its file, or for a sample its kind of source): nothing
    if it does not say so, and more than one if included files do not agree on it."""
    keys = shape.choice if isinstance(shape, Section) else ()
    result = set[object]()
    for key in keys:
        said = [entry.get(key), *(value for value, _ in open_.get((*path, key), ()))]
        result |= {value if len(keys) == 1 else key for value in said if value is not None}
    return result


def _same(a: Raw, b: Raw) -> bool:
    """Whether both are written alike: ``1`` is not ``true``, which Python takes for equal."""
    if isinstance(a, Map) and isinstance(b, Map):
        return a.keys() == b.keys() and all(_same(a[key], b[key]) for key in a)
    if isinstance(a, List) and isinstance(b, List):
        return len(a) == len(b) and all(map(_same, a, b))
    return type(a) is type(b) and a == b


def _join(first: Map, second: Map, shape: Shape, path: Keys, open_: dict[Keys, list[Given]]) -> Map:
    """Both, neither of which wins: what they do not agree on is noted in ``open_``."""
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
            said = _choices(inner, old, keys, open_) | _choices(inner, new, keys, {})
            if len(said) <= 1:
                result.put(key, _join(old, new, inner, keys, open_), at)
                continue
        if not _same(old, new):
            open_.setdefault(keys, [(old, old_at)]).append((new, at))
        result.put(key, new, at)
    return result


@dataclass
class _Own:
    """What a file says itself, over what it includes. ``open``: what its included files do not
    agree on; what it decides is taken from there."""

    open: dict[Keys, list[Given]]
    replaced: list[Replaced]
    empty: list[tuple[Keys, Place]]

    def over(self, base: Map, own: Map, shape: Shape, path: Keys, gone: Sequence[Map] = ()) -> Map:
        """``own`` over ``base``. ``gone``: what was there and is replaced as a whole, so that
        ``null`` for a part of it removes something."""
        result = Map()
        for key, value in base.items():
            result.put(key, value, base.places[key])
        for key, new in own.items():
            keys, at, inner = (*path, key), own.places[key], shape.inner(key)
            given = self.open.get(keys) or ([(base[key], base.places[key])] if key in base else [])
            before = [*(value for value, _ in given), *(each.get(key) for each in gone)]
            value = new
            if isinstance(new, Map) and inner is not None and _joins(inner):
                maps = [each for each in before if isinstance(each, Map)]
                if self._goes_on(keys, base.get(key), new, inner):
                    old = base.get(key)
                    old = old if isinstance(old, Map) else Map()
                    result.put(key, self.over(old, new, inner, keys, maps), at)
                    continue
                value = self.over(Map(), new, inner, keys, maps)
            elif new is None and before.count(None) == len(before) and not _sample_option(keys):
                self.empty.append((keys, at))
            for old, old_at in given:
                if old is not None and not _same(old, value):
                    self.replaced.append(Replaced(".".join(keys), old, old_at, value, at))
            for decided in [each for each in self.open if each[: len(keys)] == keys]:
                del self.open[decided]
            result.put(key, value, at)
        return result

    def _goes_on(self, keys: Keys, old: Raw, new: Map, shape: Shape) -> bool:
        """Whether ``new`` changes the entry ``old``, rather than being another one."""
        says = _choices(shape, new, keys, {})
        if keys in self.open:  # an option more does not say which of the entries it belongs to
            return not says and isinstance(shape, Section) and bool(shape.choice)
        return isinstance(old, Map) and (not says or _choices(shape, old, keys, self.open) <= says)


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


def _options(data: Map, removed: set[str]) -> Map:
    """``data``, where only a sample's option that is given for all samples can be ``None``."""

    def walk(part: Map, path: Keys) -> Map:
        result = Map()
        for key, value in part.items():
            keys, at = (*path, key), part.places[key]
            if isinstance(value, Map):
                result.put(key, walk(value, keys), at)
            elif value is not None or given(keys):
                result.put(key, value, at)
            elif ".".join(keys) not in removed:
                raise nothing_to_remove(".".join(keys), at)
        return result

    def given(keys: Keys) -> bool:
        section = data.get(keys[2])
        options = section.get("with") if isinstance(section, Map) else None
        return isinstance(options, Map) and keys[4] in options

    return walk(data, ())


_ASK = "to ask another question, include: the file instead of naming it as the problem"


def _under(problem: Map, empty: list[tuple[Keys, Place]], study: Map) -> Map:
    """What ``study`` adds to ``problem``, joined with it; raises for what it changes. ``empty`` is
    what the study's file could not remove from what it includes."""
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
                if name in theirs and not _same(ours[name], theirs[name]):
                    raise _fixed((section, name), theirs.places[name], ours.places[name])
    for keys, at in empty:
        found: Raw = problem
        place = at
        for key in keys:
            if not isinstance(found, Map) or key not in found:
                raise nothing_to_remove(".".join(keys), at)
            place, found = found.places[key], found[key]
        raise _fixed(keys, place, at)
    open_ = dict[Keys, list[Given]]()
    joined = _join(problem, study, STUDY, (), open_)
    for keys, given_ in open_.items():
        raise _fixed(keys, given_[0][1], given_[-1][1])
    return joined


def _fixed(keys: Keys, given: Place, at: Place) -> StudyError:
    message = f"{'.'.join(keys)} is fixed by the problem, at {given}"
    return StudyError("problem-fixed", message, at, _ASK)
