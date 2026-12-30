"""k4opt: a detector optimization framework for Key4hep.

The package is organized by component; each lives in its own subpackage with its
own public API, errors and command group:

* :mod:`k4opt.geometry` - discover and override parameters in DD4hep XML detector
  descriptions and materialize modified geometries.
* :mod:`k4opt.problem` - load and validate the declarative definition of an optimization
  problem, and evaluate its candidates (:class:`k4opt.execution.EvaluationSession`).
* :mod:`k4opt.study` and :mod:`k4opt.measurement` - the study file of version 1 and the classes it
  names, which no command uses yet.
* :mod:`k4opt.evaluation` - the contract an evaluator implements: request, result,
  measurements.
* :mod:`k4opt.ddsim` - run Key4hep's ``ddsim`` on a prepared geometry.
* :mod:`k4opt.optimization` - search a problem's parameters with an optimizer
  (``k4opt optimize``), and read a study's results back (``k4opt study``).
* :mod:`k4opt.publication` - publish a study as a portable snapshot (``k4opt publish``), and
  read publications from a directory or over HTTP(S).
* :mod:`k4opt.visualization` - Plotly figures of a study's results.

k4Opt Studio, which shows studies in a browser, lives outside the package, in ``studio/``.

Shared pieces live at the top level: :mod:`k4opt.errors`, the helpers :mod:`k4opt.frozen`,
:mod:`k4opt.yamlio`, :mod:`k4opt.jsonio` and :mod:`k4opt.revision`, and the ``k4opt`` command
(:mod:`k4opt.cli`).
"""

from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Any

from k4opt.errors import ConfigError, K4OptError

if TYPE_CHECKING:
    from k4opt.measurement import (
        Artifact,
        Bins,
        Collection,
        Events,
        Geometry,
        Interval,
        Measurement,
        Metric,
        Results,
        Sample,
        Setting,
        Value,
    )

try:
    __version__ = version("k4opt")
except PackageNotFoundError:  # pragma: no cover - source checkout without install
    __version__ = "0.0.0+unknown"

__all__ = [
    "Artifact",
    "Bins",
    "Collection",
    "ConfigError",
    "Events",
    "Geometry",
    "Interval",
    "K4OptError",
    "Measurement",
    "Metric",
    "Results",
    "Sample",
    "Setting",
    "Value",
    "__version__",
]


def __getattr__(name: str) -> Any:
    """What a measurement is written with, imported when it is first asked for: most commands do
    without it."""
    if name in __all__:
        import k4opt.measurement

        return getattr(k4opt.measurement, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
