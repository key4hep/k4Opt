"""Example evaluator ``pfo.pi0``: how often the particle flow reconstructs each of the two photons
of a neutral pion as a photon of its own, and how many photons it finds.

A complete, working evaluator that reads a reconstruction. It is not part of the k4opt package;
a problem names it (``implementation: evaluators/pfo_pi0.py:PfoPi0``)::

    k4opt optimize examples/workspace/studies/cld-pi0-grid.yaml --workers 12 \\
        --output runs/cld-pi0-grid

``stage = "reconstruction"``: k4opt runs the gun, ``ddsim`` and the reconstruction (``k4run``)
first. The evaluator reads the particle-flow objects (Pandora's), the generated particles and the
links between them, and keeps the events whose pion decayed into two photons, neither converted
in the tracker and each of at least ``min_energy``:

- ``reconstruction`` / ``pi0.resolved`` [1]: the fraction of these events in which each generated
  photon is the main origin of a reconstructed photon (PDG 22) of at least ``min_energy`` of its
  own. The main origin of a reconstructed photon is the generated photon that deposited most of
  its calorimeter energy, so split showers are not rewarded;
- ``reconstruction`` / ``pi0.photons`` [1]: the mean number of reconstructed photons of at least
  ``min_energy`` per event.

It measures the reconstruction as configured, not the cells alone: Pandora's settings were tuned
for CLD's cells. It is a demonstration, not a validated pi0 identification.
"""

from k4opt.evaluation import Collection, Evaluator, Metric, Quantity

PHOTON, PI0 = 22, 111  # PDG codes


def key(particle):
    """What identifies a particle within its event: its collection and its index in it."""
    identity = particle.getObjectID()
    return identity.collectionID, identity.index


def calorimeter_share(weight):
    """The share of a reconstructed particle's calorimeter energy that a generated particle
    deposited, in thousandths, as CLD's RecoMCTruthLinker encodes it in the link's weight:
    10000 * int(1000 * calorimeter share) + int(1000 * track share). Whole numbers, so that
    shares added up compare exactly: two photons that gave as much are a tie."""
    return int(weight) // 10000


def origins(particle, photons):
    """The photons of ``photons`` (by key) that ``particle`` descends from, through any of its
    parents: the showers' electrons that the simulation kept descend from their photon. One that
    descends from both photons of a pion is of neither alone."""
    found, seen, todo = set(), set(), [particle]
    while todo:
        each = todo.pop()
        if key(each) in seen:
            continue
        seen.add(key(each))
        if key(each) in photons:
            found.add(key(each))
        else:
            todo.extend(each.getParents())
    return found


def main_origin(shares):
    """The generated photon that gave a reconstructed photon most of its calorimeter energy, from
    the ``shares`` of each; ``None`` if none gave it any, or two gave it as much."""
    most = max(shares.values(), default=0)
    if most <= 0:
        return None
    first = [source for source, share in shares.items() if share == most]
    return first[0] if len(first) == 1 else None


class PfoPi0(Evaluator):
    name = "pfo.pi0"
    version = "1"
    title = "Photons resolved from neutral pions"
    about = (
        "Uses the pions that decayed into two photons, neither converted in the tracker and each "
        "of at least the minimum energy."
    )
    stage = "reconstruction"
    # the particle-flow objects the problem names; the generated particles and the links between
    # the two, which CLD's reconstruction writes under these names
    collections = {
        "pfos": Collection("ReconstructedParticle", about="Particle-flow objects"),
        "particles": Collection("MCParticle", default="MCParticles"),
        "links": Collection("Link<ReconstructedParticle,MCParticle>", default="RecoMCTruthLink"),
    }
    # a photon below this energy, generated or reconstructed, is not one of the pair asked about
    settings = {"min_energy": Quantity("GeV", about="Photons below this energy are left out")}
    metrics = {
        "pi0.resolved": Metric(
            "1",
            about="Share of these pions with a reconstructed photon for each of the two photons",
        ),
        "pi0.photons": Metric(
            "1", about="Mean number of reconstructed photons of at least the minimum energy"
        ),
    }

    def evaluate(self, request):
        threshold = request.settings["min_energy"]
        resolved, photons_found = [], []
        for event in self.events(request):
            primaries = [p for p in event.particles if p.getGeneratorStatus() == 1]
            if len(primaries) != 1 or primaries[0].getPDG() != PI0:
                self.fail("expected one generated neutral pion per event")
            photons = [d for d in primaries[0].getDaughters() if d.getPDG() == PHOTON]
            # the Dalitz decay (1.2 %) has no second photon, a photon that converted in the tracker
            # reaches the ECAL as an electron and a positron, and a photon below the threshold
            # cannot be found above it: none of these is the question of separation
            if (
                len(photons) != 2
                or any(p.isDecayedInTracker() for p in photons)
                or any(p.getEnergy() < threshold for p in photons)
            ):
                continue
            wanted = {key(p) for p in photons}
            found = [p for p in event.pfos if p.getPDG() == PHOTON and p.getEnergy() >= threshold]
            # the generated photon that gave each reconstructed photon most of its calorimeter
            # energy: a link of a track's energy alone gives it none, and a particle of both
            # photons' showers is of neither
            shares = {}
            for link in event.links:
                share = calorimeter_share(link.getWeight())
                sources = origins(link.getTo(), wanted)
                if share > 0 and len(sources) == 1:
                    by = shares.setdefault(key(link.getFrom()), {})
                    (source,) = sources
                    by[source] = by.get(source, 0) + share
            main = {main_origin(shares.get(key(p), {})) for p in found} - {None}
            # resolved: each generated photon is the main origin of a reconstructed photon of its
            # own; two fragments of one photon do not count, however many there are
            resolved.append(main == wanted)
            photons_found.append(len(found))
        if not resolved:
            self.invalid("no neutral pion decayed into two photons that reached the calorimeter")
        # a list of True and False becomes an efficiency, one of numbers their mean, each with its
        # uncertainty
        return {"pi0.resolved": resolved, "pi0.photons": photons_found}
