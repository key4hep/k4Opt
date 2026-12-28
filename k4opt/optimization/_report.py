"""Internal: one candidate of a study, as ``k4opt evaluate`` prints it: checked
(:func:`render_preview`, ``--dry-run``) or evaluated (:func:`render_outcome`)."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from k4opt.execution import RunOutcome
from k4opt.frozen import Json
from k4opt.optimization._evaluate import Preview
from k4opt.problem.models import FileDestination, GeometryDestination, StageDestination
from k4opt.problem.plan import Kind
from k4opt.record.write import peak_memory
from k4opt.terminal import printable, size


def _value(value: object, unit: object) -> str:
    """A parameter's value as the candidate gives it, with the parameter's unit."""
    return f"{value!r}" + (f" {unit}" if isinstance(unit, str) else "")


def _written(value: Json) -> str:
    """A value as a destination holds it: a quantity as ``70 keV``, a text as it is."""
    if isinstance(value, Mapping) and set(value) == {"value", "unit"}:
        return _value(value["value"], value["unit"])
    return value if isinstance(value, str) else repr(value)


def _candidate(values: Mapping[str, object], units: Mapping[str, object], out: TextIO) -> None:
    """``candidate:   name = value unit``, one line per parameter, in the problem's order."""
    for index, (name, value) in enumerate(values.items()):
        label = "candidate:" if index == 0 else ""
        print(f"{label:12} {name} = {_value(value, units.get(name))}", file=out)


def render_preview(preview: Preview, out: TextIO) -> None:
    """What each parameter of the candidate sets, below its value: each attribute of the geometry
    from its value now to the candidate's, each stage option in each sample, each value in a file
    of a stage in each sample from its value now to the candidate's, each evaluator setting in
    each entry of its binding (the samples the entry measures, or the candidate)."""
    spec, configuration = preview.spec, preview.configuration
    geometry = iter(zip(preview.targets, configuration.geometry, strict=True))
    lines = ["Candidate", ""]
    for parameter in spec.parameters:
        lines.append(f"{parameter.name} = {_value(preview.values[parameter.name], parameter.unit)}")
        for destination in parameter.targets:
            if isinstance(destination, GeometryDestination):
                target, text = next(geometry)
                lines.append(f"  geometry: {target.target} ({target.file})")
                lines.append(f"    {target.value} -> {text}")
            elif isinstance(destination, StageDestination):
                lines.append(f"  {destination.stage}: {destination.option}")
                for sample in destination.samples:
                    stage = configuration.samples[sample].stages[destination.stage]
                    lines.append(f"    {sample}: {_written(stage.options[destination.option])}")
            elif isinstance(destination, FileDestination):
                lines.append(f"  {destination.stage}: {destination.file}: {destination.xpath}")
                for sample in destination.samples:
                    stage = configuration.samples[sample].stages[destination.stage]
                    text = next(
                        edit.text
                        for edit in stage.edits
                        if (edit.file, edit.xpath) == (destination.file, destination.xpath)
                    )
                    now = next(
                        (
                            found.location.value
                            for found in preview.edits
                            if (found.parameter, found.sample, found.stage)
                            == (parameter.name, sample, destination.stage)
                            and found.location.xpath == destination.xpath
                            and found.location.file == destination.file
                        ),
                        None,
                    )
                    old = "" if now is None else f"{_written(now)} -> "
                    lines.append(f"    {sample}: {old}{_written(text)}")
            else:
                lines.append(f"  evaluator {destination.evaluator}: {destination.setting}")
                for entry in configuration.evaluators:
                    if entry.binding == destination.evaluator:
                        where = ", ".join(entry.samples) or "the candidate"
                        lines.append(
                            f"    {where}: {_written(entry.settings[destination.setting])}"
                        )
    if spec.geometry_values:
        lines += ["", "Written into the geometry of every candidate", ""]
        targets = dict(zip(spec.geometry_values, preview.set_targets, strict=True))
        groups = [(change.title, change.values) for change in spec.geometry_changes]
        for title, values in groups or [("geometry.set", spec.geometry_values)]:
            lines.append(printable(title))
            for reference, text in values.items():
                target = targets[reference]
                lines.append(f"  {target.target} ({target.file})")
                lines.append(f"    {target.value} -> {text}")
    lines += ["", "Statistics", ""]
    seed = "none" if preview.statistics.seed is None else str(preview.statistics.seed)
    lines.append(f"evaluation seed {seed}, replicate {preview.replicate}")
    for sample, made_of in configuration.samples.items():
        for name, stage in made_of.stages.items():
            if stage.file is not None:
                lines.append(f"  {sample}/{name}: the file {stage.file}, no seed")
            elif stage.events is not None or stage.seed is not None:
                made = [] if stage.events is None else [f"{stage.events} events"]
                made += [] if stage.first_event is None else [f"after {stage.first_event} others"]
                made += [] if stage.seed is None else [f"seed {stage.seed}"]
                lines.append(f"  {sample}/{name}: {', '.join(made)}")
    lines += [
        "",
        "Configuration validated: the candidate's values, the arguments of every stage it runs, "
        "and every evaluator's settings and check(). ddsim checks the names and values of its own "
        "options when it starts.",
        "No simulation executed; no evaluation output created.",
    ]
    print("\n".join(lines), file=out)


def render_outcome(outcome: RunOutcome, out: TextIO) -> None:
    """What ``k4opt evaluate`` prints of an evaluated candidate: its values, status, each
    evaluation and what it measured, the events read of each sample, what was supplied, its
    geometry, memory and where its summary and files are."""
    candidate = outcome.candidate
    evaluations = outcome.summary["evaluations"]  # of the candidate, with what their roles read
    assert isinstance(evaluations, Mapping)
    implementations = outcome.summary["implementations"]
    assert isinstance(implementations, Mapping)
    values, problem = outcome.summary["candidate"], outcome.summary["problem"]
    assert isinstance(values, Mapping)
    assert isinstance(problem, Mapping)
    parameters = problem["definition"]["parameters"]  # the problem as the record holds it
    _candidate(values, {name: p.get("unit") for name, p in parameters.items()}, out)
    statistics = outcome.summary["statistics"]
    assert isinstance(statistics, Mapping)
    print(
        f"statistics:  evaluation seed {statistics['seed']}, replicate "
        f"{outcome.summary['replicate']}",
        file=out,
    )
    print(f"status:      {candidate.status}", file=out)
    for task in candidate.plan.of(Kind.EVALUATOR):
        record = candidate.results[task.id].record
        assert record is not None  # every evaluation has one, a blocked one too
        result = record.result
        name = f"{record.evaluator_name} {record.evaluator_version}"
        if task.id.name != record.evaluator_name:
            name = f"{task.id.name} ({name})"
        if task.id.sample is not None:
            name = f"{name} on {task.id.sample}"
        print(f"evaluator:   {name}: {result.status}", file=out)
        if task.id.sample is None and (roles := evaluations[task.id.name]["roles"]):
            reads = "; ".join(f"{role} {', '.join(items)}" for role, items in roles.items())
            print(f"inputs:      {reads}", file=out)
        declared = implementations[task.id.name]["metrics"] or ()
        metrics = {entry["metric"] for entry in declared}
        for m in result.measurements:
            kind = "metric:" if m.metric in metrics else "diagnostic:"
            error = "" if m.uncertainty is None else f" ± {m.uncertainty:.6g}"
            unit = f" [{m.unit}]"
            print(f"{kind:<13}{m.metric} = {m.value:.6g}{error}{unit}", file=out)
    for sample, (read, requested) in outcome.events.items():
        print(f"events:      {sample}: {read} of {requested}", file=out)
    stages = candidate.plan.of(Kind.STAGE)
    for task in stages:
        if task.given == "supplied":
            given = candidate.results[task.id].provenance["provided"]
            print(f"supplied:    {task.id.label} from {given}", file=out)
    if not candidate.represents_candidate:
        print(
            "note:        a supplied stage that the candidate's values reach was not made "
            "from them; this is no evaluation of the candidate",
            file=out,
        )
    print(f"geometry:    {outcome.geometry_fingerprint or 'none (not made)'}", file=out)
    measured = [(m.per_task, label, m) for label, m in peak_memory(outcome.summary).items()]
    if needed := [entry for entry in measured if entry[0] is not None]:
        most, label, memory = max(needed, key=lambda entry: entry[0] or 0)
        parts = [f"k4opt {size(memory.process)}"] if memory.process is not None else []
        if memory.program is not None:
            ran = [r for r in candidate.results.values() if r.id.label == label]
            argv = ran[0].provenance.get("argv") if ran else None
            program = Path(str(argv[0])).name if isinstance(argv, (list, tuple)) and argv else ""
            parts += [f"{program or 'program'} {size(memory.program)}"]
        print(
            f"memory:      {size(most or 0)} per task (estimate), for {label} ({', '.join(parts)})",
            file=out,
        )
    print(f"summary:     {outcome.summary_path}", file=out)
    for made in (candidate.results[t.id] for t in stages if t.given is None):
        files = dict(made.artifacts)
        if "events" in made.made:
            files["edm4hep"] = made.made["events"].path
        for role in ("stdout", "stderr", "edm4hep"):
            if role in files:
                print(f"{role + ':':12} {made.id.label}: {files[role]}", file=out)
