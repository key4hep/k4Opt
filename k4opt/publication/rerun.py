"""What a rerun of a published study takes, as its software sheet says it: the steps in order, and
what they need that is not published."""

from __future__ import annotations

import re

from k4opt.execution.profiles import RELEASES
from k4opt.publication.sheet import PublishedRequirement, SoftwareSheet

_HOW_OPTIONS = {  # how a build's CMake options are had
    "published": "published here",
    "partial": "in part here; ask the author for the rest",
    "on request": "ask the author",
    "none": "not kept",
}


def rerun_missing(sheet: SoftwareSheet) -> list[str]:
    """What a rerun needs that is not published: an empty list says the steps can be followed from
    this publication alone."""
    missing = [
        r.label
        for r in sheet.requirements
        if not r.unused
        and r.access != "public"
        and r.id != "listing"
        and (r.kind != "environment" or r.used_by)
    ]
    return missing + [  # a build's source alone rebuilds it with other options
        f"{r.label} build options"
        for r in sheet.requirements
        if r.kind == "package"
        and not r.unused
        and r.facts.get("configuration") in ("partial", "on request")
    ]


def rerun_steps(sheet: SoftwareSheet) -> list[str]:
    """What a rerun takes, in order, from what the sheet says; never more than it knows."""
    steps = [_source(_requirement(sheet, "base"))]
    k4opt = _requirement(sheet, "k4opt")
    if k4opt is not None and k4opt.facts.get("commit"):
        at = f"Use k4opt at commit {str(k4opt.facts['commit'])[:12]}"
        if "uncommitted" in k4opt.identified:
            own = next((r for r in sheet.requirements if "k4opt's own checkout" in r.notes), None)
            how = _how_to_get(own) if own is not None else "not kept"
            at += f" with its local changes ({how})"
        steps.append(f"{at}.")
    for r in sheet.requirements:
        if r.unused:
            continue
        if r.kind == "package":
            start = f"at {r.facts['base']}" if r.facts.get("base") else "from its kept state"
            options = _HOW_OPTIONS.get(str(r.facts.get("configuration")), "not known")
            steps.append(
                f"Clone {r.label} {start}, apply its changes ({_how_to_get(r)}), build it with its "
                f"CMake options ({options}), put it in front of the stack with k4_local_repo, and "
                "check that MARLIN_DLL names the local library if it is a Marlin processor."
            )
        elif r.kind == "environment" and r.used_by:
            if r.access == "public":
                steps.append(
                    f"Recreate the Python environment a stage used ({r.identified}): pip install "
                    "-r its requirements.txt (published here)."
                )
            else:
                steps.append(
                    f"Recreate the Python environment a stage used ({r.identified}): its versions "
                    f"are not published ({_how_to_get(r)})."
                )
        elif r.kind == "geometry" and "kept" in r.identified:
            steps.append(f"Restore the geometry {r.label} ({_how_to_get(r)}) and set K4GEO to it.")
        elif r.kind == "evaluator" and _has_own_files(sheet, r):
            steps.append(f"Get the evaluator {r.label} ({_how_to_get(r)}).")
        elif r.kind == "code" and r.used_by:
            steps.append(f"Put {r.label} on PYTHONPATH ({_how_to_get(r)}).")
        elif r.kind == "steering" and not r.identified.startswith("the stack's own"):
            steps.append(f"Apply the changes to {r.label}'s job files ({_how_to_get(r)}).")
        elif r.kind == "input" and r.used_by:
            steps.append(f"Obtain {r.label} ({_how_to_get(r)}).")
    steps.append("Evaluate the candidate with k4opt evaluate and its parameters.")
    return steps


def _source(base: PublishedRequirement | None) -> str:
    """How the stack is set up: a release by its date, a nightly by what it says of itself."""
    release = None if base is None else base.facts.get("release")
    if base is None or release is None:
        return "Source the stack."
    if base.facts.get("heads") is None:  # which only a nightly has
        if not re.fullmatch(r"[\w.-]+", str(release), re.ASCII):  # it is put into a command
            return "Source the stack."
        return f"Source {base.label}: source {RELEASES} -r {release}."
    return f"Source the nightly: {base.label}."


def _requirement(sheet: SoftwareSheet, wanted: str) -> PublishedRequirement | None:
    return next((r for r in sheet.requirements if r.id == wanted), None)


def _how_to_get(r: PublishedRequirement) -> str:
    return {"public": "published here", "on request": "ask the author", "none": "not available"}[
        r.access
    ]


def _has_own_files(sheet: SoftwareSheet, r: PublishedRequirement) -> bool:
    """Whether an evaluator is its author's: published, or held back. Otherwise it is k4opt's."""
    return r.access != "public" or any(r.id in a.requirements for a in sheet.artifacts)
