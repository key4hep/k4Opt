"""Generated events are boosted by the crossing angle a problem gives (needs the Key4hep stack).

Reads the event truth of a short simulation of a HepMC file; skipped without ``ddsim`` or
``podio``.
"""

from __future__ import annotations

import importlib.util
import math
import shutil
from pathlib import Path

import pytest

from k4opt.ddsim import simulate
from tests.integration.ddsim.test_gun import SHELL

pytestmark = pytest.mark.integration

MASS = 0.1056583755
ENERGY = 45.6
EVENTS = """HepMC::Version 3.02.05
HepMC::Asciiv3-START_EVENT_LISTING
E 0 1 4
U GEV MM
P 1 0 11 0 0 {energy} {energy} 0.000511 4
P 2 0 -11 0 0 -{energy} {energy} 0.000511 4
V -1 0 [1,2]
P 3 -1 13 0 {momentum} 0 {energy} {mass} 1
P 4 -1 -13 0 -{momentum} 0 {energy} {mass} 1
HepMC::Asciiv3-END_EVENT_LISTING
"""


def test_the_beams_cross_at_the_angle_given(tmp_path: Path) -> None:
    if shutil.which("ddsim") is None or importlib.util.find_spec("podio") is None:
        pytest.skip("ddsim and podio from the Key4hep stack are required")
    from podio.reading import get_reader

    compact, generated = tmp_path / "shell.xml", tmp_path / "mumu.hepmc3"
    compact.write_text(SHELL)
    momentum = math.sqrt(ENERGY**2 - MASS**2)
    generated.write_text(EVENTS.format(energy=ENERGY, momentum=momentum, mass=MASS))
    made = simulate(
        compact=compact,
        workdir=tmp_path / "run",
        events=1,
        seed=1,
        input_file=generated,
        options={"crossingAngleBoost": 0.015},
    )
    assert made.error is None, made.error
    (event,) = get_reader(str(made.output)).get("events")
    muons = [p for p in event.get("MCParticles") if p.getGeneratorStatus() == 1]
    assert sorted(p.getPDG() for p in muons) == [-13, 13]
    total = [sum(getattr(p.getMomentum(), axis) for p in muons) for axis in "xyz"]
    # at rest before; two beams at 15 mrad to the axis give this momentum along x, and no other
    assert total == pytest.approx([2 * ENERGY * math.tan(0.015), 0, 0], abs=1e-4)
    energy = sum(p.getEnergy() for p in muons)
    assert math.sqrt(energy**2 - total[0] ** 2) == pytest.approx(2 * ENERGY, rel=1e-6)
