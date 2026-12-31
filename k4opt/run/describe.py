"""What a class of measurements takes and returns, and what a file offers to a study that includes
it, as text for people."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from typing import Any

from k4opt.study import load
from k4opt.study.reading import Map
from k4opt.study.schema import shown

type _Row = tuple[str, str, str]
"""A name, what it is, and what is said of it."""


def described(found: Mapping[str, Any]) -> str:
    """What :func:`~k4opt.measurement.describe` found, as text."""
    parts = [found["name"] + (f"\n{found['text']}" if "text" in found else "")]
    if found.get("reads_geometry"):
        parts.append("Reads the description of the detector")
    parts += [
        _part("Inputs", _inputs(found.get("inputs", {}))),
        _part(
            "Collections",
            (
                (name, each["type"], f"default {each['default']}" if "default" in each else "")
                for name, each in found.get("collections", {}).items()
            ),
        ),
        _part("Settings", _settings(found.get("settings", {}))),
        _part(
            "Metrics",
            (
                (name, _along(each, f"[{each['unit']}]"), each.get("text", ""))
                for name, each in found.get("metrics", {}).items()
            ),
        ),
        _part(
            "Files",
            ((name, "", each.get("text", "")) for name, each in found.get("artifacts", {}).items()),
        ),
    ]
    return "\n\n".join(filter(None, parts)) + "\n"


def _part(title: str, rows: Iterable[_Row]) -> str:
    rows = list(rows)
    if not rows:
        return ""
    widths = [max(len(row[i]) for row in rows) for i in range(2)]
    lines = (f"  {a.ljust(widths[0])}  {b.ljust(widths[1])}  {c}".rstrip() for a, b, c in rows)
    return "\n".join((title, *lines))


def _along(each: Mapping[str, Any], text: str) -> str:
    return f"{text}, a curve along {each['along']}" if "along" in each else text


def _inputs(inputs: Mapping[str, Any]) -> Iterator[_Row]:
    for name, each in inputs.items():
        what = "results" if each["reads"] == "results" else f"events of the {each['reads']}"
        if "along" in each:
            what += f", all values of {each['along']} together"
        said = ["measured for each of its points" if each.get("leads") else "goes with the first"]
        if "min_points" in each:
            said.append(f"at least {each['min_points']} points")
        if "min_events" in each:
            said.append(f"at least {each['min_events']} events")
        yield name, what, "; ".join(said if len(inputs) > 1 else said[1:])


def _settings(settings: Mapping[str, Any]) -> Iterator[_Row]:
    for name, each in settings.items():
        what = each["type"] + (f" in {each['unit']}" if each.get("unit", "1") != "1" else "")
        if "choices" in each:
            what += f", one of {', '.join(map(_text, each['choices']))}"
        keys = ("default", "min", "max", "above", "below")
        said = [f"{key} {_text(each[key])}" for key in keys if key in each]
        if each.get("optional"):
            said.insert(0, "may be left out")
        elif "default" not in each:
            said.insert(0, "needed")
        text = each.get("text", "")
        yield name, ", ".join((what, *said)), text


def _text(value: object) -> str:
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, list | tuple):
        return f"[{', '.join(map(_text, value))}]"
    return str(value) or '""'


# --- a file that studies include ------------------------------------------------------------------

_OFFERED = ("title", "description", "geometry", "samples", "parameters", "measurements")


def offered(path: str) -> dict[str, Any]:
    """What the YAML file ``path``, with all that it includes, gives a study."""
    document = load(path, whole=False)
    found = {key: document.data[key] for key in _OFFERED if key in document.data}
    return {"file": document.name, **found}


def offers(found: Mapping[str, Any]) -> str:
    """What :func:`offered` found, as text."""
    head = "\n".join(str(found[key]) for key in ("file", "title", "description") if key in found)
    geometry = found.get("geometry", {})
    parts = [
        head,
        _part("Detector", ((str(geometry["use"]), "", ""),) if "use" in geometry else ()),
        _part("Samples", (_offer(name, each) for name, each in found.get("samples", {}).items())),
        _part(
            "Parameters", (_offer(name, each) for name, each in found.get("parameters", {}).items())
        ),
        _part(
            "Measurements",
            (
                (name, str(each.get("use", "")), str(each.get("title", "")))
                for name, each in found.get("measurements", {}).items()
            ),
        ),
    ]
    return "\n\n".join(filter(None, parts)) + "\n"


def _offer(name: str, each: Map) -> _Row:
    said = (f"{key}: {shown(value)}" for key, value in each.items() if key not in _FOR_PEOPLE)
    return name, str(each.get("title") or each.get("description") or ""), ", ".join(said)


_FOR_PEOPLE = ("title", "description")
