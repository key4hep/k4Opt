"""Safe, reproducible materialization of a modified geometry snapshot.

The reachable geometry files (the compact file, every local XML it includes,
and local resource files such as CAD models they reference) are copied, with
their root-relative layout preserved, into a temporary sibling of the requested
output directory. The selected attributes are edited structurally in that
copy, each edited file is re-parsed and compared against its original, the
include graph of the copy is re-walked, a manifest is written, and only then is
the copy atomically renamed into place. On any failure the temporary copy is
removed and neither source nor destination is touched.
"""

from __future__ import annotations

import ctypes
import errno
import json
import os
import shutil
import stat
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from lxml import etree

from k4opt.errors import K4OptError, exists, make_dirs, realpath
from k4opt.geometry.discovery import Catalog
from k4opt.geometry.errors import (
    GeometryIOError,
    IncludeError,
    MaterializationError,
    MaterializationIOError,
    is_io_failure,
)
from k4opt.geometry.includes import (
    INCLUDE_TAGS,
    OUTSIDE_ROOT,
    ExternalInclude,
    IncludeGraph,
    classify_ref,
    find_resource,
    is_local_path,
    looks_like_file,
    resolve_local_path,
    to_root_relative,
    walk_includes,
)
from k4opt.geometry.overrides import ResolvedOverride
from k4opt.geometry.source import GeometrySource
from k4opt.geometry.xmlio import find_by_locator, parse_xml_bytes, sha256_bytes, sha256_file
from k4opt.xmlio import serialize_tree, xml_declaration

MANIFEST_NAME = "k4opt-manifest.json"
MANIFEST_SCHEMA = "k4opt.manifest/1"

#: Environment variables recorded in the manifest to identify the software stack.
STACK_ENV_VARS = ("KEY4HEP_STACK", "K4GEO")


def compute_fingerprint(
    catalog: Catalog,
    resolved: Sequence[ResolvedOverride],
    extra: Additions | None = None,
) -> str:
    """Deterministic identity of the locally captured geometry that ``resolved`` would produce.

    A SHA-256 over the compact path, the content hashes of every reachable file and
    resource, the symlinked include names and where they point, and the *effective* edits
    (overrides that change a value). It does not depend on timestamps, output locations or
    on overrides that restate the current value, so equal fingerprints mean equal captured
    geometry files and it can be used to deduplicate snapshots.

    It identifies the local inputs only: the content of external references (such as
    ``${K4GEO}`` includes) and the Key4hep software stack are not part of it, so it is
    not sufficient as an evaluation cache key by itself. ``extra`` are the files,
    resources and symlinked names introduced by the overrides (see :func:`new_files`); they
    are computed when omitted, and passed in by :func:`materialize` so the fingerprint uses
    exactly the bytes it verified.
    """
    if extra is None:
        extra = new_files(catalog, resolved)
    payload = {
        "compact": catalog.compact,
        "files": dict(sorted(catalog.file_hashes.items())),
        "resources": dict(sorted({**catalog.resource_hashes, **extra.hashes}.items())),
        "aliases": dict(sorted({**catalog.file_aliases, **extra.aliases}.items())),
        "edits": sorted(
            (r.file, r.locator, r.attribute, r.new_value) for r in resolved if r.changed
        ),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return sha256_bytes(canonical.encode("ascii"))


@dataclass(frozen=True, slots=True)
class Additions:
    """Local files that only the edited ``ref`` attributes make reachable."""

    files: Mapping[str, str]
    """XML files reached through a redirected include, with their hashes."""
    resources: Mapping[str, str]
    """Non-XML resources, with their hashes."""
    aliases: Mapping[str, str]
    """Symlinked names of the added files, mapped to the file they point at."""

    @property
    def hashes(self) -> dict[str, str]:
        return {**self.files, **self.resources}


def new_files(catalog: Catalog, resolved: Sequence[ResolvedOverride]) -> Additions:
    """Files that only the edited ``ref`` attributes point at, with their hashes.

    Discovery records the files reachable from the unmodified geometry; an override
    that redirects a ``ref`` to another existing local file makes that file (and, for an
    include, everything it includes) part of the geometry, so it must be copied and
    covered by the fingerprint too.
    """
    root_real = Path(realpath(catalog.root))
    known = {*catalog.file_hashes, *catalog.resource_hashes}
    files: dict[str, str] = {}
    resources: dict[str, str] = {}
    aliases: dict[str, str] = {}

    real_files = {realpath(catalog.root / f): f for f in catalog.files}

    def add(into: dict[str, str], rel: str) -> None:
        if rel in known or rel in files or rel in resources:
            return
        real = realpath(catalog.root / rel)
        if into is files and real in real_files:  # another name of a file already reachable
            aliases[rel] = real_files[real]
            return
        if into is files:
            real_files[real] = rel
        try:
            into[rel] = sha256_file(catalog.root / rel)
        except OSError as exc:
            raise _failed(f"cannot read {rel}: {exc}", exc) from exc

    # a redirected include can reach a file under a new name (symlink), from which the other
    # edits of that file resolve as well, so redirects go first
    edits = sorted(
        (item for item in resolved if item.changed and item.attribute == "ref"),
        key=lambda item: item.parameter.tag not in INCLUDE_TAGS,
    )
    for item in edits:
        # relative references resolve against the directory of the name a file is reached by,
        # so an edit has to be resolved from every name (symlink) the edited file has
        real = realpath(catalog.root / item.file)
        others = [*catalog.file_aliases, *aliases]
        names = [item.file, *(a for a in others if realpath(catalog.root / a) == real)]
        for base_dir in dict.fromkeys((catalog.root / n).parent for n in names):
            if item.parameter.tag in INCLUDE_TAGS:
                if classify_ref(item.new_value) is not None:
                    break  # external; reported by the walk of the snapshot
                try:
                    target = resolve_local_path(
                        catalog.root, root_real, base_dir, item.new_value, label=item.file
                    )
                    graph = walk_includes(catalog.root, to_root_relative(catalog.root, target))
                except GeometryIOError:
                    raise  # the file it switches to cannot be read now: no include that is wrong
                except IncludeError as exc:
                    raise MaterializationError(f"{item.target}: {exc}") from exc
                for rel in graph.files:
                    add(files, rel)
                for rel in graph.resources:
                    add(resources, rel)
                aliases.update({a: f for a, f in graph.file_aliases.items() if a not in known})
                continue
            found, escapes = find_resource(catalog.root, root_real, base_dir, item.new_value)
            if escapes:
                raise MaterializationError(
                    f"{item.target}: resource {item.new_value!r} lies outside the geometry "
                    "root; a relocatable snapshot cannot reference it"
                )
            if found is None and is_local_path(item.new_value):
                # only when the old value was evidently a file (found, or an external path such
                # as ${CAD}/x.stl); a plain name may be a symbolic reference rather than a file
                was_resource, _ = find_resource(catalog.root, root_real, base_dir, item.old_value)
                if was_resource is not None or looks_like_file(item.old_value):
                    raise MaterializationError(
                        f"{item.target}: resource {item.new_value!r} does not exist "
                        f"(relative to {os.path.relpath(base_dir, catalog.root)}); "
                        "the snapshot would reference a missing file"
                    )
            if found is not None:
                add(resources, found)
    return Additions(files, resources, aliases)


@dataclass(frozen=True, slots=True)
class ChangedFile:
    """A file that differs between source and snapshot."""

    path: str
    """Root-relative POSIX path."""
    source_path: Path
    output_path: Path
    source_sha256: str
    output_sha256: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "source_sha256": self.source_sha256,
            "output_sha256": self.output_sha256,
        }


@dataclass(frozen=True, slots=True)
class MaterializationResult:
    """What :func:`materialize` produced."""

    source_root: Path
    output_root: Path
    compact_path: Path
    """The compact entry file inside the generated snapshot."""
    manifest_path: Path
    changes: tuple[ResolvedOverride, ...]
    files: tuple[ChangedFile, ...]
    manifest: Mapping[str, Any]

    @property
    def fingerprint(self) -> str:
        """Deterministic identity of the generated geometry (see :func:`compute_fingerprint`)."""
        return str(self.manifest["fingerprint"])

    def output_path(self, source_relative: str) -> Path:
        """Map a root-relative source path to its location in the snapshot."""
        return self.output_root / source_relative

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_root": str(self.source_root),
            "output_root": str(self.output_root),
            "compact_path": str(self.compact_path),
            "manifest_path": str(self.manifest_path),
            "fingerprint": self.fingerprint,
            "changes": [c.to_dict() for c in self.changes],
            "files": [f.to_dict() for f in self.files],
        }


def _is_within(root: Path, path: Path) -> bool:
    try:
        return os.path.commonpath([str(root), str(path)]) == str(root)
    except ValueError:  # pragma: no cover - different drives on Windows
        return False


def check_output_location(source_root: Path, output: str | os.PathLike[str]) -> Path:
    """Validate the requested output directory and return it as an absolute path: it does not
    exist yet, and it is outside the source tree (:func:`check_outside_source`). Raises the
    :class:`OSError` of a filesystem that cannot say (:func:`~k4opt.errors.is_io_failure`):
    neither a directory that is there nor one inside the source."""
    out = Path(os.path.abspath(os.fspath(output)))
    if exists(out, follow=False):  # a link to nothing too; one the filesystem cannot say raises
        raise MaterializationError(f"output {out} already exists; choose a new directory") from None
    return check_outside_source(source_root, out)


def check_outside_source(source_root: Path, output: str | os.PathLike[str]) -> Path:
    """Raise :class:`MaterializationError` if the output directory ``output``, which may exist
    already, is or would be inside the source tree, where its symlinks lead included; return it
    as an absolute path. Raises the :class:`OSError` of a filesystem that cannot say."""
    out = Path(os.path.abspath(os.fspath(output)))
    if _is_within(source_root, out) or out == source_root:
        raise MaterializationError(f"output {out} lies inside the source tree {source_root}")
    ancestor = out  # itself, where it exists, else its nearest ancestor that does
    while not exists(ancestor):
        if ancestor.parent == ancestor:  # pragma: no cover - filesystem root always exists
            break
        ancestor = ancestor.parent
    ancestor_real = Path(realpath(ancestor))
    if _is_within(source_root, ancestor_real):
        raise MaterializationError(
            f"output {out} resolves to a location inside the source tree {source_root}"
        )
    return out


def _failed(message: str, error: OSError) -> MaterializationError:
    """The :class:`MaterializationError` with ``message`` for what ``error`` stopped: a
    :class:`~k4opt.geometry.errors.MaterializationIOError` if the filesystem failed, which says
    nothing about the geometry or the values it was given."""
    return (MaterializationIOError if is_io_failure(error) else MaterializationError)(message)


def _is_file(path: Path) -> bool:
    """Whether ``path`` is a file; raises :class:`OSError` if the filesystem cannot say
    (:meth:`~pathlib.Path.is_file` would answer that it is none)."""
    try:
        return stat.S_ISREG(os.stat(path).st_mode)
    except OSError as exc:
        if is_io_failure(exc):
            raise
        return False


def materialize(
    source: GeometrySource,
    catalog: Catalog,
    resolved: Sequence[ResolvedOverride],
    output: str | os.PathLike[str],
) -> MaterializationResult:
    """Copy the reachable files of ``source`` to ``output`` with ``resolved`` applied.

    Raises :class:`MaterializationError` for a geometry or an output location that cannot be
    materialized, and its kind :class:`~k4opt.geometry.errors.MaterializationIOError` (or an
    :class:`~k4opt.geometry.errors.IncludeIOError`) where the filesystem failed instead: a full
    disk, an I/O error, a file that is there and cannot be read."""
    out = check_output_location(source.root, output)
    extra = new_files(catalog, resolved)
    if MANIFEST_NAME in {*catalog.files, *catalog.resources, *extra.hashes}:
        raise MaterializationError(
            f"{MANIFEST_NAME} is part of the geometry but is the name of the generated manifest"
        )

    try:
        make_dirs(out.parent)
        staging = Path(
            tempfile.mkdtemp(prefix=f".{out.name}.", suffix=".k4opt-tmp", dir=out.parent)
        )
    except OSError as exc:
        raise _failed(f"materialization failed: {exc}", exc) from exc
    try:
        snapshot = staging / "snapshot"
        aliases = _aliases(source.root, catalog, extra)
        copies = [
            r for r in (*catalog.files, *catalog.resources, *extra.hashes) if r not in aliases
        ]
        _verify_aliases(source.root, aliases)
        _copy_closure(source.root, snapshot, copies)
        _link_aliases(snapshot, aliases)
        _verify_copies(snapshot, {**catalog.file_hashes, **catalog.resource_hashes, **extra.hashes})
        changed = _apply_edits(source.root, snapshot, [r for r in resolved if r.changed])
        graph = _verify_snapshot(source.root, snapshot, source.compact)
        for rel in graph.resources:
            if not _is_file(snapshot / rel):
                raise MaterializationError(
                    f"generated snapshot is not self-consistent: the edited geometry references "
                    f"{rel}, which was not copied"
                )
        # a file reached under several names is walked from each, so a reference may repeat
        externals = list(dict.fromkeys(graph.externals))
        for external in externals:
            if external.reason == OUTSIDE_ROOT:
                raise MaterializationError(
                    f"{external.file}: resource {external.ref!r} lies outside the geometry "
                    f"root {source.root} and cannot keep its meaning after relocation; keep "
                    "the file below the root or refer to it by an absolute or $VAR path"
                )
        manifest = _build_manifest(source, catalog, out, resolved, changed, graph, extra, externals)
        (snapshot / MANIFEST_NAME).write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
        _publish(snapshot, out)
    except K4OptError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    except (OSError, shutil.Error) as exc:
        shutil.rmtree(staging, ignore_errors=True)
        raise _failed(f"materialization failed: {exc}", exc) from exc
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    shutil.rmtree(staging, ignore_errors=True)

    return MaterializationResult(
        source_root=source.root,
        output_root=out,
        compact_path=out / source.compact,
        manifest_path=out / MANIFEST_NAME,
        changes=tuple(resolved),
        files=tuple(
            ChangedFile(c.path, c.source_path, out / c.path, c.source_sha256, c.output_sha256)
            for c in changed
        ),
        manifest=manifest,
    )


def _publish(snapshot: Path, out: Path) -> None:
    """Move ``snapshot`` to ``out`` atomically, never replacing anything already there.

    ``rename(2)`` onto an existing *empty* directory succeeds silently, so where the
    platform offers ``renameat2(RENAME_NOREPLACE)`` it is used; elsewhere a plain rename
    preceded by an existence check, is the best available (filesystems such as NFS lack
    ``RENAME_NOREPLACE``, so failing closed there would make the tool unusable).
    """
    renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if renameat2 is not None:
        at_fdcwd, noreplace = -100, 1
        if renameat2(at_fdcwd, os.fsencode(snapshot), at_fdcwd, os.fsencode(out), noreplace) == 0:
            return
        code = ctypes.get_errno()
        if code in (errno.EEXIST, errno.ENOTEMPTY):
            raise MaterializationError(f"output {out} already exists; choose a new directory")
        if code not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
            raise OSError(code, os.strerror(code), str(out))
    if exists(out, follow=False):
        raise MaterializationError(f"output {out} already exists; choose a new directory")
    os.rename(snapshot, out)


def _verify_copies(snapshot: Path, expected: Mapping[str, str]) -> None:
    """Every staged file must still match the hash recorded at discovery."""
    for rel, digest in expected.items():
        if sha256_file(snapshot / rel) != digest:
            raise MaterializationError(
                f"{rel} changed since discovery (hash mismatch); "
                "rerun discovery before materializing"
            )


def _verify_aliases(source_root: Path, aliases: Mapping[str, str]) -> None:
    """Every symlinked include name must still point at the file it did at discovery."""
    for alias, target in aliases.items():
        if realpath(source_root / alias) != realpath(source_root / target):
            raise MaterializationError(
                f"{alias} no longer resolves to {target} (symlink changed since discovery); "
                "rerun discovery before materializing"
            )


def _copy_closure(source_root: Path, snapshot: Path, files: Sequence[str]) -> None:
    """Copy root-relative ``files`` into ``snapshot`` keeping the layout; symlinks are followed."""
    for rel in files:
        destination = snapshot / rel
        make_dirs(destination.parent)
        shutil.copy2(source_root / rel, destination)
        # installed geometries are often read-only; the snapshot must stay editable
        destination.chmod(destination.stat().st_mode | stat.S_IWUSR)


def _aliases(root: Path, catalog: Catalog, extra: Additions) -> dict[str, str]:
    """Every other name of a parsed XML file, mapped to that file.

    Besides the include names discovery followed, a ``ref`` resource may name a parsed file;
    each such name stays a symlink in the snapshot, or an edit would reach only one copy.
    """
    aliases = {**catalog.file_aliases, **extra.aliases}
    parsed = {realpath(root / f): f for f in (*catalog.files, *extra.files)}
    for rel in (*catalog.resources, *extra.resources):
        target = parsed.get(realpath(root / rel))
        if target is not None and target != rel:
            aliases[rel] = target
    return aliases


def _link_aliases(snapshot: Path, aliases: Mapping[str, str]) -> None:
    """Recreate symlinked names as relative links, so edits reach every name.

    No alias is copied, so a name that already exists is an error, never silently a copy.
    """
    for alias, target in aliases.items():
        link = snapshot / alias
        make_dirs(link.parent)
        os.symlink(os.path.relpath(snapshot / target, link.parent), link)


def _verify_snapshot(source_root: Path, snapshot: Path, compact: str) -> IncludeGraph:
    """Re-walk the include graph of the edited snapshot; every local include must still resolve.

    Other references are looked up next to the source, where a reference that leaves the root
    finds the file it names.
    """
    try:
        return walk_includes(snapshot, compact, resources_at=source_root)
    except GeometryIOError:
        raise  # a file of it that cannot be read: not a snapshot that is wrong
    except IncludeError as exc:
        raise MaterializationError(f"generated snapshot is not self-consistent: {exc}") from exc


def _apply_edits(
    source_root: Path, snapshot: Path, resolved: Sequence[ResolvedOverride]
) -> list[ChangedFile]:
    by_file: dict[str, list[ResolvedOverride]] = {}
    for item in resolved:
        by_file.setdefault(item.file, []).append(item)

    snapshot_real = Path(realpath(snapshot))
    changed: list[ChangedFile] = []
    for rel, items in by_file.items():
        target_path = snapshot / rel
        if not _is_within(snapshot_real, Path(realpath(target_path))):
            raise MaterializationError(f"{rel} resolves outside the snapshot; refusing to edit")
        original = target_path.read_bytes()
        tree = parse_xml_bytes(original, label=rel)
        expected: dict[str, dict[str, str]] = {}
        for item in items:
            element = find_by_locator(tree, item.locator)
            current = element.get(item.attribute)
            if current != item.old_value:
                raise MaterializationError(
                    f"{rel}: {item.target} has value {current!r} but discovery recorded "
                    f"{item.old_value!r}; the source changed since discovery"
                )
            element.set(item.attribute, item.new_value)
            expected.setdefault(item.locator, {})[item.attribute] = item.new_value
        declared, standalone = xml_declaration(original)
        edited = serialize_tree(tree, declaration=declared, standalone=standalone)
        _verify_edit(
            rel, parse_xml_bytes(original, label=rel), parse_xml_bytes(edited, label=rel), expected
        )
        target_path.write_bytes(edited)
        changed.append(
            ChangedFile(
                path=rel,
                source_path=source_root / rel,
                output_path=target_path,
                source_sha256=sha256_bytes(original),
                output_sha256=sha256_bytes(edited),
            )
        )
    return changed


def _verify_edit(
    rel: str,
    original: etree._ElementTree,
    edited: etree._ElementTree,
    expected: Mapping[str, Mapping[str, str]],
) -> None:
    """Assert that ``edited`` differs from ``original`` only in the expected attributes."""
    before = list(original.iter())
    after = list(edited.iter())
    if len(before) != len(after):
        raise MaterializationError(
            f"{rel}: node count changed during edit ({len(before)} -> {len(after)})"
        )
    for old, new in zip(before, after, strict=True):
        if old.tag != new.tag or old.text != new.text or old.tail != new.tail:
            raise MaterializationError(
                f"{rel}: unexpected structural change at {original.getpath(old)}"
            )
        if not isinstance(old.tag, str):
            continue
        attributes = {str(k): v for k, v in old.attrib.items()}
        attributes.update(expected.get(original.getpath(old), {}))
        if attributes != {str(k): v for k, v in new.attrib.items()}:
            raise MaterializationError(
                f"{rel}: unexpected attribute change at {original.getpath(old)}"
            )


def _build_manifest(
    source: GeometrySource,
    catalog: Catalog,
    out: Path,
    resolved: Sequence[ResolvedOverride],
    changed: Sequence[ChangedFile],
    graph: IncludeGraph,
    extra: Additions,
    externals: Sequence[ExternalInclude],
) -> dict[str, Any]:
    from k4opt import __version__

    git = source.git_info()
    return {
        "schema": MANIFEST_SCHEMA,
        "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "k4opt_version": __version__,
        "fingerprint": compute_fingerprint(catalog, resolved, extra),
        "environment": {k: os.environ[k] for k in STACK_ENV_VARS if k in os.environ},
        "source": {
            "root": str(source.root),
            "compact": source.compact,
            "git": git.to_dict() if git else None,
        },
        "output": {"root": str(out), "compact": source.compact},
        "reachable_files": list(graph.files),
        "resources": [*catalog.resources, *extra.resources],
        "added": extra.hashes,
        "external_includes": [
            {"file": e.file, "line": e.line, "ref": e.ref, "reason": e.reason} for e in externals
        ],
        "changes": [r.to_dict() for r in resolved],
        "files": [c.to_dict() for c in changed],
    }
