"""Publication component: studies as portable, read-only snapshots, and where to find them.

:func:`publish` writes a study that :func:`~k4opt.optimization.load_results` has read and checked
into a publication directory: a snapshot, the study's JSON form without any location
(:meth:`~k4opt.optimization.StudyResults.to_json`), named by its content and never changed, its
*software sheet* (:class:`SoftwareSheet`: what a rerun needs, in public), and the study's entry in
the directory's ``catalog.json``. What else its author approves of what the study kept
(:func:`offer`) is published beside them. The directory can be served as static
files (WebEOS, any web server) or copied anywhere; :func:`open_publication` reads it from a
directory or a URL alike, without Optuna, the study directory or the machine the study ran on.
See https://key4hep.github.io/k4Opt/guides/share-and-reproduce/.

Typical use::

    from k4opt.optimization import load_results
    from k4opt.publication import open_publication, publish

    publish(load_results("runs/cld-ecal-study"), "published/")

    publication = open_publication("https://k4opt-data.web.cern.ch")  # or "published/"
    for entry in publication.catalog().studies:
        study = publication.study(entry)  # a StudyResults, checked
"""

from k4opt.publication.artifacts import (
    BUDGET,
    NEEDS_ACCESS,
    Held,
    Offer,
    Piece,
    Release,
    offer,
    scan,
    sections,
)
from k4opt.publication.catalog import CATALOG_NAME, Catalog, CatalogEntry, Snapshot
from k4opt.publication.errors import (
    NothingPublishedError,
    PublicationError,
    PublicationUnavailableError,
)
from k4opt.publication.exposure import Finding, local_paths
from k4opt.publication.read import Publication, open_publication
from k4opt.publication.rerun import rerun_missing, rerun_steps
from k4opt.publication.sheet import (
    PublishedArtifact,
    PublishedFile,
    PublishedRequirement,
    SoftwareSheet,
)
from k4opt.publication.write import publish

__all__ = [
    "BUDGET",
    "CATALOG_NAME",
    "NEEDS_ACCESS",
    "Catalog",
    "CatalogEntry",
    "Finding",
    "Held",
    "NothingPublishedError",
    "Offer",
    "Piece",
    "Publication",
    "PublicationError",
    "PublicationUnavailableError",
    "PublishedArtifact",
    "PublishedFile",
    "PublishedRequirement",
    "Release",
    "Snapshot",
    "SoftwareSheet",
    "local_paths",
    "offer",
    "open_publication",
    "publish",
    "rerun_missing",
    "rerun_steps",
    "scan",
    "sections",
]
