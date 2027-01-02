"""Every example class says the same in all places: what its constructor takes, what a study may
write under ``with:`` and what ``k4opt describe`` says all come from its one declaration. The schema
of a study knows no classes: it checks only the shape of ``with:``."""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping
from importlib import util
from pathlib import Path
from typing import Any, cast

import pytest

from k4opt.measurement import Configured, Measurement, describe
from k4opt.plan import settings_of
from k4opt.strategy import Strategy
from k4opt.study import StudyError
from k4opt.study.errors import Place
from k4opt.study.reading import Map

REPO = Path(__file__).resolve().parents[3]
FILES = [
    *sorted((REPO / "tests/unit/study/workspace/measurements").glob("*.py")),
    *sorted((REPO / "tests/unit/study/workspace/strategies").glob("*.py")),
    *sorted((REPO / "examples/workspace/measurements").glob("*.py")),
    *sorted((REPO / "examples/workspace/strategies").glob("*.py")),
]
GUIDES = sorted((REPO / "docs/guides").glob("*.md"))
FENCE = re.compile(r"^```python\n(?P<body>.*?)^```", re.M | re.S)
PLACE = Place("study.yaml", 1, 1)
UNKNOWN = "not_declared_anywhere"


def classes_of(name: str, code: str, where: Path) -> list[type[Configured]]:
    spec = util.spec_from_loader(name, loader=None)
    assert spec is not None
    module = util.module_from_spec(spec)
    sys.path.insert(0, str(where.parent))  # a class may import the files beside it
    sys.modules[name] = module
    try:
        exec(compile(code, str(where), "exec"), vars(module))
    finally:
        sys.path.remove(str(where.parent))
    return [
        each
        for each in vars(module).values()
        if isinstance(each, type)
        and issubclass(each, Measurement | Strategy)
        and each.__module__ == name
    ]


def examples() -> list[Any]:
    sources = [
        (f"closure_{path.parent.parent.parent.name}_{path.stem}", path.read_text(), path)
        for path in FILES
    ] + [
        (f"closure_{page.stem.replace('-', '_')}_{number}", match["body"], page)
        for page in GUIDES
        for number, match in enumerate(FENCE.finditer(page.read_text()))
        if "(Measurement)" in match["body"]
    ]
    return [
        pytest.param(cls, id=f"{where.relative_to(REPO)}:{cls.__name__}")
        for name, code, where in sources
        for cls in classes_of(name, code, where)
    ]


EXAMPLES = examples()


def test_every_example_class_is_found() -> None:
    names = {each.id.rpartition(":")[2] for each in EXAMPLES}
    assert {"PhotonShower", "Compass", "Linearity", "BarrelChannels", "Significance"} <= names


def described(cls: type[Configured]) -> tuple[list[str], list[str]]:
    """What ``describe`` says a study gives under ``with:``, in order, and which of it is
    needed."""
    found = describe(cls)
    taken: list[str] = []
    needed: list[str] = []
    for kind in ("inputs", "collections", "settings"):
        entries = cast(Mapping[str, Mapping[str, object]], found.get(kind, {}))
        for name, entry in entries.items():
            taken.append(name)
            if kind == "inputs" or "default" not in entry:
                needed.append(name)
    return taken, needed


def listed(message: str) -> list[str]:
    """The names a message lists after ``known:``."""
    return message.rpartition("known: ")[2].split(", ") if "known: " in message else []


def made(cls: type[Configured], **given: Any) -> Any:
    if issubclass(cls, Strategy):
        return cls({}, **given)
    return cls(**given)


@pytest.mark.parametrize("cls", EXAMPLES)
def test_the_constructor_takes_what_describe_says(cls: type[Configured]) -> None:
    taken, needed = described(cls)
    geometry = list(cls.k4opt.geometry)  # the constructor takes the detector, a study gives it
    with pytest.raises(TypeError) as unknown:
        made(cls, **{UNKNOWN: 1})
    assert sorted(listed(str(unknown.value))) == sorted(taken + geometry)
    if needed:
        with pytest.raises(TypeError, match=rf"{cls.__name__} needs {needed[0]}$"):
            made(cls)


@pytest.mark.parametrize("cls", EXAMPLES)
def test_with_takes_what_describe_says(cls: type[Configured]) -> None:
    taken, needed = described(cls)
    given = Map()
    given.put(UNKNOWN, 1, PLACE)
    with pytest.raises(StudyError) as unknown:
        settings_of("m", cls.k4opt, given, PLACE, None, REPO)
    assert unknown.value.code == "key-unknown" and unknown.value.hint is not None
    assert sorted(listed(unknown.value.hint)) == sorted(taken)
    # inputs are matched with the samples later: settings and collections are asked for here
    asked = [name for name in needed if name not in cls.k4opt.inputs]
    settings = [name for name in asked if name in cls.k4opt.settings]
    if asked:
        with pytest.raises(StudyError) as missing:
            settings_of("m", cls.k4opt, Map(), PLACE, None, REPO)
        assert missing.value.code == "key-missing"
        assert missing.value.message.startswith(f"m needs {(settings or asked)[0]}")
    else:
        settings_of("m", cls.k4opt, Map(), PLACE, None, REPO)
