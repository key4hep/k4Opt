"""Internal: what makes two runs belong to one study, compared between a study and a session.

Whether a study may be resumed, and whether the record of a trial belongs to its study, are decided
by one comparison (:func:`compared`) of what must be equal: the problem's definition (but not its
name, titles or where its evaluators' classes are), the content of every file it names, each
binding's implementation (:func:`implementation`: its stage, class, source hash, declared metrics,
artifacts and roles), the unmodified geometry's fingerprint, the attribute each geometry destination
of the parameters resolves to and the content of the files its external references read, where each
value a parameter sets in a file of a stage lies (``edits``, present only where there are any), the
software it runs on (the build of the stack, the system and every variable not known to be
irrelevant, by its id) and the hash of k4opt's code. Locations are recorded and never compared, so a
study whose files moved resumes. :func:`digest` condenses the comparison, :func:`differences` says
what differs, and the revision warnings say what a hash leaves out (an evaluator checkout with
uncommitted changes, or at another commit).

The programs of the stack the stages run (ddsim, k4run) are compared apart
(:func:`program_differences`), by where their executable is (a release of the stack is told
apart by its path) as much as by its content and its interpreter, so that a refusal names the
program that differs, and must be the same for a study to resume and for each of its records.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Mapping
from typing import Any

from k4opt.frozen import freeze, same_json, thaw
from k4opt.optimization.errors import OptimizationError
from k4opt.problem.models import essential
from k4opt.revision import in_copy
from k4opt.software import Software, SoftwareError

_EVENT_FILE = re.compile(r"samples\.(?P<sample>[^.]+)\.[^.]+\.files\[(?P<index>\d+)\]")
"""The input a file that a sample's events are read from is, in an identity."""


def _contents(externals: object) -> object:
    """What the external references of a geometry read, without where the files are."""
    if not isinstance(externals, Mapping):
        return externals
    return {
        ref: {k: v for k, v in entry.items() if k != "path"} if isinstance(entry, Mapping) else None
        for ref, entry in externals.items()
    }


IMPLEMENTATION_PARTS = {
    "stage": "declares another stage than",
    "class": "was measured by another class than",
    "sha256": "ran other code than",
    "helpers": "ran other code than",
    "metrics": "declared other metrics or units than",
    "artifacts": "declared other artifacts than",
    "roles": "declared other inputs than",
    "files": "declared other files than",
}
"""What :func:`implementation` holds of an implementation, each as a record that differs from its
study in it is said to (``... the study's``)."""


def implementation(entry: object) -> dict[str, Any]:
    """What identifies the implementation of a binding, from what a record, a session's identity
    or ``study.json`` holds of it (:func:`k4opt.execution` ``implementations``, by binding): its
    ``stage``, the ``class`` the
    reference selects (one file may define several alike), the identity of its source
    (``sha256``, ``helpers``) and the units, artifacts, roles and files it declares (an instance can
    declare them otherwise), but not what it is in words (``description``). The one form
    every comparison of implementations uses: a resume, a trial's record against its study, a
    published study. Absent parts are ``None``."""
    held: Mapping[str, Any] = entry if isinstance(entry, Mapping) else {}
    source = held.get("source")
    source = source if isinstance(source, Mapping) else {}
    return {
        "stage": held.get("stage"),
        "class": held.get("class"),
        "sha256": source.get("sha256"),
        "helpers": source.get("helpers"),
        "metrics": held.get("metrics"),
        "artifacts": held.get("artifacts"),
        "roles": held.get("roles"),
        "files": held.get("files"),
    }


def compared(identity: Mapping[str, Any]) -> dict[str, Any]:
    """What must be equal for two runs to belong to one study, from an identity
    (:meth:`k4opt.execution.EvaluationSession.identity`, or ``study.json`` which holds one)."""
    try:
        return {
            # but for its name (the file name by default) and the titles: what a reader is shown
            "problem": essential(identity["problem"]["definition"]),
            "inputs": {
                label: {"bytes": entry.get("bytes"), "sha256": entry.get("sha256")}
                for label, entry in identity["inputs"].items()
            },
            "implementations": {
                binding: implementation(entry)
                for binding, entry in identity["implementations"].items()
            },
            "geometry": {
                "fingerprint": identity["geometry"]["fingerprint"],
                # paths relative to the geometry's root: content, not where it is
                "targets": identity["geometry"]["targets"],
                "externals": _contents(identity["geometry"]["externals"]),
            },
            # by its id, and what a published study keeps of it: its build and system
            "software": {key: identity["software"][key] for key in ("id", "build", "system")},
            "k4opt": identity["k4opt"]["sha256"],
            # files relative to the directory a stage runs a copy of: content, not where it is
            **({"edits": identity["edits"]} if identity.get("edits") else {}),
            # what every candidate is evaluated with, a study's: its events and seed
            "statistics": identity.get("statistics"),
        }
    except (KeyError, TypeError, AttributeError) as exc:
        raise OptimizationError(f"a study identity lacks {exc}") from None


def files_read(identity: Mapping[str, Any]) -> dict[str, int]:
    """How many files the events of each sample read from ``files`` are taken of, in
    ``identity``."""
    found = filter(None, map(_EVENT_FILE.fullmatch, identity["inputs"]))
    return dict(Counter(match["sample"] for match in found))


def with_files(identity: Mapping[str, Any], files: Mapping[str, int]) -> dict[str, Any]:
    """``identity`` with the first ``files`` of each sample's event files: a check of a trial
    reads on in later ones than the study did."""
    inputs = {
        label: entry
        for label, entry in identity["inputs"].items()
        if (match := _EVENT_FILE.fullmatch(label)) is None
        or int(match["index"]) < files.get(match["sample"], 0)
    }
    return {**identity, "inputs": inputs}


def measured(
    identity: Mapping[str, Any],
    candidate: Mapping[str, Any],
    replicate: int,
    events: Mapping[str, int],
    files: Mapping[str, int],
) -> str:
    """SHA-256 of the values of ``candidate`` and what it is measured by, in ``identity``: the
    :func:`compared` parts but for the software, k4opt's code and the statistics, with as many
    event files as the study read (``files``); and of what keeps a check off the events of the
    study: the ``replicate`` it is, and the ``events`` the study used of each file sample. A check
    of a trial must have the study's."""
    parts = compared(with_files(identity, files))
    kept = {k: v for k, v in parts.items() if k not in ("software", "k4opt", "statistics")}
    # a record read is frozen
    new = {"candidate": candidate, "replicate": replicate, "events": events}
    plain = thaw(freeze({**kept, **new}, "a check", OptimizationError))
    text = json.dumps(plain, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def ran_on(identity: Mapping[str, Any]) -> tuple[str, str]:
    """What ``identity`` ran on, by their ids: the software and k4opt's code."""
    return str(identity["software"]["id"]), str(identity["k4opt"]["sha256"])


OTHER_STACK = (
    ". The software stack is not the study's either, and may have brought this: set up the "
    "one it ran on (k4opt study show DIR --needs)"
)


def other_software(then: tuple[str, str], now: tuple[str, str]) -> list[str]:
    """What to warn of where a check runs on something else (:func:`ran_on`) than the study."""
    says = (
        "the check runs on another software stack than the study did",
        "k4opt's code changed since the study ran",
    )
    return [text for text, old, new in zip(says, then, now, strict=True) if old != new]


def _differ(then: object, now: object) -> bool:
    return not same_json(then, now)


def digest(identity: Mapping[str, Any]) -> str:
    """SHA-256 of the :func:`compared` parts of ``identity``: equal digests, one study."""
    text = json.dumps(compared(identity), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def unhashed(identity: Mapping[str, Any]) -> list[str]:
    """Why an identity cannot identify a study: evaluators without a source hash, or whose hash
    is not known to be that of the code that runs (``executed``), or a file the problem names
    that could not be read."""
    reasons = []
    for name, entry in identity["implementations"].items():
        source = entry["source"]
        if not source.get("sha256"):
            reasons.append(
                f"evaluator {name!r} has no source hash: its module was imported before "
                "load_evaluator could hash it, or is no source file on disk (a class defined "
                "in a notebook, a module in a ZIP archive), so load it with load_evaluator in a "
                "new process, from a source file"
            )
        elif source.get("executed") is not True:
            reasons.append(
                f"evaluator {name!r}: the code it runs is not known to be the source its hash "
                "names (an import hook imported it, or a module it imports, perhaps from a cached "
                ".pyc), so load it from source files Python's path finder imports, or as "
                "FILE.py:Class"
            )
    reasons += [
        f"{label}: {entry['path']} cannot be read"
        for label, entry in identity["inputs"].items()
        if not entry.get("sha256")
    ]
    return reasons


def differences(study: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """What differs between the study's identity and the current one, each said for a person;
    none exactly when their :func:`digest` is the same. Every part is compared as JSON
    (:func:`~k4opt.frozen.same_json`), as the digest sees it: ``True``, ``1`` and ``1.0`` are
    three values (an evaluator may read a setting differently by its type)."""
    then, now_ = compared(study), compared(current)
    found = []
    if _differ(then["statistics"], now_["statistics"]):
        found.append(
            f"the study's events or seed changed (it evaluates its candidates with "
            f"{then['statistics']!r}, not {now_['statistics']!r})"
        )
    if _differ(then["problem"], now_["problem"]):
        keys = dict.fromkeys([*then["problem"], *now_["problem"]])
        changed = [k for k in keys if _differ(then["problem"].get(k), now_["problem"].get(k))]
        found.append(f"the problem's {', '.join(changed)} changed")
    for label in dict.fromkeys([*then["inputs"], *now_["inputs"]]):
        if label not in now_["inputs"]:
            found.append(f"the problem no longer names {label}")
        elif label not in then["inputs"]:
            found.append(f"the problem names {label}, which the study did not read")
        elif _differ(then["inputs"][label], now_["inputs"][label]):
            path = current["inputs"][label]["path"]
            found.append(f"{label}: {path} is not the file the study read (other bytes)")
    old_implementations, new_implementations = then["implementations"], now_["implementations"]
    if set(old_implementations) != set(new_implementations):
        bound, then_bound = list(new_implementations), list(old_implementations)
        found.append(f"the problem binds the evaluators {bound}, not {then_bound}")
    else:
        for name, old in old_implementations.items():
            new, entry = new_implementations[name], current["implementations"][name]
            if _differ(old["stage"], new["stage"]):
                found.append(
                    f"evaluator {name!r} declares the stage {new['stage']!r}, not {old['stage']!r}"
                )
            elif _differ(old["class"], new["class"]):
                found.append(
                    f"evaluator {name!r} is measured by the class {new['class']}, not "
                    f"{old['class']}"
                )
            elif _differ(old["sha256"], new["sha256"]):
                found.append(f"evaluator {name!r}: {entry['source'].get('path')} changed")
            elif _differ(old["helpers"], new["helpers"]):
                then_, now_helpers = old["helpers"] or {}, new["helpers"] or {}
                changed = [
                    module
                    for module in dict.fromkeys([*then_, *now_helpers])
                    if _differ(then_.get(module), now_helpers.get(module))
                ]
                found.append(
                    f"evaluator {name!r}: the modules {entry['source'].get('path')} imports "
                    f"changed: {', '.join(changed)}"
                )
            elif _differ(old["metrics"], new["metrics"]):
                found.append(
                    f"evaluator {name!r} declares other metrics or units: "
                    f"{new['metrics']}, not {old['metrics']}"
                )
            elif _differ(old["artifacts"], new["artifacts"]):
                found.append(
                    f"evaluator {name!r} declares other artifacts: "
                    f"{new['artifacts']}, not {old['artifacts']}"
                )
            elif _differ(old["roles"], new["roles"]):
                found.append(
                    f"evaluator {name!r} declares other inputs: {new['roles']}, not {old['roles']}"
                )
            elif _differ(old["files"], new["files"]):
                found.append(
                    f"evaluator {name!r} declares other files: {new['files']}, not {old['files']}"
                )
    if _differ(then["geometry"]["fingerprint"], now_["geometry"]["fingerprint"]):
        found.append("the geometry the candidates start from changed (another fingerprint)")
    if _differ(then["geometry"]["targets"], now_["geometry"]["targets"]):
        found.append("the parameters set other attributes of the geometry")
    if _differ(then.get("edits"), now_.get("edits")):
        found.append(
            "the parameters set other values in the files of the stages, or those values are "
            "elsewhere in them or hold other values now"
        )
    old, new = then["geometry"]["externals"], now_["geometry"]["externals"]
    for ref in dict.fromkeys([*old, *new]):
        if _differ(old.get(ref), new.get(ref)):
            path = (current["geometry"]["externals"].get(ref) or {}).get("path")
            found.append(
                f"the geometry's reference {ref} does not read the files the study read (it "
                f"reads {path or 'no file'} now)"
            )
    if _differ(then["software"], now_["software"]):
        found.append(_software_difference(study, current))
    if _differ(then["k4opt"], now_["k4opt"]):
        found.append(
            "k4opt's code changed; run the study from the code it was made with (a checkout of "
            "its own for a long campaign)"
        )
    if not found and not same_json(then, now_):  # what the digest tells apart, said at least
        found.append("the study's identity differs (its digest), in what no part above names")
    return found


def _software_difference(study: Mapping[str, Any], current: Mapping[str, Any]) -> str:
    """How the software of the study differs from ``current``'s, for a person."""
    try:
        then = Software.from_dict(study.get("software"))
    except SoftwareError as exc:
        return f"the study does not record what it ran on as k4opt reads it: {exc}"
    said = "; ".join(then.differences(Software.from_dict(current["software"])))
    return f"it ran on other software: {said} (resume a study the way it was started)"


def _program(entry: object) -> str:
    if not isinstance(entry, Mapping):
        return "not found or not readable"
    return f"{entry.get('path')} (SHA-256 {str(entry.get('sha256'))[:12]})"


def program_differences(study: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """How the programs of the stack the stages run (``programs``: by name, the executable with
    its size and SHA-256) differ between the study and ``current``, each said for a person."""
    then, now_ = study.get("programs"), current.get("programs")
    if same_json(then, now_):
        return []
    if not isinstance(then, Mapping) or not isinstance(now_, Mapping):
        return [
            "the study does not record which programs of the stack (ddsim, k4run) it ran, so "
            "a resume could not run the same ones; start a new study"
        ]
    return [
        f"{name} is {_program(now_.get(name))}, not {_program(then.get(name))} as the study ran"
        for name in dict.fromkeys([*then, *now_])
        if _differ(then.get(name), now_.get(name))
    ]


def dirty_checkouts(implementations: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """The implementations whose git checkout has uncommitted changes: what the hashes of their
    file and the modules it imports leave out (data files, modules imported by name at run time)
    is then identified by no commit either."""
    return [
        f"evaluator {name!r}: the checkout of {entry['source'].get('path')} has "
        "uncommitted changes, so files beside it that it does not import (data, modules imported "
        "at run time) are not identified"
        for name, entry in implementations.items()
        if (entry["source"].get("revision") or {}).get("dirty")
        and not in_copy(entry["source"]["path"])
    ]


def revision_warnings(study: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:
    """The implementations whose git checkout is at another commit, or clean or dirty otherwise,
    than when the study was made: their file and the modules it imports are unchanged, but
    other files beside them may not be. ``study`` and ``current`` hold the same
    implementations, by name."""
    warnings = []
    for name, old in study.items():
        new = current[name]
        then, now_ = old["source"].get("revision"), new["source"].get("revision")
        if then != now_:
            warnings.append(
                f"evaluator {name!r}: the checkout of {new['source'].get('path')} is at "
                f"{now_} now, at {then} when the study was made; its file and the modules it "
                "imports are unchanged, other files beside them may not be"
            )
    return warnings
