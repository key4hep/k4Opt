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

import pytest

from k4opt.ddsim import simulate
from k4opt.frozen import freeze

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


def _primaries(path: Path) -> list[tuple[float, float, float]]:
    """Momentum, total energy and mass of the primary of each event of the EDM4hep file."""
    from podio.reading import get_reader

    found = []
    for frame in get_reader(str(path)).get("events"):
        (primary,) = [p for p in frame.get("MCParticles") if p.getGeneratorStatus() == 1]
        p = primary.getMomentum()
        found.append((math.hypot(p.x, p.y, p.z), primary.getEnergy(), primary.getMass()))
    return found


def test_the_primary_has_the_momentum_given(tmp_path: Path) -> None:
    if shutil.which("ddsim") is None or importlib.util.find_spec("podio") is None:
        pytest.skip("ddsim and podio from the Key4hep stack are required")
    compact = tmp_path / "shell.xml"
    compact.write_text(SHELL)
    direction = {"distribution": "uniform", "theta": [80, 100], "phi": [0, 360], "unit": "deg"}

    def run(case: tuple[str, str]) -> list[tuple[float, float, float]]:
        particle, key = case
        gun = {"particle": particle, key: {"value": 1, "unit": "GeV"}, "direction": direction}
        made = simulate(
            compact=compact,
            workdir=tmp_path / particle,
            events=2,
            seed=1,
            particle_gun=freeze(gun, "gun", ValueError),
            options={},
        )
        assert made.error is None, made.error
        return _primaries(made.output)

    cases = [("gamma", "energy"), ("proton", "momentum"), ("pi0", "momentum")]
    with ThreadPoolExecutor(len(cases)) as pool:
        for (particle, _), primaries in zip(cases, pool.map(run, cases), strict=True):
            assert len(primaries) == 2
            for momentum, energy, mass in primaries:
                assert momentum == pytest.approx(1, rel=1e-6), particle
                assert energy == pytest.approx(math.hypot(1, mass), rel=1e-6), particle
