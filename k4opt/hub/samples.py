"""The samples of k4OptHub: what its problems simulate or read, each once however many problems have
it, whether they write it themselves or include it."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any

import yaml

from k4opt.hub.checkout import Entry
from k4opt.problem import (
    ProblemSpec,
    Sample,
    StageDestination,
    default_executor,
    events_of,
    settings_of,
)
from k4opt.problem.statistics import from_files

_PARTICLES = {
    "gamma": "photons", "e-": "electrons", "e+": "positrons", "mu-": "muons", "mu+": "antimuons",
    "pi0": "neutral pions", "pi-": "negative pions", "pi+": "positive pions",
    "kaon0L": "long-lived neutral kaons", "proton": "protons", "neutron": "neutrons",
}  # fmt: skip


def samples_of(spec: ProblemSpec) -> tuple[list[Entry], list[Entry]]:
    """The entries of what the problem ``spec`` writes under each name of its ``samples``, and its
    use of each: the name, the samples it stands for (several if it scans the gun) and the physics
    list."""
    scanned = {name for points in spec.scans.values() for name in points}
    written = {name: (name,) for name in spec.samples if name not in scanned} | dict(spec.scans)
    entries, uses = [], []
    for name, points in sorted(written.items(), key=lambda each: [*spec.samples].index(each[1][0])):
        varied = [
            target.option
            for parameter in spec.parameters
            for target in parameter.targets
            if isinstance(target, StageDestination)
            and target.stage == "generation"
            and points[0] in target.samples
        ]
        entry = _entry(name, [spec.samples[point] for point in points], varied)
        simulation = spec.samples[points[0]].stages.get("simulation")
        physics = simulation and simulation.options.get("physics.list")
        entries.append(entry)
        uses.append(
            {"key": entry["key"], "name": name, "samples": list(points), "physics": physics}
        )
    return entries, uses


def _entry(name: str, points: list[Sample], varied: list[str]) -> Entry:
    """The entry of the samples ``points``, whose settings ``varied`` a parameter sets."""
    shown = [_photons(point) for point in points] if _only_photons(points) else points
    fired = [*sorted(json.dumps(events_of(point), sort_keys=True) for point in shown), *varied]
    unset: list[Entry] = [{"name": n, "unit": None, "values": []} for n in varied]
    settings = _settings(shown) + unset
    return {
        # follows from what is fired, so that a link holds until that changes
        "key": f"samples/{hashlib.sha256(json.dumps(fired).encode()).hexdigest()[:10]}",
        "title": _title(name, points, settings),
        "about": _about(settings),
        "particles": next((s["values"] for s in settings if s["name"] == "particle"), []),
        "settings": settings,
        # as the problem writes the gun: its seeds follow from that
        "yaml": _yaml(name, points, _settings(points) + unset),
    }


def _only_photons(points: list[Sample]) -> bool:
    guns = [point.stages.get("generation") for point in points]
    return all(gun is not None and gun.options.get("particle") == "gamma" for gun in guns)


def _photons(sample: Sample) -> Sample:
    """``sample`` with the ``momentum`` of its photons called their ``energy``, which it is."""
    generation = sample.stages["generation"]
    gun = {"energy" if k == "momentum" else k: v for k, v in generation.options.items()}
    return replace(sample, stages={**sample.stages, "generation": replace(generation, options=gun)})


def _settings(points: list[Sample]) -> list[Entry]:
    """What the gun fires, or the files that hold the events: each setting with its ``values``, more
    than one if the samples differ in it, none if a parameter of the problem sets it."""
    if not isinstance(files := events_of(points[0]), dict):
        return [
            {"name": "file", "unit": None, "values": [files] if isinstance(files, str) else files}
        ]
    guns = [settings_of(point.stages["generation"].options) for point in points]
    found = []
    for name, (_, unit) in guns[0].items():
        values = [gun[name][0] for gun in guns]
        distinct = [value for i, value in enumerate(values) if value not in values[:i]]
        found.append({"name": name, "unit": unit, "values": distinct})
    direction = points[0].stages["generation"].options.get("direction")
    if isinstance(direction, Mapping):
        drawn = direction["distribution"]
        found.append({"name": "distribution", "unit": None, "values": [drawn]})
    return found


# ------------------------------------------------------------------------------------------- texts


def _title(name: str, points: list[Sample], settings: list[Entry]) -> str:
    """``Photons, 1–150 GeV``; what its author calls it for events of a file."""
    given = {setting["name"]: setting for setting in settings if setting["values"]}
    if "particle" not in given:
        return points[0].title or name
    words = [_PARTICLES.get(particle, particle) for particle in given["particle"]["values"]]
    if len(words) > 4:
        words = [*words[:3], f"{len(words) - 3} more"]
    text = " and ".join(filter(None, [", ".join(words[:-1]), words[-1]]))
    fired = given.get("energy") or given.get("momentum")
    return text[:1].upper() + text[1:] + (f", {_span(fired)}" if fired else "")


def _about(settings: list[Entry]) -> str:
    """What varies, then what is the same for all, without what the title says:
    ``8 energies, θ 85–95°``."""
    varying, fixed = [], []
    for setting in settings:
        name, values = setting["name"], setting["values"]
        if not values:
            varying.append(f"{name} set by a parameter")
        elif name == "file":
            more = [f"{len(values) - 1} more"] if len(values) > 1 else []
            fixed.append(" and ".join([values[0], *more]))
        elif len(values) > 1:
            many = {"energy": "energies", "momentum": "momenta", "vertex": "vertices"}
            symbol = {"theta": "θ ", "phi": "φ "}.get(name)
            if symbol is None:
                varying.append(f"{len(values)} {many.get(name, f'{name}s')}")
            elif len(values) <= 4:
                varying.append(symbol + ", ".join(_shown(v, setting["unit"]) for v in values))
            else:
                varying.append(f"{len(values)} {symbol}ranges")
        elif name == "theta" or (name == "phi" and values[0][1] - values[0][0] < _turn(setting)):
            fixed.append(f"{'θ' if name == 'theta' else 'φ'} {_shown(values[0], setting['unit'])}")
        elif name == "vertex" and any(values[0]):
            fixed.append(f"vertex {_shown(values[0], setting['unit'])}")
        elif name == "distribution" and values[0] != "uniform":
            fixed.append(f"drawn by {values[0]}")
    return ", ".join([*varying, *fixed])


def _turn(setting: Entry) -> float:
    return 360 if setting["unit"] == "deg" else 6.28


def _span(setting: Entry) -> str:
    low, high = min(setting["values"]), max(setting["values"])
    return f"{_number(low)}{f'–{_number(high)}' if high != low else ''} {setting['unit']}"


def _number(value: float) -> str:
    return str(int(value) if float(value).is_integer() else value)


def _shown(value: Any, unit: str | None) -> str:
    """``85–95°``, ``90°``, ``(0, 0, 100) mm``."""
    ends = [_number(each) for each in value]
    text = "–".join(dict.fromkeys(ends)) if len(ends) == 2 else f"({', '.join(ends)})"
    return f"{text}°" if unit == "deg" else f"{text} {unit}"


# -------------------------------------------------------------------------------------------- yaml


def _yaml(name: str, points: list[Sample], settings: list[Entry]) -> str:
    """The sample as a problem may write it, the values of a scan in lists, without a
    reconstruction that runs: that is the detector's."""
    data: dict[str, Any] = points[0].to_dict()
    if from_files(points[0]) != "reconstruction":
        data.pop("reconstruction", None)
    if len(points) > 1 or name != points[0].name:
        data.pop("title", None)  # that of one point
        gun = data["generation"]
        for setting in settings:
            key, values = setting["name"], setting["values"]
            if len(values) < 2:
                continue
            if key in ("theta", "phi"):
                gun["direction"][key] = {"values": values}
            elif setting["unit"] is None:
                gun[key] = {"values": values}
            else:
                gun[key] = {"values": values, "unit": setting["unit"]}
    lines = ["samples:", f"  {_flow(name)}:"]
    for key, value in data.items():
        if not isinstance(value, Mapping) or key == "properties":
            lines.append(f"    {key}: {_flow(value)}")
            continue
        given = {k: v for k, v in value.items() if (k, v) != ("executor", default_executor(key))}
        lines.append(f"    {key}:{'' if given else ' {}'}")
        lines += (f"      {k}: {_flow(v)}" for k, v in given.items())
        if key == "generation":
            unset = (setting["name"] for setting in settings if not setting["values"])
            lines += (f"      # {each}: set by a parameter of the problem" for each in unset)
    return "\n".join(lines) + "\n"


def _flow(value: Any) -> str:
    text = yaml.safe_dump(
        value, default_flow_style=True, sort_keys=False, width=10**6, allow_unicode=True
    )
    return text.removesuffix("...\n").strip()


def once(entries: Iterable[tuple[str | None, Entry]]) -> list[Entry]:
    """Each of ``entries``, as the first problem writes it, added on the day the first problem with
    it was."""
    found: dict[str, Entry] = {}
    for day, entry in entries:
        known = found.setdefault(entry["key"], entry | {"added": day})
        known["added"] = min(filter(None, (known["added"], day)), default=None)
    return list(found.values())
