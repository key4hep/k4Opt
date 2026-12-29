"""What a pipeline stage of a candidate is made from, as one document, and its SHA-256: the
stage's *signature*.

Two stages with equal signatures were made from the same things: the same stage type, executor
and definition (events, seed, options, as the candidate configures them), the same inputs (the
content of the geometry it reads, and of each stage it reads the file it read: given, by its size
and SHA-256; made, by the signature of the stage that made it with the size and SHA-256 of the
output itself, which an earlier run of that stage may have made otherwise, as a program that is
not deterministic does), the same files the problem names for it (by content), the same program
of the stack (its executable, by content, and the interpreter it runs in), the same software (the
build of the stack, the system and the variables: :class:`k4opt.software.Software`, by its
``id``), and the same code of k4opt that runs stages
(:func:`k4opt.revision.stage_fingerprint`). The
sample a stage belongs to, its time limit, how many workers ran it and where its files and its
program are play no part (the record says where): a stage of another sample or another candidate
with the same signature made the same events (as far as the program is deterministic for a seed).
A reconstruction's ``directory`` is left out of the definition as text (:data:`COPIED`): the job
runs from a copy of it, which its files sign, so where it was never reaches the job and the same
files elsewhere make the same signature. Every other path is signed as the problem writes it
too. A local build is part of the software by its content, never by where it is installed
(:mod:`k4opt.software.overlays`).

The writer of a record (:mod:`k4opt.record.write`, through the execution) and its reader
(:mod:`k4opt.record.read`) build the document with the same functions here, so that a record's
signature is checked against what the record itself says.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any, cast

from k4opt.frozen import Json, thaw
from k4opt.problem.models import Stage
from k4opt.software.identity import IN_COPY

SIGNATURE = "signature"
BY_CONTENT = "<its files>"
"""What a stage's signature holds for an option whose files it signs by content, not its text."""
COPIED = ("directory",)
"""The options whose files a stage runs a copy of (a reconstruction's job directory), so that
where they are never reaches the program: they are signed by their files alone. Any other path
(an options file, ``data``, a file an option names) is given to the program as it is, which may
read it, so its text is signed as well."""
"""Where a stage's part of a record holds its signature: ``{"sha256": …, "document": …}``."""


def digest(document: Mapping[str, object]) -> str:
    """SHA-256 of ``document`` written as canonical JSON (sorted keys, no spaces)."""
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def _content(entry: object) -> object:
    """What an external reference reads, without where its files are."""
    if not isinstance(entry, Mapping):
        return None
    return {key: value for key, value in entry.items() if key != "path"}


def geometry_identity(geometry: Mapping[str, object]) -> dict[str, object] | None:
    """What a geometry is made of, from what its task recorded (``fingerprint``, ``externals``,
    ``candidate_externals``): its fingerprint and the content of what its external references
    read, without paths; ``None`` for a geometry without a fingerprint (one given, not made)."""
    fingerprint = geometry.get("fingerprint")
    if not isinstance(fingerprint, str):
        return None
    references = {}
    for key in ("externals", "candidate_externals"):
        entries = geometry.get(key)
        entries = entries if isinstance(entries, Mapping) else {}
        references[key] = {ref: _plain(_content(entry)) for ref, entry in entries.items()}
    return {"fingerprint": fingerprint, **references}


def given_identity(provenance: Mapping[str, object]) -> dict[str, object] | None:
    """What a stage given as a file (by the problem or the caller) is: the size and SHA-256 its
    task recorded of the file; ``None`` if it could not be read."""
    size, sha256 = provenance.get("bytes"), provenance.get("sha256")
    if not isinstance(size, int) or not isinstance(sha256, str):
        return None
    return {"bytes": size, "sha256": sha256}


def made_identity(signature: object, output: object) -> dict[str, object] | None:
    """What a stage that ran (or reused an output) is to a stage that reads it: its
    ``signature``'s SHA-256 and the size and SHA-256 of the ``output`` read, as a record holds
    them (``None``: it makes no file, as a particle gun, which only its definition hands on);
    ``None`` if the signature, or an output's SHA-256, is not known. Equal signatures say the
    output was made from the same things, not that it is the same file: one made again where the
    program is not deterministic, or after the first was removed, holds other events, and what
    reads it makes something else."""
    sha256 = signature.get("sha256") if isinstance(signature, Mapping) else None
    if not isinstance(sha256, str):
        return None
    if output is None:
        return {"signature": sha256}
    identity = _identity(output)
    return None if identity is None else {"signature": sha256, **identity}


def stage_document(
    name: str,
    stage: Stage,
    *,
    reads: Mapping[str, object],
    files: Mapping[str, object],
    program: object,
    software: object,
    k4opt: object,
) -> dict[str, object]:
    """The signature document of the stage ``name``, run as ``stage`` (as its candidate
    configures it): what it ``reads`` by name (``geometry``: :func:`geometry_identity`; a stage:
    the :func:`made_identity` of its output, or the :func:`given_identity` of its file), the
    ``files`` the problem names for it by key (size and SHA-256, and which ``events`` of one it
    takes them of), the size and SHA-256 of the
    ``program`` it runs, the id of the ``software`` it runs on and the SHA-256 of
    k4opt's code that runs stages."""
    definition = _plain(stage.to_dict())
    assert isinstance(definition, dict)
    definition.pop("timeout", None)  # how long it may take, not what it makes
    for key in COPIED:
        if key in definition and any(label.startswith(f"{key}/") for label in files):
            definition[key] = BY_CONTENT  # the job runs a copy: where it was never reaches it
    return {
        "stage": name,
        "definition": definition,
        "reads": _plain(reads),
        "files": {key: _read_of(value) for key, value in files.items()},
        "program": _program(program),
        "software": software,
        "k4opt": k4opt,
    }


def _plain(value: object) -> Any:
    """``value`` as plain JSON data (dicts and lists), as a record read back holds it."""
    return thaw(cast(Json, value))


def _program(entry: object) -> dict[str, object] | None:
    """A program by its size and SHA-256, not where it is, and the interpreter it runs in, with
    its path (a virtual environment's interpreter finds its packages from where it is; of one in a
    study's copies, only the path in them);
    ``None`` for a stage that runs none, or one that could not be read."""
    identity = _identity(entry)
    if identity is None:
        return None
    assert isinstance(entry, Mapping)
    interpreter = _plain(entry.get("interpreter"))
    if isinstance(interpreter, dict) and isinstance(interpreter.get("path"), str):
        interpreter["path"] = IN_COPY.sub(r"<\g<name>>", interpreter["path"], count=1)
    return {**identity, "interpreter": interpreter}


def _identity(entry: object) -> dict[str, object] | None:
    """A file's size and SHA-256 without its path; ``None`` for one that could not be read."""
    if not isinstance(entry, Mapping) or not isinstance(entry.get("sha256"), str):
        return None
    return {"bytes": entry.get("bytes"), "sha256": entry.get("sha256")}


def _read_of(entry: object) -> dict[str, object] | None:
    """:func:`_identity` of a file a stage reads, with which of its ``events`` the stage stands for
    if it takes them of files that exist already: how many the files before it hold decides that."""
    identity = _identity(entry)
    if identity is not None and isinstance(entry, Mapping) and "events" in entry:
        identity["events"] = _plain(entry["events"])
    return identity


def signed(document: Mapping[str, object]) -> dict[str, object]:
    """A stage's signature, as its record holds it: the ``document`` and its SHA-256."""
    plain = _plain(document)
    return {"sha256": digest(plain), "document": plain}
