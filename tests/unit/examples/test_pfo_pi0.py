"""The example evaluator pfo.pi0 reading fake podio events: the truth matching that decides whether
each photon of a neutral pion is the main origin of a reconstructed photon of its own."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from k4opt.evaluation import EvaluationRequest, Status, conclude, load_evaluator, metric_units
from tests.support import simulation
from tests.support.evaluators import EXAMPLES
from tests.support.given import given

PFO_PI0 = f"{EXAMPLES / 'workspace' / 'evaluators' / 'pfo_pi0.py'}:PfoPi0"
COLLECTIONS = {"pfos": "PandoraPFOs", "particles": "MCParticles", "links": "RecoMCTruthLink"}


@dataclass(eq=False)
class Generated:
    index: int
    pdg: int = 22
    energy: float = 10.0
    status: int = 0
    parents: list[Generated] = field(default_factory=list)
    daughters: list[Generated] = field(default_factory=list)

    def getObjectID(self) -> Any:  # noqa: N802 - podio's spelling
        return SimpleNamespace(collectionID=1, index=self.index)

    def getPDG(self) -> int:  # noqa: N802
        return self.pdg

    def getEnergy(self) -> float:  # noqa: N802
        return self.energy

    def getGeneratorStatus(self) -> int:  # noqa: N802
        return self.status

    def isDecayedInTracker(self) -> bool:  # noqa: N802
        return False

    def getParents(self) -> list[Generated]:  # noqa: N802
        return self.parents

    def getDaughters(self) -> list[Generated]:  # noqa: N802
        return self.daughters


@dataclass(eq=False)
class Reconstructed:
    index: int
    pdg: int = 22
    energy: float = 10.0

    def getObjectID(self) -> Any:  # noqa: N802
        return SimpleNamespace(collectionID=2, index=self.index)

    def getPDG(self) -> int:  # noqa: N802
        return self.pdg

    def getEnergy(self) -> float:  # noqa: N802
        return self.energy


@dataclass
class Link:
    reconstructed: Reconstructed
    generated: Generated
    calorimeter: float  # the share of the reconstructed particle's calorimeter energy
    track: float = 0.0

    def getFrom(self) -> Reconstructed:  # noqa: N802
        return self.reconstructed

    def getTo(self) -> Generated:  # noqa: N802
        return self.generated

    def getWeight(self) -> float:  # noqa: N802 - as CLD's RecoMCTruthLinker encodes it
        return 10000 * int(1000 * self.calorimeter) + int(1000 * self.track)


def pion() -> tuple[Generated, Generated, Generated]:
    """A generated neutral pion and its two photons."""
    first, second = Generated(1), Generated(2)
    parent = Generated(0, pdg=111, status=1, daughters=[first, second])
    first.parents = second.parents = [parent]
    return parent, first, second


def event(
    generated: Sequence[Generated], pfos: Sequence[Reconstructed], links: Sequence[Link]
) -> simulation.Event:
    return simulation.Event(
        PandoraPFOs=simulation.Collection(pfos, "edm4hep::ReconstructedParticle"),
        MCParticles=simulation.Collection(generated, "edm4hep::MCParticle"),
        RecoMCTruthLink=simulation.Collection(
            links, "podio::Link<edm4hep::ReconstructedParticle,edm4hep::MCParticle>"
        ),
    )


def resolved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *events: simulation.Event) -> float:
    simulation.install_events(monkeypatch, events)
    reconstruction = tmp_path / "reco.edm4hep.root"
    reconstruction.write_bytes(b"fake")
    request = EvaluationRequest(
        collections=COLLECTIONS,
        inputs={"reconstruction": reconstruction},
    )
    evaluator = load_evaluator(PFO_PI0)(min_energy=1.0)
    result = conclude(given(evaluator, request).evaluate(), metric_units(evaluator) or {})
    assert result.status is Status.VALID
    (measured,) = [m for m in result.measurements if m.metric == "pi0.resolved"]
    return measured.value


def test_each_photon_the_main_origin_of_its_own_resolves_the_pion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent, first, second = pion()
    one, two = Reconstructed(0), Reconstructed(1)
    links = [Link(one, first, 0.9), Link(one, second, 0.1), Link(two, second, 0.8)]
    assert resolved(tmp_path, monkeypatch, event([parent, first, second], [one, two], links)) == 1


def test_a_link_without_calorimeter_energy_makes_no_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A track's energy alone links the second photon to a reconstructed photon: the photon gave it
    no calorimeter energy, so it is not its origin."""
    parent, first, second = pion()
    one, two = Reconstructed(0), Reconstructed(1)
    links = [Link(one, first, 0.9), Link(two, second, 0.0, track=1.0)]
    assert resolved(tmp_path, monkeypatch, event([parent, first, second], [one, two], links)) == 0


def test_two_photons_that_gave_as_much_make_no_main_origin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent, first, second = pion()
    one, two = Reconstructed(0), Reconstructed(1)
    links = [Link(one, first, 0.9), Link(two, first, 0.5), Link(two, second, 0.5)]
    assert resolved(tmp_path, monkeypatch, event([parent, first, second], [one, two], links)) == 0


def test_shares_that_add_up_to_as_much_are_a_tie_however_they_are_split(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """0.1 + 0.2 is not 0.3 in floating point; the shares are added as the link encodes them."""
    parent, first, second = pion()
    shower = Generated(3, pdg=11, parents=[second])
    one, two = Reconstructed(0), Reconstructed(1)
    # added as floats, the second photon's 0.1 + 0.2 would outweigh the first's 0.3, and the
    # pion would be resolved
    links = [
        Link(one, first, 0.9),
        Link(two, second, 0.1),
        Link(two, shower, 0.2),
        Link(two, first, 0.3),
    ]
    generated = [parent, first, second, shower]
    assert resolved(tmp_path, monkeypatch, event(generated, [one, two], links)) == 0


def test_a_shower_particle_counts_for_a_photon_through_any_of_its_parents(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parent, first, second = pion()
    elsewhere = Generated(3, pdg=11)  # an electron of no photon of the pion
    shower = Generated(4, pdg=11, parents=[elsewhere, second])
    mixed = Generated(5, pdg=11, parents=[first, second])  # of both photons: of neither alone
    one, two, three = Reconstructed(0), Reconstructed(1), Reconstructed(2)
    links = [Link(one, first, 0.9), Link(two, shower, 0.9), Link(three, mixed, 0.9)]
    generated = [parent, first, second, elsewhere, shower, mixed]
    assert resolved(tmp_path, monkeypatch, event(generated, [one, two, three], links)) == 1
    links = [Link(one, first, 0.9), Link(three, mixed, 0.9)]
    assert resolved(tmp_path, monkeypatch, event(generated, [one, three], links)) == 0
