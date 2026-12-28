"""Evaluator classes loaded the way ``k4opt evaluate --evaluator`` loads them: the example and
minimal ones for the framework's tests. Each helper returns the class; k4opt creates the
instances."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from k4opt.evaluation import Evaluator, load_evaluator

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"
CALO_PHOTON = f"{EXAMPLES / 'workspace' / 'evaluators' / 'calo_photon.py'}:CaloPhoton"
CELL_COUNT = f"{Path(__file__).with_name('cell_count.py')}:CellCount"
HIT_ENERGY = f"{Path(__file__).with_name('hit_energy.py')}:HitEnergy"
RECO_CELLS = f"{Path(__file__).with_name('reco_cells.py')}:RecoCells"
PARAMETER_ECHO = f"{Path(__file__).with_name('parameter_echo.py')}:ParameterEcho"
TRADE_OFF = f"{Path(__file__).with_name('trade_off.py')}:TradeOff"
PARTIAL = f"{Path(__file__).with_name('partial.py')}:Partial"
CANDIDATE_CHECK = f"{Path(__file__).with_name('candidate_check.py')}:CandidateCheck"
YIELDS = f"{Path(__file__).with_name('yields.py')}:Yields"
TOY_SIGNIFICANCE = f"{Path(__file__).with_name('toy_significance.py')}:ToySignificance"
WORKER_PROBE = f"{Path(__file__).with_name('worker_probe.py')}:WorkerProbe"
LIFECYCLE = f"{Path(__file__).with_name('lifecycle.py')}:Lifecycle"
PFO_ENERGY = f"{Path(__file__).with_name('pfo_energy.py')}:PfoEnergy"
CALIBRATED = f"{Path(__file__).with_name('calibrated.py')}:Calibrated"


def calo_photon() -> type[Evaluator]:
    """The class of the example evaluator."""
    return load_evaluator(CALO_PHOTON)


def cell_count() -> type[Evaluator]:
    """The class of the test evaluator ``test.cell_count``."""
    return load_evaluator(CELL_COUNT)


def calibrated() -> type[Evaluator]:
    """The class of ``test.calibrated``, which reads a file the problem names as its data."""
    return load_evaluator(CALIBRATED)


def reco_cells() -> type[Evaluator]:
    """The class of the test evaluator ``test.reco_cells``, which reads the reconstruction."""
    return load_evaluator(RECO_CELLS)


def hit_energy() -> type[Evaluator]:
    """The class of the test evaluator ``test.hit_energy``, a second simulation reader."""
    return load_evaluator(HIT_ENERGY)


def parameter_echo() -> type[Evaluator]:
    """The class of the test evaluator ``test.parameter_echo``, which reads no stage."""
    return load_evaluator(PARAMETER_ECHO)


def trade_off() -> type[Evaluator]:
    """The class of the test evaluator ``test.trade_off``, which reads no stage."""
    return load_evaluator(TRADE_OFF)


def partial() -> type[Evaluator]:
    """The class of ``test.partial``, which keeps what it measured when it says it is invalid."""
    return load_evaluator(PARTIAL)


def candidate_check() -> type[Evaluator]:
    """The class of ``test.candidate_check``, which records what its instances are asked."""
    return load_evaluator(CANDIDATE_CHECK)


def yields() -> type[Evaluator]:
    """The class of ``test.yields``, the selected and generated sums of weights of a sample."""
    return load_evaluator(YIELDS)


def toy_significance() -> type[Evaluator]:
    """The class of ``test.toy_significance``, a combined evaluator over ``test.yields``."""
    return load_evaluator(TOY_SIGNIFICANCE)


def worker_probe() -> type[Evaluator]:
    """The class of ``test.worker_probe``, which does in a worker process what a test says."""
    return load_evaluator(WORKER_PROBE)


def lifecycle() -> type[Evaluator]:
    """The class of ``test.lifecycle``, which logs what each process did with it."""
    return load_evaluator(LIFECYCLE)


class Log:
    """What a test keeps of the calls an evaluator class gets: on the class, as k4opt creates the
    instances. No list, since k4opt refuses an evaluation that changes one of its class."""

    def __init__(self) -> None:
        self._entries: list[Any] = []

    def append(self, entry: Any) -> None:
        self._entries.append(entry)

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self) -> Iterator[Any]:
        return iter(self._entries)

    def __getitem__(self, index: int) -> Any:
        return self._entries[index]

    def __eq__(self, other: object) -> bool:
        return list(self) == list(other) if isinstance(other, (list, Log)) else NotImplemented

    __hash__ = None  # type: ignore[assignment]


def fresh(cls: Any, **given: Any) -> Any:
    """A subclass of the evaluator class ``cls`` for one test: with an empty :class:`Log` for each
    that ``cls`` has, and what else is ``given`` for its class attributes."""
    logs = {name: Log() for name in dir(cls) if isinstance(getattr(cls, name), Log)}
    body = {**logs, **given, "__module__": cls.__module__, "__qualname__": cls.__qualname__}
    return type(cls.__name__, (cls,), body)


def by_name(*classes: Any) -> dict[str, Any]:
    """Test evaluators by binding: each has as ``name`` what the tests' problems call it, which
    means nothing to k4opt."""
    return {cls.name: cls for cls in classes}
