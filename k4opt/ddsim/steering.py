"""What the ``ddsim`` of this Key4hep build offers: the names of its options, as
``ddsim --dumpSteeringFile`` lists them, and the physics lists of Geant4.

Asking ``ddsim`` takes seconds, so its answer is kept per build, in the user's cache, by the
build (``KEY4HEP_STACK``) and the executable it found (its path, size and time).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

DUMP_TIMEOUT = 300
"""Seconds that ``ddsim --dumpSteeringFile`` may take."""

_OPTION = re.compile(r"^SIM\.([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\s*=", re.M)

HADRONIC = (
    "FTFP_BERT",
    "FTFP_BERT_ATL",
    "FTFP_BERT_HP",
    "FTFP_BERT_TRV",
    "FTFP_INCLXX",
    "FTFP_INCLXX_HP",
    "FTFQGSP_BERT",
    "FTF_BIC",
    "LBE",
    "NuBeam",
    "QBBC",
    "QGSP_BERT",
    "QGSP_BERT_HP",
    "QGSP_BIC",
    "QGSP_BIC_AllHP",
    "QGSP_BIC_HP",
    "QGSP_BIC_HPT",
    "QGSP_FTFP_BERT",
    "QGSP_INCLXX",
    "QGSP_INCLXX_HP",
    "QGS_BIC",
    "Shielding",
    "ShieldingLEND",
    "ShieldingM",
)
"""The reference physics lists of Geant4, as its factory of physics lists names them."""
ELECTROMAGNETIC = (
    "",
    "_EM0",
    "_EMV",
    "_EMX",
    "_EMY",
    "_EMZ",
    "_LIV",
    "_PEN",
    "__GS",
    "__LE",
    "__SS",
    "_WVI",
)
"""What may follow one of :data:`HADRONIC`: another electromagnetic physics."""
PHYSICS_LISTS = tuple(f"{list_}{em}" for list_ in HADRONIC for em in ELECTROMAGNETIC)


def cache_directory() -> Path:
    """Where the options of each build are kept."""
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(os.path.abspath(cache)) / "k4opt" / "ddsim"


def options_of(ddsim: str) -> tuple[frozenset[str] | None, str]:
    """The names of the options of the executable ``ddsim``, ``None`` with why if they could not
    be found."""
    found = os.stat(ddsim)
    build = [os.environ.get("KEY4HEP_STACK", ""), os.path.realpath(ddsim), found.st_size]
    key = hashlib.sha256(json.dumps([*build, found.st_mtime_ns]).encode()).hexdigest()[:16]
    kept = cache_directory() / f"{key}.json"
    try:
        return frozenset(json.loads(kept.read_text(encoding="utf-8"))["options"]), ""
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        done = subprocess.run(
            [ddsim, "--dumpSteeringFile"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=DUMP_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, f"ddsim --dumpSteeringFile did not answer: {exc}"
    names = sorted(set(_OPTION.findall(done.stdout)))
    if done.returncode != 0 or not names:
        said = (done.stderr.strip().splitlines() or ["no options"])[-1]
        return None, f"ddsim --dumpSteeringFile failed: {said}"
    try:
        kept.parent.mkdir(parents=True, exist_ok=True)
        staged = kept.with_name(f".{kept.name}.{os.getpid()}")
        staged.write_text(json.dumps({"build": build, "options": names}) + "\n", encoding="utf-8")
        staged.replace(kept)
    except OSError:
        pass  # asked again next time
    return frozenset(names), ""


__all__: Sequence[str] = ("PHYSICS_LISTS", "cache_directory", "options_of")
