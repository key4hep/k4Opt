"""Publishing a study: its snapshot and what its author approved first, then its catalog entry.

:func:`publish` writes the JSON form of a study that :func:`~k4opt.optimization.load_results` has
read and checked into a publication directory: the snapshot
(:func:`~k4opt.publication.exposure.public_snapshot`), under the name its content gives,
written whole and never over another file, the files its author approved
(:class:`~k4opt.publication.Release`), its software sheet, then the study's entry in
``catalog.json``, replaced whole under ``.catalog.lock``. A reader of the directory sees the catalog
before or after, and every file a catalog names is complete before it is named. The new catalog is
made and checked as a reader reads it (its size too) before anything is written, and its
replacement is the commit: a publication that fails before it leaves no file of its own, and none
that a catalog names is ever removed. The study directory is only
read, but for a correction of what the authors say of the study, which is kept there under the same
lock.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import Callable, Iterator, Mapping
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

from k4opt import jsonio
from k4opt.errors import make_dirs, realpath
from k4opt.optimization import About, OptimizationError, StudyResults
from k4opt.optimization.about import correct, corrected
from k4opt.publication.artifacts import Release, bundled, offer, public_form, still_public
from k4opt.publication.averages import effects_file, fewer_than_published
from k4opt.publication.catalog import (
    CATALOG_NAME,
    MAX_CATALOG_BYTES,
    MAX_COMMANDS_BYTES,
    MAX_SHEET_BYTES,
    MAX_SNAPSHOT_BYTES,
    Catalog,
    CatalogEntry,
    Snapshot,
    commands_path,
    sheet_path,
    snapshot_path,
)
from k4opt.publication.errors import PublicationError, PublicationUnavailableError
from k4opt.publication.exposure import exposed, public_snapshot, said_of_path, said_of_withheld
from k4opt.publication.sheet import PublishedArtifact, SoftwareSheet

LOCK_NAME = ".catalog.lock"


def publish(
    results: StudyResults,
    root: str | os.PathLike[str],
    *,
    warn: Callable[[str], None] | None = None,
    release: Release | None = None,
    effects: Mapping[str, object] | None = None,
    commands: Mapping[str, object] | None = None,
    about: About | None = None,
) -> CatalogEntry:
    """Publish ``results`` in the publication directory ``root``; its catalog entry.

    ``root`` is made if it does not exist, and must not be inside the study directory.
    ``release`` is what its author approved of an :func:`~k4opt.publication.offer` of this study,
    which lists what the author reviews: what looks like a secret (which blocks it), the messages
    withheld and the local paths the snapshot carries. Without one, nothing but the snapshot and the
    software sheet is published, as an offer made now allows, and ``warn`` is told, before anything
    is written, of what such an offer lists: each local path the snapshot carries and each message
    withheld. With a release, its offer said so to the author, and is not said again. ``warn`` is
    always told of what an earlier publication made public and stays so. Publishing the same state
    of a study again checks what a
    rerun needs again and adds no snapshot: its software sheet says when it was last checked, and
    its entry what its authors say of it now (:attr:`~k4opt.optimization.StudyResults.about`), with
    the date it had.
    ``about`` corrects what they say, now and from now on: once it is published, it is kept in the
    study directory, if ``results`` have one. Without it, the catalog must say the same of the study
    already, if it has it: no correction made since ``results`` were read, or from another copy of
    the study, is taken back (:class:`PublicationError`).
    ``effects`` are the averages of its parameters (:mod:`k4opt.optimization.effects`), published
    beside the snapshot; without them, those published of the same snapshot stay, as they do if
    ``effects`` lack some of them because a model failed or none could be fitted. If they cannot be
    written, ``warn`` is told and the study is published without them.
    ``commands`` are those to run its trials again (:mod:`k4opt.optimization.commands`), with the
    changed files its author approves, published beside the snapshot too; without them, those
    published of the same snapshot stay. Raises
    :class:`PublicationError` if its authors say nothing of it (a study older than its title),
    what would be published looks like it holds a secret (the
    software sheet and the commands included), its snapshot would not read back as a reader reads it
    (:meth:`~k4opt.optimization.StudyResults.from_dict`, within the size and the number of JSON
    values a reader takes), the catalog is malformed, another publication holds its lock, or
    the catalog's entry of this study is further along (more trials, more of them ended, more
    of them selected the best trial of their inner study, or more strategies exhausted, at any
    level: an inner study's count too): a publisher that read the study earlier never takes it back
    to that state.
    """
    directory = _directory(results, root)
    if about is not None:
        results = replace(results, corrected=about)
    says = said(results)
    public = public_snapshot(results)
    data = public.data
    if len(data) > MAX_SNAPSHOT_BYTES:  # a reader refuses it: none is written
        raise PublicationError(
            f"the snapshot of study {results.name} would be {len(data)} bytes, more than the "
            f"{MAX_SNAPSHOT_BYTES} a publication holds ({len(results.trials)} trials)"
        )
    try:  # what a reader reads back, checked within its limits, before anything is written
        StudyResults.from_dict(json.loads(data))
    except OptimizationError as exc:
        raise PublicationError(
            f"the snapshot of study {results.name} would not read back, so it is not published "
            f"({len(results.trials)} trials): {exc}"
        ) from None
    sha256 = hashlib.sha256(data).hexdigest()
    snapshot = Snapshot(snapshot_path(results.id, sha256), sha256, len(data))
    approved = release if release is not None else offer(results).release()
    if approved.offer.study != results.id:
        raise PublicationError(
            f"this release was made for another study ({approved.offer.study}), not {results.id}"
        )
    if approved.offer.snapshot != sha256:
        raise PublicationError(
            f"study {results.name} is in another state than when this release was made: review "
            "what it offers again"
        )
    if release is None:  # no offer was reviewed: what one lists is told
        for where, path in public.paths:
            (warn or (lambda message: None))(said_of_path(where, path))
        for withheld in public.withheld:
            (warn or (lambda message: None))(said_of_withheld(withheld))
    try:
        make_dirs(directory)
    except OSError as exc:
        raise PublicationError(f"cannot make {directory}: {exc}") from exc
    with _locked(directory):
        catalog = _read_catalog(directory)
        current = catalog.study(results.id)
        if about is None:
            _refuse_corrected(directory, current, results)
        same = current is not None and current.snapshot == snapshot
        if current is not None and not same:
            # before anything is written: a refused publication leaves nothing to read
            _refuse_earlier(directory, current, results)
        artifacts = bundled(results.id, approved.pieces)
        sheet = _sheet(  # made and checked before any file is written
            directory,
            results,
            approved,
            sha256,
            current,
            [a for a, _ in artifacts],
            warn or (lambda message: None),
        )
        if sheet is not None:
            software: Snapshot | None = sheet[0]
        else:  # its JSON form says nothing of its software: what was published of it stays
            software = current.software if same and current is not None else None
        if same and current is not None:  # the same results: neither new nor published again
            made, averages, rerun = current.published, current.effects, current.commands
        else:
            made, averages, rerun = datetime.now(UTC).isoformat(timespec="seconds"), None, None
        by_hand = None if commands is None else _commands_file(results.id, sha256, commands)
        if by_hand is not None:
            rerun = by_hand[0]
        entry = CatalogEntry.of(results, says, snapshot, made, software, averages, rerun)
        written: list[Path] = []
        try:  # all of it or nothing: a file of a failed publication is never left to be read
            text = None
            if effects is not None:  # first, as the catalog names them only if they are there
                try:
                    if fewer_than_published(effects, directory, results.id, sha256):
                        (warn or (lambda message: None))(
                            "the averages published before stay: those made now would be fewer"
                        )
                    else:
                        held, content = effects_file(results.id, sha256, effects)
                        _write_once(directory / held.path, content, written)
                        entry = replace(entry, effects=held)
                except (PublicationError, LookupError, TypeError, ValueError) as exc:
                    (warn or (lambda message: None))(f"the averages were not published: {exc}")
            # made and checked as a reader reads it before any other file is written: a catalog no
            # reader would read is never written, nor anything it would have named
            if entry != current:
                text = _checked_catalog(catalog.with_entry(entry), results)
            _write_once(directory / snapshot.path, data, written)
            if by_hand is not None:
                _write_once(directory / by_hand[0].path, by_hand[1], written)
            for artifact, content in artifacts:
                _write_once(directory / artifact.path, content, written)
            if sheet is not None:
                _write_once(directory / sheet[0].path, sheet[1], written)
            if text is not None:  # else the state and software it holds already
                _replace_catalog(directory, text)
        except BaseException:
            # the catalog is the commit: once it names the files, they stay, whatever comes after
            # (an interruption as the call returns); only those of a catalog not written go
            if text is None or not _committed(directory, text):
                for made_now in written:
                    made_now.unlink(missing_ok=True)
            raise
        if about is not None and results.directory is not None:
            try:  # only now: a correction that was not published is not kept
                correct(results.directory, about)
            except OptimizationError as exc:
                raise PublicationError(
                    f"{exc}; it is published, but say --about again when you publish this study "
                    "next"
                ) from None
    return entry


COMMANDS_FORMAT = "k4opt.commands/1"


def _commands_file(
    study: str, snapshot: str, commands: Mapping[str, object]
) -> tuple[Snapshot, bytes]:
    """The file of the ``commands`` of the snapshot of ``study`` with the SHA-256 ``snapshot``:
    where it goes, and its bytes."""
    held = {"format": COMMANDS_FORMAT, "snapshot": snapshot, **commands}
    found = exposed(held, "the commands'")
    if found:
        raise PublicationError(
            f"{found[0].label} looks like it holds {found[0].what}; nothing was published"
        )
    data = (jsonio.compact(held) + "\n").encode()
    if len(data) > MAX_COMMANDS_BYTES:
        raise PublicationError(
            f"the commands would be {len(data)} bytes, more than the {MAX_COMMANDS_BYTES} a "
            "publication holds; nothing was published"
        )
    digest = hashlib.sha256(data).hexdigest()
    return Snapshot(commands_path(study, digest), digest, len(data)), data


def said(results: StudyResults) -> About:
    """What the authors of ``results`` say of it, which every published study has, for those who
    look for it; :class:`PublicationError` if they say nothing, or it looks like a secret."""
    about = results.about
    if about is None:
        raise PublicationError(
            f"study {results.name} has no title, description or topics, which others find it by: "
            "write them into its study file, and publish it with --about FILE"
        )
    found = exposed(about.to_dict(), "the study's")
    if found:
        raise PublicationError(
            f"{found[0].label} looks like it holds {found[0].what}; nothing was published"
        )
    return about


def check_target(
    results: StudyResults,
    root: str | os.PathLike[str],
    snapshot: str,
    about: About | None = None,
) -> None:
    """Raise :class:`PublicationError` if :func:`publish` would refuse the directory ``root``, the
    catalog in it, or ``results``, whose snapshot has the SHA-256 ``snapshot``, as an earlier state
    than it holds, or for a correction they lack, before anything slow is made for them."""
    directory = _directory(results, root)
    current = _read_catalog(directory).study(results.id)
    if about is None:
        _refuse_corrected(directory, current, results)
    if current is not None and current.snapshot.sha256 != snapshot:
        _refuse_earlier(directory, current, results)


def _refuse_corrected(directory: Path, current: CatalogEntry | None, results: StudyResults) -> None:
    """Raise :class:`PublicationError` if the authors of ``results`` may have corrected what they
    say of the study elsewhere: in its directory since it was read, or in the catalog of
    ``directory`` (whose entry is ``current``), which another copy of the study was published in."""
    if results.directory is not None and corrected(results.directory) != results.corrected:
        raise PublicationError(
            f"what the authors say of study {results.name} was corrected since it was read; "
            "nothing was published: publish it again"
        )
    if current is not None and current.about != results.about:
        raise PublicationError(
            f"{directory / CATALOG_NAME} says something else of study {results.name} than what "
            "you publish, which may be older; nothing was published: say what holds with "
            "--about FILE"
        )


def _refuse_earlier(directory: Path, current: CatalogEntry, results: StudyResults) -> None:
    """Raise :class:`PublicationError` if ``results`` are an earlier state of their study than the
    catalog of ``directory`` holds (``current``)."""
    then, now = _published_progress(directory, current), _progress(results)
    if any(n < t for n, t in zip(now, then, strict=True)):
        raise PublicationError(
            f"{directory / CATALOG_NAME} holds a later state of study {results.name}: "
            f"{then[0]} trials, {then[1]} ended, {then[2]} selected, {then[3]} exhausted "
            f"strategies, at every level (published {current.published}), not {now[0]}, "
            f"{now[1]}, {now[2]} and {now[3]}; read the study again and publish what it "
            "holds now"
        )


def _directory(results: StudyResults, root: str | os.PathLike[str]) -> Path:
    """The publication directory ``root``, which is not in the study directory."""
    directory = Path(os.path.abspath(Path(root).expanduser()))
    study = results.directory
    try:  # where both lead: a link that cannot be read now would leave one unresolved
        inside = study is not None and Path(realpath(directory)).is_relative_to(realpath(study))
    except OSError as exc:
        raise PublicationUnavailableError(
            f"cannot say where {directory} leads: {exc.strerror or exc}"
        ) from exc
    if inside:
        raise PublicationError(
            f"{directory} is in the study directory {study}; publishing adds nothing to a study, "
            "so publish somewhere else"
        )
    return directory


def _checked_catalog(catalog: Catalog, results: StudyResults) -> bytes:
    """The bytes of ``catalog``, the publication's with the entry of ``results``, checked as a
    reader checks a catalog (:meth:`Catalog.from_json`, its size included). Raises
    :class:`PublicationError` for one a reader would refuse."""
    data = catalog.to_json().encode()
    if len(data) > MAX_CATALOG_BYTES:
        raise PublicationError(
            f"with study {results.name}, the catalog would be {len(data)} bytes, more than the "
            f"{MAX_CATALOG_BYTES} a reader reads, so no study of the publication could be read "
            "any more; nothing was published: publish it in another publication"
        )
    try:
        Catalog.from_json(data)
    except PublicationError as exc:
        raise PublicationError(
            f"with study {results.name}, a reader would refuse the catalog ({exc}); nothing was "
            "published"
        ) from None
    return data


def _committed(directory: Path, text: bytes) -> bool:
    """Whether the catalog of the publication in ``directory`` is ``text``, or may be: one that
    cannot be read now is taken to be, so that no file it may name is removed."""
    try:
        return (directory / CATALOG_NAME).read_bytes() == text
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _replace_catalog(directory: Path, text: bytes) -> None:
    try:
        jsonio.replace(directory / CATALOG_NAME, text)
    except OSError as exc:
        raise PublicationError(f"cannot write {directory / CATALOG_NAME}: {exc}") from exc


def _progress(results: StudyResults) -> tuple[int, int, int, int]:
    """How many trials the study of ``results`` had, how many of them had ended, how many had
    selected the best trial of the study they stand for, and how many strategies had nothing more
    to propose, at every level: those of the studies its trials stand for counted too. None ever
    goes down as a study goes on, so a state of it with fewer of any is an earlier one."""
    trials = len(results.trials)
    ended = sum(t.status != "running" for t in results.trials)
    selected = sum(t.selected is not None for t in results.trials)
    exhausted = int(results.exhausted)
    for trial in results.trials:
        if trial.inner is not None:
            below = _progress(trial.inner)
            trials, ended = trials + below[0], ended + below[1]
            selected, exhausted = selected + below[2], exhausted + below[3]
    return trials, ended, selected, exhausted


def _published_progress(directory: Path, current: CatalogEntry) -> tuple[int, int, int, int]:
    """:func:`_progress` of the state of a study the catalog of ``directory`` holds
    (``current``), read from its snapshot; of its top level alone, as its entry says, if that
    snapshot is not intact."""
    data = _verified(directory / current.snapshot.path, current.snapshot)
    if data is not None:
        try:
            return _progress(StudyResults.from_dict(json.loads(data)))
        except (OptimizationError, ValueError):
            pass
    return current.trials, current.finished, 0, 0


def _verified(path: Path, held: Snapshot | PublishedArtifact) -> bytes | None:
    """The bytes at ``path``, if they are the size and SHA-256 that name them."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if (len(data), hashlib.sha256(data).hexdigest()) != (held.bytes, held.sha256):
        return None
    return data


def _previous(directory: Path, study: str, current: CatalogEntry | None) -> SoftwareSheet | None:
    """The sheet the catalog names for ``study``, ``None`` if it has none or it is not intact."""
    if current is None or current.software is None:
        return None
    path = directory / current.software.path
    data = _verified(path, current.software)
    if data is None:
        return None
    try:
        return SoftwareSheet.from_json(data, study, current.snapshot.sha256, str(path))
    except PublicationError:
        return None


def _sheet(
    directory: Path,
    results: StudyResults,
    release: Release,
    snapshot: str,
    current: CatalogEntry | None,
    artifacts: list[PublishedArtifact],
    warn: Callable[[str], None],
) -> tuple[Snapshot, bytes] | None:
    """The software sheet of ``results``, of the snapshot ``snapshot`` and what ``release``
    approved, keeping from the intact sheet ``current`` names when this snapshot was first published
    and what was found then, and what it published that stays readable: where it goes, and its
    bytes, checked and not yet written. ``None`` for a study with no directory."""
    if release.offer.readiness is None:
        return None
    previous = _previous(directory, results.id, current)
    first = None
    if previous is not None and previous.snapshot == snapshot:
        first = previous.first_checked, previous.first_status
    published = [  # by what each answers: a path is only its bytes, which two can share
        (artifact, content)
        for artifact in (previous.artifacts if previous is not None else ())
        if (content := _verified(directory / artifact.path, artifact)) is not None
    ]
    kept, earlier = still_public(release, published)
    for unit, _, name in sorted(earlier):
        warn(
            f"{name} ({unit}) was published before and stays readable: a publication is never "
            "taken back"
        )
    text = public_form(results, release, snapshot, first, [*artifacts, *kept], earlier).to_json()
    found = exposed(json.loads(text), "the software sheet's")
    if found:
        raise PublicationError(
            f"the software sheet of study {results.name} would hold what looks like "
            f"{found[0].what} ({found[0].label}); nothing was published"
        )
    data = text.encode()
    if len(data) > MAX_SHEET_BYTES:  # a reader refuses it: none is written
        raise PublicationError(
            f"the software sheet of study {results.name} would be {len(data)} bytes, more than "
            f"the {MAX_SHEET_BYTES} a publication holds"
        )
    digest = hashlib.sha256(data).hexdigest()
    return Snapshot(sheet_path(results.id, digest), digest, len(data)), data


def _write_once(path: Path, data: bytes, written: list[Path] | None = None) -> None:
    """``data`` at ``path``, written whole, and noted in ``written`` if it is new; a file there
    already must hold exactly ``data``."""
    try:
        make_dirs(path.parent)
        jsonio.publish(path, data)
    except FileExistsError:
        pass
    except OSError as exc:
        raise PublicationError(f"cannot write {path}: {exc}") from exc
    else:
        if written is not None:
            written.append(path)
        return
    try:
        held = path.read_bytes()
    except OSError as exc:
        raise PublicationError(f"cannot read {path}: {exc}") from exc
    if held != data:
        raise PublicationError(
            f"{path} exists with other bytes than the content it is named after; such a file "
            "is never replaced, so move it away once nothing reads it"
        )


def _read_catalog(directory: Path) -> Catalog:
    """The catalog of the publication; an empty one where there is none yet."""
    path = directory / CATALOG_NAME
    try:
        text = path.read_bytes()
    except FileNotFoundError:
        return Catalog()
    except OSError as exc:
        raise PublicationError(f"cannot read {path}: {exc}") from exc
    try:
        return Catalog.from_json(text)
    except PublicationError as exc:
        raise PublicationError(f"{path} is left as it is: {exc}") from None


@contextlib.contextmanager
def _locked(directory: Path) -> Iterator[None]:
    """``.catalog.lock`` while the catalog is read and rewritten, so that two publications never
    lose each other's entry; one left by a publication that was killed is never taken over."""
    path = directory / LOCK_NAME
    try:
        jsonio.publish(path, "")  # O_EXCL is not exclusive across machines on AFS
    except FileExistsError:
        raise PublicationError(
            f"{path} exists: another publication is updating the catalog, or one was killed "
            f"while it did; once none runs, remove {path} and publish again"
        ) from None
    except OSError as exc:
        raise PublicationError(f"cannot create {path}: {exc}") from exc
    try:
        yield
    finally:
        path.unlink(missing_ok=True)
