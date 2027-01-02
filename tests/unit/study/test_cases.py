"""The cases the design was checked with: example studies with one thing changed, and studies
written for one question. Each is refused with its code, the place of the mistake and the message,
or accepted with its number of points, of simulations and, where they tell something, the notes
of its plan."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from k4opt.plan import cost_of, explain, plan_of
from k4opt.study import StudyError, load
from tests.unit.study.conftest import WORKSPACE

HEAD = "k4opt: 1\ninclude: configurations/cld.yaml\nseed: 1\nevents_per_point: 2000\n"
STUDY = "studies/case.yaml"

FIT = """\
from k4opt import Collection, Events, Measurement, Metric


class CalibratedFit(Measurement):
    hits = Collection("SimCalorimeterHit")
    showers = Events("simulation", hits, along="energy", min_points=3, min_events=100)
    electrons = Events("simulation", hits, follows=True)
    stochastic_term = Metric("%")
    resolution = Metric("%", along="energy")

    def measure(self): ...
"""
FIT_STUDY = (
    """\
k4opt: 1
title: fixture
include: configurations/cld.yaml

samples:
  calibration:
    particle: gamma
    energy: 20 GeV
    theta: {min: 85 deg, max: 95 deg}
    distribution: uniform
    stream: calibration
    events_per_point: 10000
  photons:
    particle: gamma
    energy: [5 GeV, 20 GeV, 100 GeV]
    theta: [{min: 85 deg, max: 95 deg}, {min: 65 deg, max: 75 deg}]
    distribution: uniform

measurements:
  resolution:
    use: measurements/fit.py:CalibratedFit
"""
    "    with: {showers: photons, electrons: {sample: calibration, every: [theta, energy]}, "
    "hits: ECalBarrelCollection}\n"
    """\

seed: 5
events_per_point: 2000

optimize:
  parameters:
    cell_size: {min: 2.5 mm, max: 20 mm}
  objectives:
    - {minimize: resolution.stochastic_term, at: {theta: {min: 85 deg, max: 95 deg}}}
  strategy: optuna
  trials: 20
"""
)
TOYS = '''\
from k4opt import Bins, Collection, Events, Measurement, Metric, Setting


class TwoCal(Measurement):
    h = Collection("SimCalorimeterHit", default="H")
    jets = Events("simulation", h, along="energy", min_points=2)
    em = Events("simulation", h, follows=True)
    had = Events("simulation", h, along="energy", follows=True)
    r = Metric("%")

    def measure(self): ...


class Compare(Measurement):
    p = Collection("ReconstructedParticle", default="P")
    a = Events("reconstruction", p)
    b = Events("reconstruction", p, follows=True)
    d = Metric("%")

    def measure(self): ...


class CompareB(Measurement):
    """Compare, led by b."""

    p = Collection("ReconstructedParticle", default="P")
    a = Events("reconstruction", p, follows=True)
    b = Events("reconstruction", p)
    d = Metric("%")

    def measure(self): ...


class Model(Measurement):
    p = Collection("ReconstructedParticle", default="P")
    a = Events("reconstruction", p)
    net: str = Setting()
    d = Metric("%")

    def measure(self): ...


class Alone(Measurement):
    p = Collection("ReconstructedParticle", default="P")
    a = Events("reconstruction", p)
    d = Metric("%")

    def measure(self): ...


class Curve(Measurement):
    p = Collection("ReconstructedParticle", default="P")
    a = Events("reconstruction", p)
    momentum: Bins = Setting("GeV")
    d = Metric("%", along="momentum")

    def measure(self): ...


class OverTheta(Measurement):
    h = Collection("SimCalorimeterHit", default="H")
    s = Events("simulation", h, along="theta")
    c = Events("simulation", h, follows=True)
    r = Metric("%")

    def measure(self): ...
'''


@dataclass(frozen=True)
class Refused:
    code: str
    place: str
    message: str


@dataclass(frozen=True)
class Accepted:
    points: int
    simulations: int
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Changed:
    """The example study ``study`` with each ``(old, new)`` of ``changes`` and ``add`` after it."""

    label: str
    study: str
    changes: list[tuple[str, str]]
    add: str = ""
    expected: Refused | Accepted = field(kw_only=True)


@dataclass(frozen=True)
class Written:
    label: str
    text: str
    expected: Refused | Accepted


@pytest.fixture(scope="module")
def root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The example workspace, with the classes, a problem and a file the cases use as well."""
    root = tmp_path_factory.mktemp("cases") / "workspace"
    shutil.copytree(WORKSPACE, root, ignore=shutil.ignore_patterns("__pycache__", ".mypy_cache"))
    (root / "measurements/fit.py").write_text(FIT)
    (root / "measurements/toys.py").write_text(TOYS)
    (root / "studies/fit.yaml").write_text(FIT_STUDY)
    problem = (root / "problems/photon_direction.yaml").read_text()
    changed = problem.replace("samples:", "geometry: {with: {Layers: 40}}\nsamples:", 1)
    (root / "problems/layers.yaml").write_text(changed)
    (root / "models").mkdir()
    (root / "models/net.onnx").write_text("one")
    return root


def outcome(root: Path, text: str) -> Refused | Accepted:
    study = root / STUDY
    study.write_text(text)
    try:
        plan = plan_of(load(study))
        cost = cost_of(plan)
        explain(plan, cost)
    except StudyError as error:
        message = error.message.replace(f"{root}/", "")
        return Refused(error.code, str(error.place), message)
    finally:
        study.unlink()
    return Accepted(cost.points, cost.simulations, [*plan.notes, *cost.notes])


CHANGED = [
    Changed(
        "metric typo",
        "05_nested",
        [("separation.resolved", "separation.resolvd")],
        expected=Refused(
            "reference-unknown", "studies/case.yaml:24:8", "there is no metric separation.resolvd"
        ),
    ),
    Changed(
        "setting typo",
        "02_scan",
        [("threshold: 70", "thresh: 70")],
        expected=Refused("key-unknown", "studies/case.yaml:15:58", "shower takes no thresh"),
    ),
    Changed(
        "sample typo",
        "03_calorimeter",
        [("showers: photons", "showers: photon")],
        expected=Refused(
            "reference-unknown", "studies/case.yaml:11:12", "there is no sample photon"
        ),
    ),
    Changed(
        "sample key typo",
        "02_scan",
        [("energy: 10 GeV", "energie: 10 GeV")],
        expected=Refused(
            "key-unknown", "studies/case.yaml:8:5", "unknown key samples.photons.energie"
        ),
    ),
    Changed(
        "events as a key of the study",
        "02_scan",
        [("events_per_point: 2000", "events: 2000")],
        expected=Refused("key-unknown", "studies/case.yaml:18:1", "unknown key events"),
    ),
    Changed(
        "parameter sets a typo",
        "08_background",
        [("selection.min_visible", "selection.min_visble")],
        expected=Refused(
            "place-invalid", "studies/case.yaml:30:17", "selection has no setting min_visble"
        ),
    ),
    Changed(
        "class typo",
        "02_scan",
        [(":PhotonShower", ":PhotonShowr")],
        expected=Refused(
            "class-invalid",
            "studies/case.yaml:14:5",
            ("measurements/calorimeter.py has no 'PhotonShowr'; did you mean PhotonShower?"),
        ),
    ),
    Changed(
        "10*GeV",
        "02_scan",
        [("energy: 10 GeV", "energy: 10*GeV")],
        expected=Refused(
            "number-invalid", "studies/case.yaml:8:5", "'10*GeV' is not how a quantity is written"
        ),
    ),
    Changed(
        "10GeV",
        "02_scan",
        [("energy: 10 GeV", "energy: 10GeV")],
        expected=Refused(
            "number-invalid", "studies/case.yaml:8:5", "'10GeV' is not how a quantity is written"
        ),
    ),
    Changed(
        "10 Gev",
        "02_scan",
        [("energy: 10 GeV", "energy: 10 Gev")],
        expected=Refused("unit-unknown", "studies/case.yaml:8:5", "unknown unit Gev in '10 Gev'"),
    ),
    Changed(
        "theta: 90",
        "02_scan",
        [("theta: {min: 80 deg, max: 100 deg}", "theta: 90")],
        expected=Refused(
            "unit-missing",
            "studies/case.yaml:9:5",
            "samples.photons.theta takes a value in deg, got 90 without a unit",
        ),
    ),
    Changed(
        "threshold 70",
        "02_scan",
        [("70 keV", "70")],
        expected=Refused(
            "unit-missing",
            "studies/case.yaml:15:58",
            "threshold takes a value in GeV, got 70 without a unit",
        ),
    ),
    Changed(
        "threshold 70 mm",
        "02_scan",
        [("70 keV", "70 mm")],
        expected=Refused(
            "unit-wrong", "studies/case.yaml:15:58", "threshold takes a value in GeV, got 70 mm"
        ),
    ),
    Changed(
        "limit without unit",
        "04_constrained",
        [("max: 5 mrad", "max: 5")],
        expected=Refused(
            "unit-missing",
            "studies/case.yaml:30:89",
            "shower.residual takes a value in mrad, got 5 without a unit",
        ),
    ),
    Changed(
        "scan below min",
        "02_scan",
        [("[2.5 mm", "[0.1 mm")],
        expected=Refused(
            "value-outside", "studies/case.yaml:21:3", "cell_size: 0.1 mm is below its min, 0.5 mm"
        ),
    ),
    Changed(
        "whole numbers, continuous",
        "11_reconstruction",
        [("{min: 0.1, max: 4}", "{min: 1, max: 4}")],
        expected=Accepted(1, 0),
    ),
    Changed(
        "10000 MeV is 10 GeV",
        "04_constrained",
        [("energy: 10 GeV", "energy: 10000 MeV")],
        expected=Accepted(
            16,
            688,
            [
                (
                    "44% of the events of each candidate are read by no objective or"
                    " constraint (photons at energy: 2 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 5 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 10 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 20 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 50 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 100 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 150 GeV, theta: {min: 65 deg, max: 75 deg})"
                )
            ],
        ),
    ),
    Changed(
        "properties list",
        "07_jets",
        [("sqrt_s: 91.2 GeV", "sqrt_s: [91.2 GeV, 240 GeV]")],
        expected=Refused(
            "value-invalid", "studies/case.yaml:7:10", "one value belongs here, not a list"
        ),
    ),
    Changed(
        "huge scan",
        "02_scan",
        [("[2.5 mm, 5.1 mm, 10 mm, 20 mm]", "{min: 1 mm, max: 1e8 mm, step: 0.1 mm}")],
        expected=Refused("interval-invalid", "studies/case.yaml:21:39", "more than 100,000 values"),
    ),
    Changed(
        "unnamed unit for the reconstruction",
        "16_radii",
        [
            (
                "{reconstruction.VXDBarrelDigitiser.ResolutionU: um}}",
                "reconstruction.VXDBarrelDigitiser.ResolutionU, min: 1 um}",
            )
        ],
        expected=Refused(
            "unit-missing",
            "studies/case.yaml:12:49",
            (
                "reconstruction.VXDBarrelDigitiser.ResolutionU takes a bare number,"
                " so say in which unit"
            ),
        ),
    ),
    Changed(
        "too few energies",
        "fit",
        [("[5 GeV, 20 GeV, 100 GeV]", "[5 GeV, 20 GeV]")],
        expected=Refused(
            "points-mixed",
            "studies/case.yaml:22:12",
            (
                "showers needs 3 values of energy, and has 2 at particle: gamma,"
                " theta: {min: 85 deg, max: 95 deg}, distribution: uniform"
            ),
        ),
    ),
    Changed(
        "ambiguous objective",
        "04_constrained",
        [(", at: {energy: 10 GeV, theta: {min: 85 deg, max: 95 deg}}", "")],
        expected=Refused(
            "points-ambiguous", "studies/case.yaml:26:8", "shower.residual has 16 values"
        ),
    ),
    Changed(
        "no such point",
        "04_constrained",
        [("energy: 10 GeV", "energy: 12 GeV")],
        expected=Refused(
            "reference-unknown", "studies/case.yaml:26:40", "shower.residual has no energy: 12 GeV"
        ),
    ),
    Changed(
        "curve at an energy not simulated",
        "fit",
        [("resolution.stochastic_term, at: {", "resolution.resolution, at: {energy: 12 GeV, ")],
        expected=Refused(
            "reference-unknown",
            "studies/case.yaml:31:46",
            "resolution.resolution has no energy: 12 GeV",
        ),
    ),
    Changed(
        "curve at a simulated energy",
        "fit",
        [("resolution.stochastic_term, at: {", "resolution.resolution, at: {energy: 20 GeV, ")],
        expected=Accepted(
            7,
            147,
            [
                "resolution: electrons is used for every energy and theta",
                (
                    "27% of the events of each candidate are read by no objective or"
                    " constraint (photons at energy: 5 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 20 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 100 GeV, theta: {min: 65 deg, max: 75"
                    " deg})"
                ),
            ],
        ),
    ),
    Changed(
        "energy twice in one fit",
        "14_large",
        [("[50 GeV, 100 GeV, 150 GeV]", "[20 GeV, 100 GeV, 150 GeV]")],
        expected=Refused(
            "points-mixed",
            "studies/case.yaml:22:12",
            "showers has energy: 20 GeV twice, in photons and photons_high",
        ),
    ),
    Changed(
        "merge of different angles",
        "14_large",
        [("150 GeV]\n    theta: [{min: 85 deg, max: 95 deg}, ", "150 GeV]\n    theta: [")],
        expected=Accepted(
            49,
            10045,
            [
                (
                    "resolution: showers has not the same values of energy everywhere: 5"
                    " at theta: {min: 85 deg, max: 95 deg}; 8 at theta: {min: 65 deg,"
                    " max: 75 deg}"
                ),
                (
                    "74% of the events of each candidate are read by no objective or"
                    " constraint (photons at energy: 1 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 2 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 5 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 10 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 20 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons_high; photons at energy: 1 GeV, theta: {min: 20 deg, max:"
                    " 30 deg}; photons at energy: 2 GeV, theta: {min: 20 deg, max: 30"
                    " deg} and 24 more)"
                ),
            ],
        ),
    ),
    Changed(
        "one angle, not said to hold for both",
        "fit",
        [("every: [theta, energy]", "every: energy")],
        expected=Refused(
            "points-unmatched",
            "studies/case.yaml:22:30",
            (
                "showers is at theta: {min: 65 deg, max: 75 deg}, and electrons has"
                " {min: 85 deg, max: 95 deg}"
            ),
        ),
    ),
    Changed(
        "calibration nobody uses",
        "fit",
        [
            ("every: [theta, energy]", "every: energy"),
            (
                (
                    "    theta: {min: 85 deg, max: 95 deg}\n"
                    "    distribution: uniform\n"
                    "    stream: calibration\n"
                    "    events"
                ),
                (
                    "    theta: [{min: 85 deg, max: 95 deg}, {min: 65 deg, max: 75 deg},"
                    " {min: 15 deg, max: 25 deg}]\n"
                    "    distribution: uniform\n"
                    "    stream: calibration\n"
                    "    events"
                ),
            ),
        ],
        expected=Refused(
            "points-unmatched",
            "studies/case.yaml:22:30",
            (
                "calibration at particle: gamma, energy: 20 GeV, theta: {min: 15"
                " deg, max: 25 deg}, distribution: uniform is given to electrons,"
                " but no showers goes with it"
            ),
        ),
    ),
    Changed(
        "energy interval in a fit",
        "03_calorimeter",
        [("resolution:\n", "resolution:\n")],
        add=("samples: {photons: {energy: [1 GeV, 2 GeV, {min: 5 GeV, max: 10 GeV}]}}\n"),
        expected=Refused(
            "points-mixed",
            "studies/case.yaml:11:12",
            (
                "showers is combined along energy, so each point needs one value;"
                " photons has {min: 5 GeV, max: 10 GeV}"
            ),
        ),
    ),
    Changed(
        "merge of photons and electrons",
        "14_large",
        [
            (
                "events_per_point: 500\n    particle: gamma\n    energy",
                "events_per_point: 500\n    particle: e-\n    momentum",
            )
        ],
        expected=Refused(
            "points-mixed",
            "studies/case.yaml:22:12",
            "showers is combined along energy, which photons_high does not have",
        ),
    ),
    Changed(
        "merge with another physics list",
        "14_large",
        [
            (
                "events_per_point: 500\n",
                ("events_per_point: 500\n    simulation: {with: {physics.list: QGSP_BERT}}\n"),
            )
        ],
        expected=Refused(
            "points-mixed",
            "studies/case.yaml:23:12",
            (
                "showers combines photons and photons_high, which differ in"
                " simulation.physics.list: FTFP_BERT, QGSP_BERT"
            ),
        ),
    ),
    Changed(
        "calibration at the angle of each photon",
        "fit",
        [
            ("every: [theta, energy]", "every: energy"),
            (
                (
                    "    theta: {min: 85 deg, max: 95 deg}\n"
                    "    distribution: uniform\n"
                    "    stream: calibration\n"
                    "    events"
                ),
                (
                    "    theta: [{min: 85 deg, max: 95 deg}, {min: 65 deg, max: 75 deg}]\n"
                    "    distribution: uniform\n"
                    "    stream: calibration\n"
                    "    events"
                ),
            ),
        ],
        expected=Accepted(
            8,
            168,
            [
                "resolution: electrons is used for every energy",
                (
                    "50% of the events of each candidate are read by no objective or"
                    " constraint (photons at energy: 5 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 20 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 100 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; calibration at theta: {min: 65 deg, max: 75 deg})"
                ),
            ],
        ),
    ),
    Changed(
        "calibration without one of the angles",
        "fit",
        [
            ("every: [theta, energy]", "every: energy"),
            (
                (
                    "    theta: {min: 85 deg, max: 95 deg}\n"
                    "    distribution: uniform\n"
                    "    stream: calibration\n"
                    "    events"
                ),
                (
                    "    theta: [{min: 85 deg, max: 95 deg}, {min: 15 deg, max: 25 deg}]\n"
                    "    distribution: uniform\n"
                    "    stream: calibration\n"
                    "    events"
                ),
            ),
        ],
        expected=Refused(
            "points-unmatched",
            "studies/case.yaml:22:30",
            (
                "showers is at theta: {min: 65 deg, max: 75 deg}, and electrons has"
                " {min: 85 deg, max: 95 deg}; {min: 15 deg, max: 25 deg}"
            ),
        ),
    ),
    Changed(
        "calibration with two energies",
        "fit",
        [("energy: 20 GeV", "energy: [20 GeV, 30 GeV]")],
        expected=Refused(
            "points-ambiguous",
            "studies/case.yaml:22:30",
            "electrons has 2 for each showers, one is needed",
        ),
    ),
    Changed(
        "one point only",
        "10_cld",
        [("photons: photons", "photons: {sample: photons, at: {energy: 10 GeV}}")],
        expected=Accepted(2, 2),
    ),
    Changed(
        "too few events",
        "03_calorimeter",
        [("events_per_point: 2000", "events_per_point: 50")],
        expected=Refused(
            "events-few",
            "studies/case.yaml:11:12",
            "showers needs 100 events per point, photons has 50",
        ),
    ),
    Changed(
        "one more ddsim option",
        "02_scan",
        [("measurements:", "simulation: {with: {physics.rangecut: 0.1*mm}}\nmeasurements:")],
        expected=Accepted(1, 4),
    ),
    Changed(
        "another physics list",
        "02_scan",
        [("measurements:", "simulation: {with: {physics.list: QGSP_BERT}}\nmeasurements:")],
        expected=Accepted(1, 4),
    ),
    Changed(
        "two included files disagree",
        "10_cld",
        [("[configurations/cld.yaml, ", "[configurations/cld.yaml, configurations/idea.yaml, ")],
        expected=Refused(
            "include-conflict",
            "configurations/idea.yaml:4:1",
            "geometry is also given at configurations/cld.yaml:4:1",
        ),
    ),
    Changed(
        "fewer events for an included sample",
        "06_tracking",
        [
            ("measurements:", "samples: {muons: {events_per_point: 100}}\nmeasurements:"),
            (
                (
                    "  resolution:\n"
                    "    use: measurements/tracking.py:MomentumResolution\n"
                    "    with: {muons: muons, tracks: SiTracks_Refitted}\n"
                ),
                "",
            ),
        ],
        expected=Accepted(28, 84),
    ),
    Changed(
        "a parameter at another value",
        "02_scan",
        [("measurements:", "parameters: {mip_threshold: {value: 0.5}}\nmeasurements:")],
        expected=Accepted(1, 4),
    ),
    Changed(
        "outside the workspace",
        "02_scan",
        [("configurations/cld.yaml", "/etc/passwd")],
        expected=Refused(
            "include-invalid",
            "studies/case.yaml:3:1",
            (
                "/etc/passwd must be a path relative to the workspace root (the"
                " directory of the file, or the one marked by .k4opt-root); an"
                " absolute path, ~ or $VARIABLE is not one here"
            ),
        ),
    ),
    Changed(
        "nested native option",
        "02_scan",
        [("measurements:", "simulation: {with: {physics: {list: QGSP_BERT}}}\nmeasurements:")],
        expected=Refused(
            "key-unknown", "studies/case.yaml:12:31", "unknown key simulation.with.physics.list"
        ),
    ),
    Changed(
        "energy as a parameter",
        "02_scan",
        [("scan:\n", "parameters: {e: {sets: samples.photons.energy}}\nscan:\n")],
        expected=Refused(
            "place-invalid",
            "studies/case.yaml:20:18",
            "e would change which events are asked for: samples.photons.energy",
        ),
    ),
    Changed(
        "two parameters, one place, one of them unused",
        "02_scan",
        [("scan:\n", "parameters: {cell: {sets: geometry.ECal_cell_size}}\nscan:\n")],
        expected=Accepted(1, 4),
    ),
    Changed(
        "sample hides the parameter",
        "02_scan",
        [
            (
                "scan:\n",
                (
                    "parameters: {cut: {sets: simulation.physics.rangecut}}\n"
                    "scan:\n"
                    "  cut: [1 mm, 2 mm]\n"
                ),
            ),
            (
                "    distribution: uniform",
                ("    distribution: uniform\n    simulation: {with: {physics.rangecut: 1*mm}}"),
            ),
        ],
        expected=Refused(
            "place-shared",
            "studies/case.yaml:11:25",
            (
                "cut does not reach the sample photons, which sets"
                " simulation.physics.rangecut itself"
            ),
        ),
    ),
    Changed(
        "geometry on simulated files",
        "11_reconstruction",
        [("mip_threshold: {min: 0.1, max: 4}", "cell_size: {min: 2.5 mm, max: 20 mm}")],
        expected=Refused(
            "place-invalid",
            "studies/case.yaml:19:5",
            "cell_size cannot change pions: its events are already simulated",
        ),
    ),
    Changed(
        "parameter without effect",
        "16_radii",
        [
            ("sets: geometry.VertexBarrel_r2", "title: x"),
            ("  r3: {formula: r2 + gap23, sets: geometry.VertexBarrel_r3}\n", ""),
        ],
        expected=Refused(
            "parameter-invalid",
            "studies/case.yaml:27:5",
            ("gap12 is varied, but sets nothing, and no formula uses it for what is set"),
        ),
    ),
    Changed(
        "interval in a scan",
        "02_scan",
        [("[2.5 mm, 5.1 mm, 10 mm, 20 mm]", "{min: 2.5 mm, max: 20 mm}")],
        expected=Refused(
            "parameter-invalid",
            "studies/case.yaml:21:3",
            "a scan needs values of cell_size, got {min: 2.5 mm, max: 20 mm}",
        ),
    ),
    Changed(
        "scan and optimize",
        "02_scan",
        [
            (
                "scan:",
                (
                    "optimize: {parameters: {cell_size: [1 mm]}, objectives: [{minimize:"
                    " shower.residual}]}\n"
                    "scan:"
                ),
            )
        ],
        expected=Refused(
            "keys-exclusive", "studies/case.yaml:20:1", "a study has scan or optimize, not both"
        ),
    ),
    Changed(
        "no trials",
        "08_background",
        [("  trials: 30\n", "")],
        expected=Refused(
            "key-missing", "studies/case.yaml:32:1", "how many candidates may the search measure?"
        ),
    ),
    Changed(
        "no confirm for two objectives",
        "04_constrained",
        [("  confirm: {candidates: 3}\n", "")],
        expected=Refused(
            "key-missing",
            "studies/case.yaml:22:1",
            "several objectives have no single best candidate",
        ),
    ),
    Changed(
        "detector file alone",
        "../configurations/cld",
        [],
        expected=Refused("key-missing", "studies/case.yaml:1:1", "the study needs measurements"),
    ),
    Changed(
        "not YAML",
        "02_scan",
        [("seed: 1", "seed: [1")],
        expected=Refused(
            "yaml-invalid", "studies/case.yaml:18:17", "not YAML: expected ',' or ']', but got ':'"
        ),
    ),
    Changed(
        "strategy without constraints",
        "13_strategy",
        [
            (
                "  strategy:",
                (
                    "  constraints: [{metric: worst.worst, max: 0.1}]\n"
                    "  confirm: {candidates: 3}\n"
                    "  strategy:"
                ),
            )
        ],
        expected=Refused(
            "class-invalid",
            "studies/case.yaml:27:5",
            "Compass does not say that it can handle constraints",
        ),
    ),
    Changed(
        "strategy with one objective",
        "13_strategy",
        [
            (
                "  strategy:",
                (
                    "    - {minimize: resolution.intrinsic, at: {theta: {min: 88 deg,"
                    " max: 90 deg}}}\n"
                    "  confirm: {candidates: 2}\n"
                    "  strategy:"
                ),
            )
        ],
        expected=Refused(
            "class-invalid",
            "studies/case.yaml:27:5",
            "Compass does not say that it can handle 2 objectives",
        ),
    ),
    Changed(
        "strategy: tpe",
        "12_results",
        [("strategy: optuna", "strategy: tpe")],
        expected=Refused("reference-unknown", "studies/case.yaml:24:3", "there is no strategy tpe"),
    ),
    Changed(
        "constraint with le",
        "04_constrained",
        [("max: 5 mrad", "le: 5 mrad")],
        expected=Refused(
            "key-unknown", "studies/case.yaml:30:89", "unknown key optimize.constraints.le"
        ),
    ),
    Changed(
        "distribution: flat",
        "02_scan",
        [("distribution: uniform", "distribution: flat")],
        expected=Refused(
            "value-invalid",
            "studies/case.yaml:10:5",
            ("samples.photons.distribution takes one of uniform, cos(theta), eta, got flat"),
        ),
    ),
    Changed(
        "seed: random",
        "02_scan",
        [("seed: 1", "seed: random")],
        expected=Refused(
            "value-invalid",
            "studies/case.yaml:17:1",
            "seed takes a whole number, at least 0, got random",
        ),
    ),
    Changed(
        "option without with",
        "02_scan",
        [("measurements:", "simulation: {physics.list: QGSP_BERT}\nmeasurements:")],
        expected=Refused(
            "key-unknown", "studies/case.yaml:12:14", "unknown key simulation.physics.list"
        ),
    ),
    Changed(
        "ddsim seed",
        "02_scan",
        [("measurements:", "simulation: {with: {random.seed: 5}}\nmeasurements:")],
        expected=Refused(
            "option-refused",
            "studies/case.yaml:12:21",
            "random.seed is an option that k4Opt sets itself",
        ),
    ),
    Changed(
        "files, confirm, no number",
        "11_reconstruction",
        [("events_per_point: 5000\n", "")],
        expected=Refused(
            "key-missing",
            "studies/case.yaml:6:3",
            (
                "the best candidates are measured again on new events, and pions"
                " reads all of its files"
            ),
        ),
    ),
    Changed(
        "files, no confirm",
        "11_reconstruction",
        [
            ("events_per_point: 5000\n", ""),
            ("  trials: 30", "  trials: 30\n  confirm: {candidates: 0}"),
        ],
        expected=Accepted(1, 0),
    ),
    Changed(
        "r1 + 5",
        "16_radii",
        [
            ("{formula: r1 + gap12,", "{formula: r1 + 5,"),
            ("    gap12: {min: 8 mm, max: 40 mm}\n", ""),
        ],
        expected=Refused(
            "formula-invalid", "studies/case.yaml:9:8", "r1 is in mm, and 5 in no unit"
        ),
    ),
    Changed(
        "r1 + pitch",
        "16_radii",
        [
            ("{formula: r1 + gap12,", "{formula: r1 + pitch,"),
            ("    gap12: {min: 8 mm, max: 40 mm}\n", ""),
        ],
        expected=Accepted(28, 2940),
    ),
    Changed(
        "r1 * gap12",
        "16_radii",
        [("{formula: r1 + gap12,", "{formula: r1 * gap12,")],
        expected=Refused(
            "formula-invalid",
            "studies/case.yaml:9:8",
            "r1 * gap12 is in mm^2, which is no known unit",
        ),
    ),
    Changed(
        "r1 + 5 mm",
        "16_radii",
        [
            ("{formula: r1 + gap12,", "{formula: r1 + 5 mm,"),
            ("    gap12: {min: 8 mm, max: 40 mm}\n", ""),
        ],
        expected=Accepted(28, 2940),
    ),
    Changed(
        "(r1 + gap12) * 1.5",
        "16_radii",
        [("{formula: r1 + gap12,", "{formula: (r1 + gap12) * 1.5,")],
        expected=Accepted(28, 2940),
    ),
    Changed(
        "sqrt(r1 * gap12)",
        "16_radii",
        [("{formula: r1 + gap12,", "{formula: sqrt(r1 * gap12),")],
        expected=Accepted(28, 2940),
    ),
    Changed(
        "r1 ** 2",
        "16_radii",
        [
            ("{formula: r1 + gap12,", "{formula: r1 ** 2,"),
            ("    gap12: {min: 8 mm, max: 40 mm}\n", ""),
        ],
        expected=Refused("formula-invalid", "studies/case.yaml:9:8", "cannot compute 'r1 ** 2'"),
    ),
    Changed(
        "r1 if r1 else gap12",
        "16_radii",
        [("{formula: r1 + gap12,", "{formula: r1 if r1 else gap12,")],
        expected=Refused(
            "formula-invalid", "studies/case.yaml:9:8", "cannot compute 'r1 if r1 else gap12'"
        ),
    ),
    Changed(
        "r1 + 5 GeV",
        "16_radii",
        [
            ("{formula: r1 + gap12,", "{formula: r1 + 5 GeV,"),
            ("    gap12: {min: 8 mm, max: 40 mm}\n", ""),
        ],
        expected=Refused(
            "formula-invalid", "studies/case.yaml:9:8", "r1 is in mm, and 5 GeV in GeV"
        ),
    ),
    Changed(
        "r9 + 1 mm",
        "16_radii",
        [
            ("{formula: r1 + gap12,", "{formula: r9 + 1 mm,"),
            ("    gap12: {min: 8 mm, max: 40 mm}\n", ""),
        ],
        expected=Refused(
            "formula-invalid",
            "studies/case.yaml:9:8",
            "the formula of r2 uses r9, which is no parameter",
        ),
    ),
    Changed(
        "sin(r1)",
        "16_radii",
        [
            ("{formula: r1 + gap12,", "{formula: sin(r1),"),
            ("    gap12: {min: 8 mm, max: 40 mm}\n", ""),
        ],
        expected=Refused("formula-invalid", "studies/case.yaml:9:8", "cannot compute 'sin(r1)'"),
    ),
    Changed(
        "scan in GeV",
        "02_scan",
        [("[2.5 mm,", "[3 GeV,")],
        expected=Refused(
            "unit-wrong",
            "studies/case.yaml:21:3",
            "cell_size is in mm at configurations/cld.yaml:14, and in GeV here: 3 GeV",
        ),
    ),
    Changed(
        "theta in mrad",
        "02_scan",
        [("{min: 80 deg, max: 100 deg}", "{min: 50 mrad, max: 100 mrad}")],
        expected=Accepted(1, 4),
    ),
    Changed(
        "value and with, of a parameter the search varies",
        "04_constrained",
        [
            (
                "measurements:\n",
                (
                    "geometry: {with: {ECal_cell_size: 3 mm}}\n"
                    "parameters: {cell_size: {value: 3 mm}}\n"
                    "measurements:\n"
                ),
            )
        ],
        expected=Accepted(
            16,
            688,
            [
                (
                    "44% of the events of each candidate are read by no objective or"
                    " constraint (photons at energy: 2 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 5 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 10 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 20 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 50 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 100 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 150 GeV, theta: {min: 65 deg, max: 75 deg})"
                )
            ],
        ),
    ),
    Changed(
        "interval for whole numbers",
        "04_constrained",
        [
            (
                "optimize:\n  parameters:\n",
                (
                    "parameters: {layers: {sets: measurements.readout.layers}}\n"
                    "optimize:\n"
                    "  parameters:\n"
                    "    layers: {min: 20, max: 40}\n"
                ),
            ),
            ("layers: 40, ", ""),
        ],
        expected=Refused(
            "value-invalid",
            "studies/case.yaml:22:23",
            ("measurements.readout.layers takes whole numbers, and layers is varied over all"),
        ),
    ),
    Changed(
        "steps for whole numbers",
        "04_constrained",
        [
            (
                "optimize:\n  parameters:\n",
                (
                    "parameters: {layers: {sets: measurements.readout.layers}}\n"
                    "optimize:\n"
                    "  parameters:\n"
                    "    layers: {min: 20, max: 40, step: 1}\n"
                ),
            ),
            ("layers: 40, ", ""),
        ],
        expected=Accepted(
            16,
            688,
            [
                "layers changes what readout measures, not the detector",
                (
                    "44% of the events of each candidate are read by no objective or"
                    " constraint (photons at energy: 2 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 5 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 10 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 20 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 50 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 100 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 150 GeV, theta: {min: 65 deg, max: 75 deg})"
                ),
            ],
        ),
    ),
    Changed(
        "worst of mrad and a count",
        "12_results",
        [
            (
                "values: resolution.multiple_scattering",
                "values: [resolution.multiple_scattering, resolution.intrinsic]",
            )
        ],
        expected=Refused(
            "unit-wrong",
            "studies/case.yaml:11:12",
            "values takes results in one unit, got 1, 1/GeV",
        ),
    ),
    Changed(
        "null without anything",
        "02_scan",
        [("measurements:", "simulation: {with: {physics.x: null}}\nmeasurements:")],
        expected=Refused(
            "removal-empty",
            "studies/case.yaml:12:21",
            ("simulation.with.physics.x: null removes something, and there is nothing to remove"),
        ),
    ),
    Changed(
        "null in a sample",
        "02_scan",
        [
            (
                "    distribution: uniform",
                ("    distribution: uniform\n    simulation: {with: {physics.list: null}}"),
            )
        ],
        expected=Accepted(1, 4),
    ),
    Changed(
        "gun without theta",
        "02_scan",
        [("    theta: {min: 80 deg, max: 100 deg}\n    distribution: uniform\n", "")],
        expected=Refused("sample-invalid", "studies/case.yaml:6:3", "samples.photons needs theta"),
    ),
    Changed(
        "constraints without confirm",
        "16_radii",
        [("  confirm: {candidates: 5}\n", "")],
        expected=Accepted(28, 2828),
    ),
    Changed(
        "limit on a formula, strategy without constraints",
        "13_strategy",
        [("parameters:\n", "parameters:\n  twice: {formula: vertex_radius * 2, max: 38 mm}\n")],
        expected=Refused(
            "class-invalid",
            "studies/case.yaml:26:5",
            "Compass does not say that it can handle the min or max of the formula twice",
        ),
    ),
    Changed(
        "dimensions of the detector in a list",
        "16_radii",
        [
            (
                "measurements:\n",
                (
                    "measurements:\n"
                    "  order:\n"
                    "    use: measurements/geometry.py:RisingRadii\n"
                    "    with: {radii: [{geometry: VertexBarrel_r1}, {geometry:"
                    " VertexBarrel_r2}], gap: 3 mm}\n"
                ),
            )
        ],
        expected=Accepted(28, 2940),
    ),
    Changed(
        "a place used as a value",
        "04_constrained",
        [("cell: {geometry: ECal_cell_size}", "cell: geometry.ECal_cell_size")],
        expected=Refused(
            "value-invalid",
            "studies/case.yaml:11:58",
            "cell takes a value in mm, got 'geometry.ECal_cell_size'",
        ),
    ),
    Changed(
        "a study adds a sample and a measurement",
        "17_benchmark",
        [],
        add=(
            "samples: {more: {particle: gamma, energy: 5 GeV, theta: 90 deg}}\n"
            "measurements:\n"
            "  other:\n"
            "    use: measurements/calorimeter.py:PhotonShower\n"
            "    with: {photons: more, hits: H, threshold: 1 keV}\n"
        ),
        expected=Accepted(4, 12),
    ),
    Changed(
        "a study changes the threshold",
        "17_benchmark",
        [],
        add="measurements: {shower: {with: {threshold: 1 MeV}}}\n",
        expected=Refused(
            "problem-fixed",
            "studies/case.yaml:10:16",
            ("measurements.shower is fixed by the problem, at problems/photon_direction.yaml:14:3"),
        ),
    ),
    Changed(
        "the same with include",
        "17_benchmark",
        [
            (
                (
                    "problem: problems/photon_direction.yaml\n"
                    "\n"
                    "seed: 42\n"
                    "events_per_point: 2000\n"
                    "\n"
                    "scan:\n"
                    "  cell_size: [2.5 mm, 5 mm, 10 mm]"
                ),
                (
                    "include: problems/photon_direction.yaml\n"
                    "\n"
                    "seed: 42\n"
                    "events_per_point: 2000\n"
                    "\n"
                    "scan:\n"
                    "  cell_size: [2.5 mm, 5 mm, 10 mm]\n"
                    "measurements: {shower: {with: {threshold: 1 MeV}}}"
                ),
            )
        ],
        expected=Accepted(3, 9),
    ),
    Changed(
        "a study removes an option",
        "17_benchmark",
        [],
        add="simulation: {with: {physics.list: null}}\n",
        expected=Refused(
            "problem-fixed",
            "studies/case.yaml:10:1",
            "simulation is fixed by the problem, at configurations/cld.yaml:5:1",
        ),
    ),
    Changed(
        "a study adds an option to the simulation",
        "17_benchmark",
        [],
        add="simulation: {with: {physics.rangecut: 1*mm}}\n",
        expected=Refused(
            "problem-fixed",
            "studies/case.yaml:10:1",
            "simulation is fixed by the problem, at configurations/cld.yaml:5:1",
        ),
    ),
    Changed(
        "a study varies the threshold",
        "17_benchmark",
        [
            (
                "  cell_size: [2.5 mm, 5 mm, 10 mm]",
                ("  t: [70 keV, 1 MeV]\nparameters: {t: {sets: measurements.shower.threshold}}"),
            )
        ],
        expected=Refused(
            "problem-fixed",
            "studies/case.yaml:10:18",
            "measurements.shower.threshold belongs to the problem",
        ),
    ),
    Changed(
        "a study varies a detector constant of its own",
        "17_benchmark",
        [
            (
                "  cell_size: [2.5 mm, 5 mm, 10 mm]",
                "  gap: [1 mm, 2 mm]\nparameters: {gap: {sets: geometry.ECal_gap}}",
            )
        ],
        expected=Accepted(3, 6),
    ),
    Changed(
        "a cut in mm",
        "08_background",
        [
            (
                "    visible_cut: {min: 60 GeV, max: 200 GeV",
                "    visible_cut: {min: 60 mm, max: 200 mm",
            )
        ],
        expected=Refused(
            "unit-wrong",
            "studies/case.yaml:30:17",
            ("measurements.selection.min_visible takes a value in GeV, and visible_cut is in mm"),
        ),
    ),
    Changed(
        "steeringFile: a.py",
        "02_scan",
        [("measurements:\n", "simulation: {with: {steeringFile: a.py}}\nmeasurements:\n")],
        expected=Refused(
            "option-refused",
            "studies/case.yaml:12:21",
            (
                "simulation.steeringFile: --steeringFile is not supported: ddsim"
                " executes it as Python, which can change anything k4opt sets"
            ),
        ),
    ),
    Changed(
        "vertexOffset: 1",
        "02_scan",
        [("measurements:\n", "simulation: {with: {vertexOffset: 1}}\nmeasurements:\n")],
        expected=Refused(
            "option-refused", "studies/case.yaml:12:21", "vertexOffset changes the events"
        ),
    ),
    Changed(
        "ui.commandsConfigure: x",
        "02_scan",
        [("measurements:\n", "simulation: {with: {ui.commandsConfigure: x}}\nmeasurements:\n")],
        expected=Refused(
            "option-refused",
            "studies/case.yaml:12:21",
            ("ui.commandsConfigure runs commands of Geant4, which can change anything k4Opt sets"),
        ),
    ),
    Changed(
        "a file named as text",
        "02_scan",
        [
            (
                "measurements:\n",
                ("simulation: {with: {physics.pdgfile: models/net.onnx}}\nmeasurements:\n"),
            )
        ],
        expected=Accepted(1, 4),
    ),
    Changed(
        "as a file",
        "02_scan",
        [
            (
                "measurements:\n",
                ("simulation: {with: {physics.pdgfile: {file: models/net.onnx}}}\nmeasurements:\n"),
            )
        ],
        expected=Accepted(1, 4),
    ),
    Changed(
        "a parameter on a place the problem gives",
        "17_benchmark",
        [
            (
                (
                    "problem: problems/photon_direction.yaml\n"
                    "\n"
                    "seed: 42\n"
                    "events_per_point: 2000\n"
                    "\n"
                    "scan:\n"
                    "  cell_size: [2.5 mm, 5 mm, 10 mm]"
                ),
                (
                    "problem: problems/layers.yaml\n"
                    "\n"
                    "seed: 42\n"
                    "events_per_point: 2000\n"
                    "\n"
                    "scan:\n"
                    "  l: [10, 20]\n"
                    "parameters: {l: {sets: geometry.Layers}}"
                ),
            )
        ],
        expected=Refused(
            "problem-fixed", "studies/case.yaml:10:18", "geometry.Layers is fixed by the problem"
        ),
    ),
    Changed(
        "a parameter that is not varied",
        "17_benchmark",
        [
            (
                (
                    "problem: problems/photon_direction.yaml\n"
                    "\n"
                    "seed: 42\n"
                    "events_per_point: 2000\n"
                    "\n"
                    "scan:\n"
                    "  cell_size: [2.5 mm, 5 mm, 10 mm]"
                ),
                (
                    "problem: problems/layers.yaml\n"
                    "\n"
                    "seed: 42\n"
                    "events_per_point: 2000\n"
                    "\n"
                    "scan:\n"
                    "  cell_size: [2.5 mm, 5 mm, 10 mm]\n"
                    "parameters: {g: {sets: geometry.Gap, value: 1 mm}}"
                ),
            )
        ],
        expected=Refused(
            "problem-fixed",
            "studies/case.yaml:10:18",
            "g changes geometry.Gap in every candidate, which changes the problem",
        ),
    ),
    Changed(
        "a background given twice",
        "08_background",
        [
            (
                "    with: {signal: zh, backgrounds: [zz, ww",
                "    with: {signal: zh, backgrounds: [zz, ww, zz",
            )
        ],
        expected=Refused(
            "points-mixed",
            "studies/case.yaml:25:24",
            "zz at sqrt_s: 240 GeV is given twice to backgrounds",
        ),
    ),
    Changed(
        "constant formula under a problem: 3 mm",
        "17_benchmark",
        [],
        add=("parameters: {mine: {formula: 3 mm, sets: geometry.Gap}, other: {value: 1 mm}}\n"),
        expected=Refused(
            "formula-invalid", "studies/case.yaml:10:21", "the formula of mine uses no parameter"
        ),
    ),
    Changed(
        "constant formula under a problem: 0 * other + 3 mm",
        "17_benchmark",
        [],
        add=(
            "parameters: {mine: {formula: 0 * other + 3 mm, sets: geometry.Gap},"
            " other: {value: 1 mm}}\n"
        ),
        expected=Refused(
            "problem-fixed",
            "studies/case.yaml:10:48",
            ("mine changes geometry.Gap in every candidate, which changes the problem"),
        ),
    ),
    Changed(
        "one modified detector, as a scan of one value",
        "17_benchmark",
        [
            (
                "  cell_size: [2.5 mm, 5 mm, 10 mm]",
                "  gap: [3 mm]\nparameters: {gap: {sets: geometry.Gap}}",
            )
        ],
        expected=Accepted(3, 3),
    ),
    Changed(
        "no seed, only reconstruction",
        "11_reconstruction",
        [("seed: 1\n", "")],
        expected=Refused(
            "key-missing",
            "studies/case.yaml:6:3",
            ("events of pions are reconstructed here with random numbers, and seed: is missing"),
        ),
    ),
    Changed(
        "a compound unit",
        "04_constrained",
        [],
        expected=Accepted(
            16,
            688,
            [
                (
                    "44% of the events of each candidate are read by no objective or"
                    " constraint (photons at energy: 2 GeV, theta: {min: 65 deg, max: 75"
                    " deg}; photons at energy: 5 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 10 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 20 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 50 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 100 GeV, theta: {min: 65 deg, max: 75 deg};"
                    " photons at energy: 150 GeV, theta: {min: 65 deg, max: 75 deg})"
                )
            ],
        ),
    ),
    Changed(
        "a compound unit, misspelt",
        "04_constrained",
        [
            (
                (
                    "    - {metric: resolution.stochastic_term, at: {theta: {min: 85"
                    " deg, max: 95 deg}}, max: 18 % sqrt(GeV)"
                ),
                (
                    "    - {metric: resolution.stochastic_term, at: {theta: {min: 85"
                    " deg, max: 95 deg}}, max: 18 % GeV"
                ),
            )
        ],
        expected=Refused(
            "unit-wrong",
            "studies/case.yaml:29:85",
            "resolution.stochastic_term is measured in % sqrt(GeV), got '18 % GeV'",
        ),
    ),
    Changed(
        "a strategy that knows no steps",
        "13_strategy",
        [
            (
                "    vertex_radius: {min: 12 mm, max: 20 mm",
                "    vertex_radius: {min: 12 mm, max: 20 mm, step: 1 mm",
            )
        ],
        expected=Refused(
            "class-invalid",
            "studies/case.yaml:25:5",
            ("Compass does not say that it can handle a list or steps for vertex_radius"),
        ),
    ),
]

WRITTEN = [
    Written(
        "signal and backgrounds at two energies",
        (
            "k4opt: 1\n"
            "include: configurations/cld.yaml\n"
            "samples:\n"
            "  zh_240: {generated: a.hepmc, at: {sqrt_s: 240 GeV}, properties:"
            " {cross_section: 0.2 pb}}\n"
            "  zh_365: {generated: b.hepmc, at: {sqrt_s: 365 GeV}, properties:"
            " {cross_section: 0.12 pb}}\n"
            "  ww_240: {generated: c.hepmc, at: {sqrt_s: 240 GeV}, properties:"
            " {cross_section: 16.4 pb}}\n"
            "  ww_365: {generated: d.hepmc, at: {sqrt_s: 365 GeV}, properties:"
            " {cross_section: 10.7 pb}}\n"
            "  zz_240: {generated: e.hepmc, at: {sqrt_s: 240 GeV}, properties:"
            " {cross_section: 1.36 pb}}\n"
            "measurements:\n"
            "  sel:\n"
            "    use: measurements/selection.py:Significance\n"
            "    with: {signal: [zh_240, zh_365], backgrounds: [ww_240, ww_365,"
            " zz_240], pfos: P, min_visible: 1 GeV}\n"
            "seed: 1\n"
            "events_per_point: 100\n"
        ),
        Accepted(
            5,
            5,
            [
                (
                    "sel: backgrounds has not the same number of samples everywhere: 2"
                    " at sqrt_s: 240 GeV; 1 at sqrt_s: 365 GeV"
                )
            ],
        ),
    ),
    Written(
        "a background at one energy only",
        (
            "k4opt: 1\n"
            "include: configurations/cld.yaml\n"
            "samples:\n"
            "  zh_240: {generated: a.hepmc, at: {sqrt_s: 240 GeV}, properties:"
            " {cross_section: 0.2 pb}}\n"
            "  zh_365: {generated: b.hepmc, at: {sqrt_s: 365 GeV}, properties:"
            " {cross_section: 0.12 pb}}\n"
            "  ww_240: {generated: c.hepmc, at: {sqrt_s: 240 GeV}, properties:"
            " {cross_section: 16.4 pb}}\n"
            "  ww_365: {generated: d.hepmc, at: {sqrt_s: 365 GeV}, properties:"
            " {cross_section: 10.7 pb}}\n"
            "  zz_240: {generated: e.hepmc, at: {sqrt_s: 240 GeV}, properties:"
            " {cross_section: 1.36 pb}}\n"
            "measurements:\n"
            "  sel:\n"
            "    use: measurements/selection.py:Significance\n"
            "    with: {signal: [zh_240, zh_365], backgrounds: [ww_240, zz_240],"
            " pfos: P, min_visible: 1 GeV}\n"
            "seed: 1\n"
            "events_per_point: 100\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:12:38",
            "signal is at sqrt_s: 365 GeV, and backgrounds has 240 GeV",
        ),
    ),
    Written(
        "cross section in at",
        (
            "k4opt: 1\n"
            "include: configurations/cld.yaml\n"
            "samples:\n"
            "  zh_240: {generated: a.hepmc, at: {sqrt_s: 240 GeV}, properties:"
            " {cross_section: 0.2 pb}}\n"
            "  zh_365: {generated: b.hepmc, at: {sqrt_s: 365 GeV}, properties:"
            " {cross_section: 0.12 pb}}\n"
            "  ww_240: {generated: c.hepmc, at: {sqrt_s: 240 GeV, cross_section:"
            " 16.4 pb}}\n"
            "  ww_365: {generated: d.hepmc, at: {sqrt_s: 365 GeV}, properties:"
            " {cross_section: 10.7 pb}}\n"
            "  zz_240: {generated: e.hepmc, at: {sqrt_s: 240 GeV}, properties:"
            " {cross_section: 1.36 pb}}\n"
            "measurements:\n"
            "  sel:\n"
            "    use: measurements/selection.py:Significance\n"
            "    with: {signal: [zh_240, zh_365], backgrounds: [ww_240, ww_365,"
            " zz_240], pfos: P, min_visible: 1 GeV}\n"
            "seed: 1\n"
            "events_per_point: 100\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:12:38",
            (
                "ww_240 at sqrt_s: 240 GeV, cross_section: 16.4 pb is given to"
                " backgrounds, but no signal goes with it"
            ),
        ),
    ),
    Written(
        "one calibration energy at each angle",
        (
            "k4opt: 1\n"
            "include: configurations/cld.yaml\n"
            "samples:\n"
            "  g: {particle: gamma, energy: [1 GeV, 5 GeV, 10 GeV], theta: [90"
            " deg, 20 deg]}\n"
            "  cal: {particle: e-, energy: 20 GeV, theta: [90 deg, 20 deg]}\n"
            "measurements:\n"
            "  r:\n"
            "    use: measurements/fit.py:CalibratedFit\n"
            "    with: {showers: g, electrons: {sample: cal, every: energy},"
            " hits: H}\n"
            "seed: 1\n"
            "events_per_point: 2000\n"
        ),
        Accepted(
            8, 8, ["r: electrons is used for every energy", "r: showers is gamma, electrons is e-"]
        ),
    ),
    Written(
        "calibration without a value for one angle",
        (
            "k4opt: 1\n"
            "include: configurations/cld.yaml\n"
            "samples:\n"
            "  g: {particle: gamma, energy: [1 GeV, 5 GeV, 10 GeV], theta: [90"
            " deg, 20 deg]}\n"
            "  cal: {particle: e-, energy: 20 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  r:\n"
            "    use: measurements/fit.py:CalibratedFit\n"
            "    with: {showers: g, electrons: {sample: cal, every: energy},"
            " hits: H}\n"
            "seed: 1\n"
            "events_per_point: 2000\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:9:24",
            "showers is at theta: 20 deg, and electrons has 90 deg",
        ),
    ),
    Written(
        "said to serve all angles",
        (
            "k4opt: 1\n"
            "include: configurations/cld.yaml\n"
            "samples:\n"
            "  g: {particle: gamma, energy: [1 GeV, 5 GeV, 10 GeV], theta: [90"
            " deg, 20 deg]}\n"
            "  cal: {particle: e-, momentum: 20 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  r:\n"
            "    use: measurements/fit.py:CalibratedFit\n"
            "    with: {showers: g, electrons: {sample: cal, every: [theta,"
            " energy, momentum]}, hits: H}\n"
            "seed: 1\n"
            "events_per_point: 2000\n"
        ),
        Accepted(
            7,
            7,
            [
                "r: electrons is used for every energy and momentum and theta",
                "r: showers is gamma, electrons is e-",
            ],
        ),
    ),
    Written(
        "the measured photons as calibration",
        (
            "k4opt: 1\n"
            "include: configurations/cld.yaml\n"
            "samples:\n"
            "  g: {particle: gamma, energy: [1 GeV, 5 GeV, 10 GeV], theta: [90"
            " deg, 20 deg]}\n"
            "  cal: {particle: e-, energy: 20 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  r:\n"
            "    use: measurements/fit.py:CalibratedFit\n"
            "    with: {showers: g, electrons: {sample: g, at: {energy: 10 GeV},"
            " every: energy}, hits: H}\n"
            "seed: 1\n"
            "events_per_point: 2000\n"
        ),
        Accepted(
            6,
            6,
            [
                "r: electrons is used for every energy",
                "r: showers and electrons read the same events",
                "no measurement reads cal, so its events are not made",
            ],
        ),
    ),
    Written(
        "cut on one half of a fit",
        (
            "k4opt: 1\n"
            "include: configurations/cld.yaml\n"
            "samples:\n"
            "  g: {particle: gamma, energy: [1 GeV, 5 GeV, 10 GeV], theta: [90"
            " deg, 20 deg]}\n"
            "  h: {particle: gamma, energy: 50 GeV, theta: [90 deg, 20 deg]}\n"
            "  cal: {particle: e-, energy: 20 GeV, theta: [90 deg, 20 deg]}\n"
            "measurements:\n"
            "  r:\n"
            "    use: measurements/fit.py:CalibratedFit\n"
            "    with: {showers: [g, h], electrons: {sample: cal, every:"
            " energy}, hits: H}\n"
            "seed: 1\n"
            "events_per_point: 2000\n"
            "parameters: {cut: {sets: samples.h.simulation.physics.rangecut}}\n"
            "scan: {cut: [0.1 mm, 1 mm]}\n"
        ),
        Refused(
            "points-mixed",
            "studies/case.yaml:10:12",
            (
                "showers combines g and h, which differ in"
                " simulation.physics.rangecut: not given, the parameter cut"
            ),
        ),
    ),
    Written(
        "phi and energy not named",
        HEAD
        + (
            "samples:\n"
            "  jet: {particle: pi-, energy: [10 GeV, 50 GeV], theta: [90 deg, 40"
            " deg, 20 deg], phi: [0 deg, 90 deg], vertex: [0 mm, 0 mm, 0 mm]}\n"
            "  em: {particle: e-, energy: 20 GeV, theta: [90 deg, 40 deg, 20"
            " deg]}\n"
            "  had: {particle: proton, energy: [10 GeV, 50 GeV], theta: [90 deg,"
            " 40 deg, 20 deg]}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:TwoCal\n"
            "    with: {jets: jet, em: em, had: had, h: H}\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:12:23",
            "jets is at phi: 0 deg, and em has {min: 0 deg, max: 360 deg}",
        ),
    ),
    Written(
        "phi and energy not named, named",
        HEAD
        + (
            "samples:\n"
            "  jet: {particle: pi-, energy: [10 GeV, 50 GeV], theta: [90 deg, 40"
            " deg, 20 deg], phi: [0 deg, 90 deg], vertex: [0 mm, 0 mm, 0 mm]}\n"
            "  em: {particle: e-, energy: 20 GeV, theta: [90 deg, 40 deg, 20"
            " deg]}\n"
            "  had: {particle: proton, energy: [10 GeV, 50 GeV], theta: [90 deg,"
            " 40 deg, 20 deg]}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:TwoCal\n"
            "    with: {jets: jet, em: {sample: em, every: [energy, phi]}, had:"
            " {sample: had, every: phi}, h: H}\n"
        ),
        Accepted(
            21,
            21,
            [
                "m: em is used for every energy and phi",
                "m: jets is pi-, em is e-",
                "m: had is used for every phi",
                "m: jets is pi-, had is proton",
            ],
        ),
    ),
    Written(
        "one hadron energy missing",
        HEAD
        + (
            "samples:\n"
            "  jet: {particle: pi-, energy: [10 GeV, 50 GeV], theta: [90 deg, 40"
            " deg, 20 deg], phi: [0 deg, 90 deg], vertex: [0 mm, 0 mm, 0 mm]}\n"
            "  em: {particle: e-, energy: 20 GeV, theta: [90 deg, 40 deg, 20"
            " deg]}\n"
            "  had: {particle: proton, energy: 10 GeV, theta: [90 deg, 40 deg,"
            " 20 deg]}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:TwoCal\n"
            "    with: {jets: jet, em: {sample: em, every: [energy, phi]}, had:"
            " {sample: had, every: phi}, h: H}\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:12:63",
            "jets combines energy: 10 GeV; 50 GeV, but had combines 10 GeV",
        ),
    ),
    Written(
        "incomplete grid: 20 deg has other energies",
        HEAD
        + (
            "samples:\n"
            "  a: {particle: pi-, energy: [10 GeV, 50 GeV, 100 GeV], theta: 90"
            " deg}\n"
            "  b: {particle: pi-, energy: [5 GeV, 10 GeV], theta: 20 deg}\n"
            "  em: {particle: e-, energy: 20 GeV, theta: [90 deg, 20 deg]}\n"
            "  had: {particle: proton, energy: 10 GeV, theta: [90 deg, 20 deg]}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:TwoCal\n"
            "    with: {jets: [a, b], em: {sample: em, every: energy}, had:"
            " {sample: had, every: energy}, h: H}\n"
        ),
        Accepted(
            9,
            9,
            [
                "m: em is used for every energy",
                "m: jets is pi-, em is e-",
                "m: had is used for every energy",
                "m: jets is pi-, had is proton",
                (
                    "m: jets has not the same values of energy everywhere: 3 at theta:"
                    " 90 deg; 2 at theta: 20 deg"
                ),
            ],
        ),
    ),
    Written(
        "calibration at one of the combined angles",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: 10 GeV, theta: [90 deg, 20 deg]}\n"
            "  c: {particle: pi-, energy: 10 GeV, theta: 90 deg, stream: c}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:OverTheta\n"
            "    with: {s: s, c: c, h: H}\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:11:18",
            "s combines theta: 90 deg; 20 deg, but c has 90 deg",
        ),
    ),
    Written(
        "calibration at one of the combined angles, named",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: 10 GeV, theta: [90 deg, 20 deg]}\n"
            "  c: {particle: pi-, energy: 10 GeV, theta: 90 deg, stream: c}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:OverTheta\n"
            "    with: {s: s, c: {sample: c, every: theta}, h: H}\n"
        ),
        Accepted(3, 3, ["m: c is used for every theta"]),
    ),
    Written(
        "wrong axis in every",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: 10 GeV, theta: [90 deg, 20 deg]}\n"
            "  c: {particle: pi-, energy: 10 GeV, theta: 90 deg, stream: c}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:OverTheta\n"
            "    with: {s: s, c: {sample: c, every: [theta, thetta]}, h: H}\n"
        ),
        Refused(
            "reference-unknown", "studies/case.yaml:11:18", "every: thetta is no axis of s or c"
        ),
    ),
    Written(
        "another vertex and distribution",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: 10 GeV, theta: {min: 20 deg, max: 40"
            " deg}, distribution: uniform}\n"
            "  c: {particle: gamma, energy: 10 GeV, theta: {min: 20 deg, max: 40"
            " deg}, distribution: cos(theta)}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:OverTheta\n"
            "    with: {s: s, c: c, h: H}\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:11:18",
            "s has distribution: uniform, but c has cos(theta)",
        ),
    ),
    Written(
        "a leads",
        HEAD
        + (
            "samples:\n"
            "  old: {particle: pi-, energy: [10 GeV, 50 GeV], theta: 90 deg,"
            " stream: pions}\n"
            "  new: {particle: pi-, energy: [10 GeV, 50 GeV], theta: 90 deg,"
            " stream: pions, reconstruction: {with: {Pandora.X: 1}}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: old, b: new, p: P}\n"
        ),
        Accepted(
            4,
            2,
            [
                "m: old and new are made differently: reconstruction.Pandora.X",
                "m: a and b read the same events",
            ],
        ),
    ),
    Written(
        "b leads",
        HEAD
        + (
            "samples:\n"
            "  old: {particle: pi-, energy: [10 GeV, 50 GeV], theta: 90 deg,"
            " stream: pions}\n"
            "  new: {particle: pi-, energy: [10 GeV, 50 GeV], theta: 90 deg,"
            " stream: pions, reconstruction: {with: {Pandora.X: 1}}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:CompareB\n"
            "    with: {a: old, b: new, p: P}\n"
        ),
        Accepted(
            4,
            2,
            [
                "m: new and old are made differently: reconstruction.Pandora.X",
                "m: b and a read the same events",
            ],
        ),
    ),
    Written(
        "one side has more, a leads",
        HEAD
        + (
            "samples:\n"
            "  old: {particle: pi-, energy: [10 GeV, 50 GeV], theta: 90 deg,"
            " stream: pions}\n"
            "  new: {particle: pi-, energy: [10 GeV, 50 GeV, 100 GeV], theta: 90"
            " deg, stream: pions, reconstruction: {with: {Pandora.X: 1}}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: old, b: new, p: P}\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:11:20",
            (
                "new at particle: pi-, energy: 100 GeV, theta: 90 deg is given to b,"
                " but no a goes with it"
            ),
        ),
    ),
    Written(
        "one side has more, b leads",
        HEAD
        + (
            "samples:\n"
            "  old: {particle: pi-, energy: [10 GeV, 50 GeV], theta: 90 deg,"
            " stream: pions}\n"
            "  new: {particle: pi-, energy: [10 GeV, 50 GeV, 100 GeV], theta: 90"
            " deg, stream: pions, reconstruction: {with: {Pandora.X: 1}}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:CompareB\n"
            "    with: {a: old, b: new, p: P}\n"
        ),
        Refused(
            "points-unmatched",
            "studies/case.yaml:11:12",
            "b is at energy: 100 GeV, and a has 10 GeV; 50 GeV",
        ),
    ),
    Written(
        "the same events by accident",
        HEAD
        + (
            "samples:\n"
            "  old: {particle: pi-, energy: [10 GeV, 50 GeV], theta: 90 deg}\n"
            "  new: {particle: pi-, energy: [10 GeV, 50 GeV], theta: 90 deg,"
            " reconstruction: {with: {Pandora.X: 1}}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: old, b: new, p: P}\n"
        ),
        Refused(
            "events-shared",
            "studies/case.yaml:7:3",
            ("old and new ask for the same events at particle: pi-, energy: 10 GeV, theta: 90 deg"),
        ),
    ),
    Written(
        "conditions forgotten",
        HEAD
        + (
            "samples:\n"
            "  zh_240: {generated: zh_240.hepmc, properties: {cross_section: 1"
            " pb}}\n"
            "  zh_365: {generated: zh_365.hepmc, properties: {cross_section: 1"
            " pb}}\n"
            "  ww_240: {generated: ww_240.hepmc, properties: {cross_section: 1"
            " pb}}\n"
            "  ww_365: {generated: ww_365.hepmc, properties: {cross_section: 1"
            " pb}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/selection.py:Significance\n"
            "    with: {signal: [zh_240, zh_365], backgrounds: [ww_240, ww_365],"
            " pfos: P, min_visible: 1 GeV}\n"
        ),
        Refused(
            "points-ambiguous",
            "studies/case.yaml:13:38",
            (
                "signal gets zh_240 and zh_365, which differ only in their name:"
                " nothing says what of backgrounds belongs to which"
            ),
        ),
    ),
    Written(
        "condition under properties",
        HEAD
        + (
            "samples:\n"
            "  zh_240: {generated: zh_240.hepmc, properties: {cross_section: 1"
            " pb, sqrt_s: 240 GeV}}\n"
            "  zh_365: {generated: zh_365.hepmc, properties: {cross_section: 1"
            " pb, sqrt_s: 240 GeV}}\n"
            "  ww_240: {generated: ww_240.hepmc, properties: {cross_section: 1"
            " pb, sqrt_s: 240 GeV}}\n"
            "  ww_365: {generated: ww_365.hepmc, properties: {cross_section: 1"
            " pb, sqrt_s: 240 GeV}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/selection.py:Significance\n"
            "    with: {signal: [zh_240, zh_365], backgrounds: [ww_240, ww_365],"
            " pfos: P, min_visible: 1 GeV}\n"
        ),
        Refused(
            "sample-invalid",
            "studies/case.yaml:6:71",
            "samples.zh_240: sqrt_s says how the events were made",
        ),
    ),
    Written(
        "240GeV",
        HEAD
        + (
            "samples:\n"
            "  zh_240: {generated: zh_240.hepmc, at: {sqrt_s: 240GeV},"
            " properties: {cross_section: 1 pb}}\n"
            "  zh_365: {generated: zh_365.hepmc, at: {sqrt_s: 240GeV},"
            " properties: {cross_section: 1 pb}}\n"
            "  ww_240: {generated: ww_240.hepmc, at: {sqrt_s: 240GeV},"
            " properties: {cross_section: 1 pb}}\n"
            "  ww_365: {generated: ww_365.hepmc, at: {sqrt_s: 240GeV},"
            " properties: {cross_section: 1 pb}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/selection.py:Significance\n"
            "    with: {signal: [zh_240, zh_365], backgrounds: [ww_240, ww_365],"
            " pfos: P, min_visible: 1 GeV}\n"
        ),
        Refused(
            "number-invalid", "studies/case.yaml:6:42", "'240GeV' is not how a quantity is written"
        ),
    ),
    Written(
        "photons as hadrons",
        (
            "k4opt: 1\n"
            "title: Hadron resolution with ECAL and HCAL weights from events of"
            " their own\n"
            "include: configurations/cld.yaml\n"
            "\n"
            "samples:\n"
            "  pions:\n"
            "    particle: pi-\n"
            "    energy: [10 GeV, 50 GeV, 100 GeV]\n"
            "    theta: [{min: 85 deg, max: 95 deg}, {min: 65 deg, max: 75 deg}]\n"
            "    distribution: uniform\n"
            "  calibration:\n"
            "    particle: gamma\n"
            "    energy: 50 GeV\n"
            "    theta: [{min: 85 deg, max: 95 deg}, {min: 65 deg, max: 75 deg}]\n"
            "    distribution: uniform\n"
            "    stream: calibration\n"
            "    events_per_point: 10000\n"
            "\n"
            "measurements:\n"
            "  hadrons:\n"
            "    use: measurements/hadrons.py:HadronResolution\n"
            "    with:\n"
            "      hadrons: pions\n"
            "      calibration: {sample: calibration, every: energy}\n"
            "      ecal: ECalBarrelCollection\n"
            "      hcal: HCalBarrelCollection\n"
            "\n"
            "seed: 5\n"
            "events_per_point: 2000\n"
            "\n"
            "optimize:\n"
            "  parameters:\n"
            "    cell_size: {min: 2.5 mm, max: 20 mm}\n"
            "  objectives:\n"
            "    - {minimize: hadrons.resolution, at: {energy: 50 GeV, theta:"
            " {min: 85 deg, max: 95 deg}}}\n"
            "  strategy: optuna\n"
            "  trials: 20\n"
            "  confirm: {candidates: 3, events_factor: 10}\n"
        ),
        Refused(
            "check-failed",
            "studies/case.yaml:20:3",
            "hadrons: calibration is gamma, this measurement needs hadrons",
        ),
    ),
    Written(
        "same events, written differently, phi: {min: 0 deg, max: 360 deg}",
        HEAD
        + (
            "samples:\n"
            "  a: {particle: gamma, energy: 10 GeV, theta: 90 deg}\n"
            "  b: {particle: gamma, energy: 10 GeV, theta: 90 deg, phi: {min: 0"
            " deg, max: 360 deg}}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: a, b: b, p: P}\n"
        ),
        Refused(
            "events-shared",
            "studies/case.yaml:7:3",
            ("a and b ask for the same events at particle: gamma, energy: 10 GeV, theta: 90 deg"),
        ),
    ),
    Written(
        "same events, written differently, vertex: [0 mm, 0 mm, 0 mm]",
        HEAD
        + (
            "samples:\n"
            "  a: {particle: gamma, energy: 10 GeV, theta: 90 deg}\n"
            "  b: {particle: gamma, energy: 10 GeV, theta: 90 deg, vertex: [0"
            " mm, 0 mm, 0 mm]}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: a, b: b, p: P}\n"
        ),
        Refused(
            "events-shared",
            "studies/case.yaml:7:3",
            ("a and b ask for the same events at particle: gamma, energy: 10 GeV, theta: 90 deg"),
        ),
    ),
    Written(
        "same events, written differently, stream: 0",
        HEAD
        + (
            "samples:\n"
            "  a: {particle: gamma, energy: 10 GeV, theta: 90 deg}\n"
            "  b: {particle: gamma, energy: 10 GeV, theta: 90 deg, stream: 0}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: a, b: b, p: P}\n"
        ),
        Refused(
            "value-invalid",
            "studies/case.yaml:7:55",
            "samples.b.stream takes a name of letters, digits and _, got 0",
        ),
    ),
    Written(
        "the same on purpose",
        HEAD
        + (
            "samples:\n"
            "  a: {particle: gamma, energy: 10 GeV, theta: 90 deg, stream: s}\n"
            "  b: {particle: gamma, energy: 10 GeV, theta: 90 deg, stream: s}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: a, b: b, p: P}\n"
        ),
        Accepted(2, 1, ["m: a and b read the same events"]),
    ),
    Written(
        "overlapping blocks of a file",
        HEAD
        + (
            "samples:\n"
            "  a: {reconstructed: f.root, skip: 0}\n"
            "  b: {reconstructed: f.root, skip: 500}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: a, b: b, p: P}\n"
        ),
        Refused(
            "events-shared", "studies/case.yaml:7:3", "a and b ask for the same events in f.root"
        ),
    ),
    Written(
        "separate blocks",
        HEAD
        + (
            "samples:\n"
            "  a: {reconstructed: f.root, skip: 0}\n"
            "  b: {reconstructed: f.root, skip: 2000}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: a, b: b, p: P}\n"
        ),
        Accepted(2, 0, ["m: nothing says at which conditions a and b were made (at:)"]),
    ),
    Written(
        "a file as a setting, named as text",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: 10 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Model\n"
            "    with: {a: s, p: P, net: models/net.onnx}\n"
        ),
        Accepted(1, 1),
    ),
    Written(
        "a file as a setting",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: 10 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Model\n"
            "    with: {a: s, p: P, net: {file: models/net.onnx}}\n"
        ),
        Accepted(1, 1),
    ),
    Written(
        "files without conditions",
        (
            "k4opt: 1\n"
            "title: ZH against its backgrounds\n"
            "include: configurations/cld.yaml\n"
            "\n"
            "samples:\n"
            "  zh:\n"
            "    generated: /eos/experiment/fcc/example/zh.hepmc\n"
            "    properties: {cross_section: 0.2 pb, luminosity: 10.8 1/ab}\n"
            "    events_per_point: 20000\n"
            "  zz:\n"
            "    generated: /eos/experiment/fcc/example/zz.hepmc\n"
            "    properties: {cross_section: 1.36 pb}\n"
            "    events_per_point: 50000\n"
            "  ww:\n"
            "    generated: /eos/experiment/fcc/example/ww.hepmc\n"
            "    properties: {cross_section: 16.4 pb}\n"
            "    events_per_point: 200000\n"
            "\n"
            "measurements:\n"
            "  selection:\n"
            "    use: measurements/selection.py:Significance\n"
            "    with: {signal: zh, backgrounds: [zz, ww], pfos: PandoraPFOs,"
            " min_visible: 100 GeV}\n"
            "\n"
            "seed: 11\n"
            "\n"
            "parameters:\n"
            "  visible_cut: {sets: measurements.selection.min_visible, title:"
            " Cut on the visible energy}\n"
            "\n"
            "optimize:\n"
            "  parameters:\n"
            "    visible_cut: {min: 60 GeV, max: 200 GeV}\n"
            "  objectives:\n"
            "    - {maximize: selection.significance}\n"
            "  strategy: optuna\n"
            "  trials: 30\n"
        ),
        Accepted(
            3,
            6,
            [
                ("selection: nothing says at which conditions ww and zh and zz were made (at:)"),
                "visible_cut changes what selection measures, not the detector",
            ],
        ),
    ),
    Written(
        "inner search with two objectives",
        (
            "k4opt: 1\n"
            "title: ECAL cell size, each at its best Pandora threshold\n"
            "include: configurations/cld.yaml\n"
            "\n"
            "samples:\n"
            "  pions:\n"
            "    particle: pi0\n"
            "    momentum: 50 GeV\n"
            "    theta: {min: 80 deg, max: 100 deg}\n"
            "    distribution: uniform\n"
            "\n"
            "measurements:\n"
            "  separation:\n"
            "    use: measurements/particleflow.py:PhotonPairs\n"
            "    with: {pions: pions, pfos: PandoraPFOs, min_energy: 1 GeV}\n"
            "\n"
            "seed: 42\n"
            "events_per_point: 200\n"
            "\n"
            "optimize:\n"
            "  parameters:\n"
            "    cell_size: {min: 2.5 mm, max: 10 mm}\n"
            "  objectives:\n"
            "    - {maximize: separation.resolved}\n"
            "  strategy: optuna\n"
            "  trials: 8\n"
            "  inner:\n"
            "    parameters:\n"
            "      mip_threshold: [0.1, 0.5, 1, 2, 4]\n"
            "    objectives:\n"
            "      - {maximize: separation.resolved}\n"
            "      - {minimize: separation.resolved}\n"
            "    strategy: grid\n"
        ),
        Refused(
            "points-mixed",
            "studies/case.yaml:32:9",
            "separation.resolved is given twice as an objective",
        ),
    ),
    Written(
        "two particles, each with its calibration",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: [pi-, proton], energy: 10 GeV, theta: 90 deg}\n"
            "  c: {particle: [pi-, proton], energy: 10 GeV, theta: 90 deg,"
            " stream: c}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: s, b: c, p: P}\n"
        ),
        Accepted(4, 4),
    ),
    Written(
        "an axis only one side has",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: 10 GeV, theta: [30 deg, 90 deg],"
            " stream: s}\n"
            "  c: {particle: pi-, energy: 10 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: s, b: c, p: P}\n"
        ),
        Refused(
            "points-unmatched", "studies/case.yaml:11:18", "a is at theta: 30 deg, and b has 90 deg"
        ),
    ),
    Written(
        "the same with every",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: 10 GeV, theta: [30 deg, 90 deg],"
            " stream: s}\n"
            "  c: {particle: pi-, energy: 10 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: s, b: {sample: c, every: theta}, p: P}\n"
        ),
        Accepted(3, 3, ["m: b is used for every theta"]),
    ),
    Written(
        "1 GeV total energy of a proton",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: proton, energy: 1 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Alone\n"
            "    with: {a: s, p: P}\n"
        ),
        Accepted(1, 1),
    ),
    Written(
        "0.5 GeV proton",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: proton, energy: 0.5 GeV, theta: 90 deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Alone\n"
            "    with: {a: s, p: P}\n"
        ),
        Refused(
            "sample-invalid",
            "studies/case.yaml:6:25",
            ("energy is the total energy, and 0.5 GeV is not above the mass of proton"),
        ),
    ),
    Written(
        "energy interval of pions",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, energy: {min: 1 GeV, max: 5 GeV}, theta: 90"
            " deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Alone\n"
            "    with: {a: s, p: P}\n"
        ),
        Refused(
            "sample-invalid",
            "studies/case.yaml:6:22",
            "an interval of energy is not possible for pi-",
        ),
    ),
    Written(
        "momentum interval of pions",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: pi-, momentum: {min: 1 GeV, max: 5 GeV}, theta: 90"
            " deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Alone\n"
            "    with: {a: s, p: P}\n"
        ),
        Accepted(1, 1),
    ),
    Written(
        "energy interval of photons",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: gamma, energy: {min: 1 GeV, max: 5 GeV}, theta: 90"
            " deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Alone\n"
            "    with: {a: s, p: P}\n"
        ),
        Accepted(1, 1),
    ),
    Written(
        "two particles, one calibration",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: [pi-, proton], energy: 10 GeV, theta: 90 deg}\n"
            "  c: {particle: pi-, energy: 10 GeV, theta: 90 deg, stream: c}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: s, b: c, p: P}\n"
        ),
        Refused(
            "points-unmatched", "studies/case.yaml:11:18", "a is at particle: proton, and b has pi-"
        ),
    ),
    Written(
        "two particles, one calibration, named",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: [pi-, proton], energy: 10 GeV, theta: 90 deg}\n"
            "  c: {particle: pi-, energy: 10 GeV, theta: 90 deg, stream: c}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Compare\n"
            "    with: {a: s, b: {sample: c, every: particle}, p: P}\n"
        ),
        Accepted(3, 3, ["m: b is used for every particle", "m: a is pi-, proton, b is pi-"]),
    ),
    Written(
        "a curve over an axis the sample has",
        HEAD
        + (
            "samples:\n"
            "  s: {particle: mu-, momentum: {min: 1 GeV, max: 50 GeV}, theta: 90"
            " deg}\n"
            "measurements:\n"
            "  m:\n"
            "    use: measurements/toys.py:Curve\n"
            "    with: {a: s, p: P, momentum: [1 GeV, 10 GeV, 50 GeV]}\n"
        ),
        Refused(
            "input-invalid",
            "studies/case.yaml:10:24",
            "m.d is a curve along momentum, in which a has a value too",
        ),
    ),
]


@pytest.mark.parametrize("case", CHANGED, ids=lambda case: case.label)
def test_a_changed_example_study(root: Path, case: Changed) -> None:
    text = (root / "studies" / f"{case.study}.yaml").read_text()
    for old, new in case.changes:
        assert old in text, old
        text = text.replace(old, new, 1)
    assert outcome(root, text + case.add) == case.expected


@pytest.mark.parametrize("case", WRITTEN, ids=lambda case: case.label)
def test_a_study_written_for_one_question(root: Path, case: Written) -> None:
    assert outcome(root, case.text) == case.expected
