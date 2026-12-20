"""Visualization component: figures of a study, built from its results alone.

:func:`trials_figure` draws the trials of a study (:class:`~k4opt.optimization.StudyResults`, as
:func:`~k4opt.optimization.load_results` or a publication gives it) in the plane of two of its
objectives or parameters: each trial as feasible, infeasible or on the Pareto front, its values,
units and uncertainties on hover; :func:`history_figure` draws an objective in the order the
trials were proposed; :func:`parallel_figure`, :func:`slice_figure`, :func:`rank_figure` and
:func:`edf_figure` how its parameters act on its objectives. Nothing here interprets the study
again: feasibility and the front are the study's own. It uses Plotly (``pip install
'k4opt[plot]'``), no optimizer's plotting, and works the same in a notebook and in
k4Opt Studio. Every figure calls the parameters, samples, objectives and constraints by the
titles the problem gives them, their names otherwise (:func:`names`). See https://key4hep.github.io/k4Opt/reference/python-api/.

Typical use::

    from k4opt.optimization import load_results
    from k4opt.visualization import axis_choices, trials_figure

    study = load_results("runs/cld-ecal-study")
    axis_choices(study)  # ('objective:gamma_10gev/calo.photon/...', 'parameter:ecal_cell_size')
    trials_figure(study).show()
"""

from k4opt.problem import Names, names
from k4opt.visualization.analysis import edf_figure, parallel_figure, rank_figure, slice_figure
from k4opt.visualization.errors import VisualizationError
from k4opt.visualization.trials import (
    TRIAL,
    axis_choices,
    color_choices,
    default_axes,
    history_figure,
    trials_figure,
)

__all__ = [
    "TRIAL",
    "Names",
    "VisualizationError",
    "axis_choices",
    "color_choices",
    "default_axes",
    "edf_figure",
    "history_figure",
    "names",
    "parallel_figure",
    "rank_figure",
    "slice_figure",
    "trials_figure",
]
