"""The particle ddsim fires has the momentum the problem gives (needs the Key4hep stack).

Reads the event truth of short simulations in a shell of silicon; skipped without ``ddsim``
or ``podio``.
"""

from __future__ import annotations

import importlib.util
import math
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from k4opt.ddsim import simulate
from k4opt.frozen import Json, freeze

pytestmark = pytest.mark.integration

SHELL = """<lccdd xmlns:compact="http://www.lcsim.org/schemas/compact/1.0">
  <info name="shell" title="a shell of silicon"
        author="" url="" status="" version="1"><comment/></info>
  <includes>
    <gdmlFile ref="${DD4hepINSTALL}/DDDetectors/compact/elements.xml"/>
    <gdmlFile ref="${DD4hepINSTALL}/DDDetectors/compact/materials.xml"/>
  </includes>
  <define>
    <constant name="world_side" value="1*m"/>
    <constant name="world_x" value="world_side/2"/>
    <constant name="world_y" value="world_side/2"/>
    <constant name="world_z" value="world_side/2"/>
    <constant name="tracker_region_zmax" value="10*cm"/>
    <constant name="tracker_region_rmax" value="10*cm"/>
  </define>
  <detectors>
    <detector id="1" name="Shell" type="DD4hep_CylindricalBarrelCalorimeter" readout="ShellHits">
      <dimensions inner_r="20*cm" outer_z="20*cm"/>
      <layer repeat="1"><slice material="Silicon" thickness="1*mm" sensitive="yes"/></layer>
    </detector>
  </detectors>
  <readouts>
    <readout name="ShellHits">
      <segmentation type="CartesianGridXY" grid_size_x="1*cm" grid_size_y="1*cm"/>
      <id>system:8,barrel:3,layer:8,slice:8,x:32:-16,y:-16</id>
    </readout>
  </readouts>
</lccdd>
"""


DIRECTION = {"distribution": "uniform", "theta": [80, 100], "phi": [0, 360], "unit": "deg"}
GEV = {"value": 1, "unit": "GeV"}


@pytest.fixture
def compact(tmp_path: Path) -> Path:
    if shutil.which("ddsim") is None or importlib.util.find_spec("podio") is None:
        pytest.skip("ddsim and podio from the Key4hep stack are required")
    path = tmp_path / "shell.xml"
    path.write_text(SHELL)
    return path


def _simulated(compact: Path, name: str, gun: dict[str, Any], options: dict[str, Json]) -> Path:
    """The file of two events of ``gun``, simulated beside ``compact``."""
    made = simulate(
        compact=compact,
        workdir=compact.parent / name,
        events=2,
        seed=1,
        particle_gun=freeze({"direction": DIRECTION} | gun, "gun", ValueError),
        options=options,
    )
    assert made.error is None, made.error
    return made.output


def _truth(path: Path) -> list[tuple[tuple[float, float, float], float, float]]:
    """Momentum, total energy and mass of the primary of each event of the EDM4hep file."""
    from podio.reading import get_reader

    found = []
    for frame in get_reader(str(path)).get("events"):
        (primary,) = [p for p in frame.get("MCParticles") if p.getGeneratorStatus() == 1]
        p = primary.getMomentum()
        found.append(((p.x, p.y, p.z), primary.getEnergy(), primary.getMass()))
    return found


def test_the_primary_has_the_momentum_given(compact: Path) -> None:
    guns: list[dict[str, Any]] = [
        {"particle": "gamma", "energy": GEV},
        {"particle": "proton", "momentum": GEV},
        {"particle": "pi0", "momentum": GEV},
    ]
    with ThreadPoolExecutor(len(guns)) as pool:
        files = pool.map(lambda gun: _simulated(compact, gun["particle"], gun, {}), guns)
        for gun, file in zip(guns, files, strict=True):
            primaries = _truth(file)
            assert len(primaries) == 2
            for momentum, energy, mass in primaries:
                assert math.hypot(*momentum) == pytest.approx(1, rel=1e-6), gun
                assert energy == pytest.approx(math.hypot(1, mass), rel=1e-6), gun


def test_two_physics_lists_get_the_same_primaries(compact: Path) -> None:
    gun = {"particle": "proton", "momentum": GEV}
    lists = ("FTFP_BERT", "QGSP_BIC")
    with ThreadPoolExecutor(len(lists)) as pool:
        files = pool.map(lambda n: _simulated(compact, n, gun, {"physics.list": n}), lists)
        first, second = map(_truth, files)
    assert first == second
    assert first[0] != first[1]  # each event another particle


def test_a_fixed_direction_is_fired_exactly(compact: Path) -> None:
    def direction(distribution: str) -> dict[str, Any]:
        return {"distribution": distribution, "theta": [30, 30], "phi": [90, 90], "unit": "deg"}

    names = ("uniform", "cos(theta)")
    guns = [{"particle": "gamma", "energy": GEV, "direction": direction(name)} for name in names]
    with ThreadPoolExecutor(len(guns)) as pool:
        for file in pool.map(lambda i: _simulated(compact, f"fixed{i}", guns[i], {}), range(2)):
            for momentum, _, _ in _truth(file):
                assert momentum == pytest.approx((0, 0.5, math.sqrt(0.75)), abs=1e-6)
