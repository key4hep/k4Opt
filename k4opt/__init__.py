"""k4opt: a detector optimization framework for Key4hep.

The package is organized by component; each lives in its own subpackage with its
own public API, errors and command group:

* :mod:`k4opt.geometry` - discover and override parameters in DD4hep XML detector
  descriptions and materialize modified geometries.
* :mod:`k4opt.study` - read a study file: its samples, parameters, units and what it includes.
* :mod:`k4opt.measurement` - what a class that measures something says of itself, and receives.
* :mod:`k4opt.strategy` - what proposes the candidates of a search, with Optuna or a grid.
* :mod:`k4opt.plan` - what a study measures on which events, what that costs (``k4opt explain``),
  and whether it can run (``k4opt check``).
* :mod:`k4opt.run` - run a study and keep its results (``k4opt run``), and the commands.
* :mod:`k4opt.execution` - run the simulations,
  reconstructions and measurements of candidates, here or as batch jobs.
* :mod:`k4opt.ddsim` and :mod:`k4opt.k4run` - run Key4hep's programs on a prepared geometry.
* :mod:`k4opt.record` and :mod:`k4opt.software` - what is kept of a candidate and of the software.
* :mod:`k4opt.hub` - what a k4OptHub checkout holds, for k4Opt Studio (``k4opt hub export``).
* :mod:`k4opt.init` and :mod:`k4opt.auth` - a new workspace (``k4opt init``), and a Kerberos
  ticket kept valid while a study runs (``k4opt auth``).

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
    from k4opt.strategy import Choice, Range, Stop, Strategy, Trial

try:
    __version__ = version("k4opt")
except PackageNotFoundError:  # pragma: no cover - source checkout without install
    __version__ = "0.0.0+unknown"

__all__ = [
    "Artifact",
    "Bins",
    "Choice",
    "Collection",
    "ConfigError",
    "Events",
    "Geometry",
    "Interval",
    "K4OptError",
    "Measurement",
    "Metric",
    "Range",
    "Results",
    "Sample",
    "Setting",
    "Stop",
    "Strategy",
    "Trial",
    "Value",
    "__version__",
]


def __getattr__(name: str) -> Any:
    """What measurements and strategies are written with, imported when it is first asked for: most
    commands do without it."""
    if name in __all__:
        import k4opt.measurement
        import k4opt.strategy

        found = k4opt.strategy if name in k4opt.strategy.__all__ else k4opt.measurement
        return getattr(found, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted({*globals(), *__all__})
