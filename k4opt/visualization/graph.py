"""The tasks that evaluate a candidate, as a graph, with what a study recorded of them.

The graph itself is the optimization component's (:mod:`k4opt.optimization.graph`): what each
parameter sets, what each task reads, and which evaluations the objectives and constraints are
measured by, read from a study before anything of it runs. Its nodes are the parameters, the
geometry, the stages and evaluations of each sample, the evaluations of the candidate, and the
objectives and constraints; its edges are of three kinds:

* ``sets``: a parameter to each task it sets something of (the geometry, an option of a stage of
  some samples, a setting of an evaluator), labeled with what it sets; the task says what is
  varied of it (``varies ECal_cell_size``), and by which parameter only where several vary it;
* ``reads``: a task to a task that reads it, but only where no other path implies it (the
  geometry reaches an evaluation of a sample through its simulation); an item of a role of a
  combined evaluator is labeled with the role;
* ``measures``: an evaluation to each objective and constraint it measures.

A diagnostic, a task no objective, constraint or ``required: true`` needs, is not ``required``.
:func:`task_graph` draws it for a problem or for a study that ran: of a study, each node also holds
the recorded times of its stage, one per trial that recorded one, and the trials it did not succeed
in as a diagnostic (:func:`status_lines` says both in words).

Samples alike but for the options of their stages (an energy scan: the same stages, evaluators
and objectives, each sample another energy) are **stacked**: drawn as one box, each task in it
standing for that task of every sample, unless the stack is ``expanded``. How it is drawn is the
figures': :func:`~k4opt.visualization.pipeline_graph`, :func:`~k4opt.visualization.pipeline_figure`.
"""

from __future__ import annotations

from collections.abc import Collection

from k4opt.optimization import StudyResults, StudySpec
from k4opt.optimization.graph import (
    COLLAPSED,
    GraphEdge,
    GraphNode,
    LoopBox,
    SampleBox,
    TaskGraph,
    collapsed,
    study_graph,
)
from k4opt.problem import ProblemSpec

__all__ = [
    "COLLAPSED",
    "GraphEdge",
    "GraphNode",
    "LoopBox",
    "SampleBox",
    "TaskGraph",
    "collapsed",
    "duration",
    "status_lines",
    "task_graph",
]


def task_graph(
    source: StudyResults | ProblemSpec, *, stack: bool = True, expanded: Collection[str] = ()
) -> TaskGraph:
    """The tasks of a candidate of ``source``; of a study, with the recorded times of each stage and
    the trials each diagnostic did not succeed in, and of a study of a level below the top, the
    tasks that level runs, judged by its criteria, the parameters it fixes shown with their value.
    Samples alike are stacked unless ``stack`` is false or the stack's key (its first sample's
    name) is in ``expanded``."""
    if not isinstance(source, StudyResults):
        return study_graph(StudySpec.flat(source), stack=stack, expanded=expanded)
    failures: dict[str, list[int]] = {}  # a level below runs no diagnostic
    for trial in source.trials:
        for label in dict.fromkeys(entry.label for entry in trial.diagnostics):
            failures.setdefault(label, []).append(trial.number)
    return study_graph(
        source.study,
        level=source.scope.level,
        fixed=source.scope.fixed,
        replicate=source.scope.replicate,
        times=_times(source),
        failures=failures,
        recorded=sum(trial.record is not None for trial in source.trials),
        trials=len(source.trials),
        stack=stack,
        expanded=expanded,
    )


def _times(
    results: StudyResults, above: tuple[int, ...] = ()
) -> dict[str, dict[tuple[int, ...], float]]:
    """The recorded time of each run of each stage of ``results``, by its label and the trial it ran
    for, at every level (:attr:`GraphNode.seconds`): a nested study runs its stages for its inner
    studies' trials too, which its own records do not say."""
    times: dict[str, dict[tuple[int, ...], float]] = {}
    for trial in results.trials:
        at = (*above, trial.number)
        for label, seconds in trial.stage_seconds.items():
            times.setdefault(label, {})[at] = seconds
        if trial.inner is not None:
            for label, runs in _times(trial.inner, at).items():
                times.setdefault(label, {}).update(runs)
    return times


def duration(seconds: float) -> str:
    """``seconds`` as a person reads a duration: in s, min or h, three digits."""
    if seconds < 60:
        return f"{seconds:.3g} s"
    if seconds < 3600:
        return f"{seconds / 60:.3g} min"
    return f"{seconds / 3600:.3g} h"


def status_lines(node: GraphNode, recorded: int) -> list[str]:
    """What a study says of ``node``: the median time of its stage and how often it ran, at every
    level of a nested study, and in how many trials it did not succeed as a diagnostic, as lines a
    figure shows under its details."""
    lines = []
    median = node.median_seconds
    if median is not None:
        assert node.seconds is not None
        each = " per sample" if node.samples else ""
        runs = len(node.seconds)
        if node.samples:  # a stack: the trials any of its samples ran it in
            ran = f"ran in {runs} trial" if runs == 1 else f"ran in {runs} trials"
        else:
            ran = "ran once" if runs == 1 else f"ran {runs} times"
        lines.append(f"median {duration(median)}{each} · {ran}")
    if node.failed:
        lines.append(f"⚠ did not succeed in {len(node.failed)} of {recorded} trials")
    return lines
