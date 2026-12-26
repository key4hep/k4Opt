"""Internal: the environment a study is started in, made again from copies of its code.

A job runs in an emptied environment (:mod:`k4opt.software.recipe`). What the shell a study is
started from had set up is made again there: every variable that may change what a program does
(:func:`~k4opt.software.identity.carried_variables`), with the Python code of the machine replaced
by copies (:mod:`k4opt.execution._snapshot`), so that packages can be installed, and code edited,
while the study runs. A Python started there finds each module in the copy of the place where the
shell's found it:

* k4opt itself comes first on ``PYTHONPATH``, as a copy of its own: a change to k4opt copies
  nothing else again;
* each local entry of ``PYTHONPATH`` is replaced by its copy, in its place, but the modules of a
  local build, which stay beside its libraries;
* the site directories of a virtual environment and the user's, with those their ``.pth`` files
  add, become one generated ``.pth`` file that names their copies in the order Python reads them.
  ``PYTHONUSERBASE`` leads to it: the Python that runs is the stack's own, which knows nothing of
  the virtual environment;
* a package installed in place (``pip install -e``) is copied where it is certain that the copy is
  what Python imports. Any other stays where it is, as a directory too large to copy does: k4opt
  identifies both by what they hold, and a change to them stops the study;
* the programs that packages installed (``bin``) are copied too, and run by the Python there is;
* a local build of a Key4hep package, and a k4geo or CLDConfig of one's own, are copied, and every
  variable that leads into one leads into its copy (:mod:`k4opt.execution._builds`).

Nothing here decides where the values go: they may hold anything, and are written to private files
alone (:func:`k4opt.execution._placement.keep_environment`).
"""

from __future__ import annotations

import importlib.machinery
import json
import os
import re
import shlex
import shutil
import site
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from functools import partial
from pathlib import Path
from types import MappingProxyType
from typing import NamedTuple

import k4opt
from k4opt.credentials import credentials_named, of_the_account, secrets_in
from k4opt.execution import _builds, _snapshot
from k4opt.execution._snapshot import Part
from k4opt.execution.errors import RunError
from k4opt.software import overlays
from k4opt.software.identity import carried_variables
from k4opt.terminal import homed

PACKAGES = f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
"""Where Python looks for the packages below ``PYTHONUSERBASE``. The copy of a site directory has
the same layout, by which a study's software knows it as one, of distributions with a name and a
version, not files to keep one by one."""

NOT_CARRIED = re.compile(
    r"VIRTUAL_ENV(_PROMPT)?|_OLD_VIRTUAL_\w+|PYTHONNOUSERSITE|HOME"
    r"|SHELLOPTS|BASHOPTS|BASH_\w+|PS[0-4]|E?UID|PPID"
    r"|\d.*|.*\W.*",
    re.DOTALL | re.ASCII,
)
"""The variables that are not carried though they may matter: what activated a virtual environment,
whose copy is used; what would hide the copies (``PYTHONNOUSERSITE``: what it left out is not
copied); ``HOME``, which is settled apart (:func:`k4opt.execution._placement.shared_home`); a
shell's own, some of which none can set (``UID``) and some of which name a file it would read
(``BASH_ENV``); and names no shell can set, those of its exported functions included."""

_UNUSED = re.compile(r"pip(-.*\.dist-info)?|_virtualenv\.(py|pth)")
"""What a virtual environment holds of the tool that made it, by its top-level name: more files
than the packages of a small one, and nothing a study runs imports them."""
_INTERPRETER = re.compile(r"(python|pip)[\d.]*|𝜋thon|activate.*|Activate\.ps1|deactivate.*")
"""What a ``bin`` holds of the virtual environment itself: never copied."""

type Unreachable = Callable[[Sequence[Path]], list[str]]
"""What says why the machines of a batch system would not see paths this machine sees."""
type Bar = Callable[[str], Callable[[int, int], None]]


class Frozen(NamedTuple):
    """An environment made of copies: the shell ``lines`` that set it up; the ``parts`` it is made
    of; the variables left out because their values look like ``secrets``; the entries of ``PATH``
    left out because the batch machines do not see them (``unseen``); where the software lies that
    could have been copied and stays in place (``kept``); what the copies of builds, by their
    names, were made from (``originals``); ``why`` software is kept, where that is known; and
    what the copies of directories of Python ``code`` were made from."""

    lines: tuple[str, ...]
    parts: tuple[Part, ...]
    secrets: tuple[str, ...]
    unseen: tuple[str, ...]
    kept: tuple[str, ...]
    originals: Mapping[str, str]
    why: Mapping[str, str]
    code: Mapping[str, str] = MappingProxyType({})


def frozen(into: Path, unreachable: Unreachable, bar: Bar | None = None) -> Frozen:
    """The environment of this process with its Python code copied into the directory ``into``.
    ``unreachable`` says why the machines the study runs on would not see a path; ``bar`` draws
    each copy. Raises :class:`~k4opt.execution.RunError` for local software that stays where it is
    and that they do not see."""
    with tempfile.TemporaryDirectory(prefix="k4opt-") as scratch:
        return _Copier(into, Path(scratch), unreachable, bar).environment()


class _Copier:
    def __init__(
        self, into: Path, scratch: Path, unreachable: Unreachable, bar: Bar | None
    ) -> None:
        self.into, self.scratch, self.unreachable, self.bar = into, scratch, unreachable, bar
        self.parts: dict[str, Part] = {}
        self.made: dict[str, str] = {}  # where each directory that was asked for is found
        self.stay: dict[str, str] = {}  # those not copied, in order, and why if known
        self.builds: dict[str, str] = {}  # the copy of each local build
        self.code: dict[str, str] = {}  # what each copy of a directory of modules was made from
        self.refused: list[str] = []  # the local builds that stay, whole
        early = _asked_first()
        found = overlays.editables(overlays.sites())
        self.copied = [each for each in found if _certain(each, early)]
        self.kept = [each for each in found if each not in self.copied]

    # --- the copies

    def part(self, kind: str, files: Mapping[str, Path], what: str | None = None) -> Path:
        """The directory of the copy of ``files``, by their names there; drawn as ``what``."""
        show = None if self.bar is None or what is None else self.bar(what)
        made = _snapshot.make(kind, dict(files), self.into, progress=show)
        self.parts[made.name] = made
        return self.into / made.name

    def written(self, content: bytes, mode: int = 0o644) -> Path:
        """A file that holds ``content``, to be copied."""
        handle, name = tempfile.mkstemp(dir=self.scratch)
        with os.fdopen(handle, "wb") as file:
            file.write(content)
        os.chmod(name, mode)
        return Path(name)

    def directory(self, entry: str) -> str:
        """Where the study finds what Python imports from ``entry``, a directory or an archive on
        its path: in the copy made of it, or ``entry`` itself where it is none of this machine's
        code, or stays where it is."""
        if not overlays.is_local(entry) or Path(entry).is_relative_to(self.into):
            return entry
        real = os.path.realpath(entry)  # however it is written
        if real not in self.made:
            self.made[real] = self.copy_of(entry)
            if self.made[real] == entry:
                self.stay.setdefault(entry, "")
        return self.made[real]

    def copy_of(self, entry: str) -> str:
        real = os.path.realpath(entry)
        if any(real == os.path.realpath(path) for each in self.kept for path in each.paths):
            return entry
        if os.path.isfile(entry):
            name = os.path.basename(entry)
            return str(self.part("python", {name: Path(real)}, entry) / name)
        if _of_a_build(real) or any(
            real.startswith(f"{os.path.realpath(each)}/") for each in self.refused
        ):
            return entry
        listed = overlays.importable(entry)
        if listed is None:
            self.stay[entry] = _builds.TOO_LARGE
            return entry
        installed = os.path.basename(real) in ("site-packages", "dist-packages")
        left_out = self.not_copied(entry)

        def taken(name: str) -> bool:
            top = name.split("/", 1)[0]
            return top not in left_out and not _UNUSED.fullmatch(top)

        files = {
            name: self.plain(entry, name, path) for name, path in listed.items() if taken(name)
        }
        if installed:
            others = _of_namespaces(entry)
            files |= {name: path for name, path in others.items() if taken(name)} | files
            where = self.part(
                "python", {f"{PACKAGES}/{n}": p for n, p in files.items()}, "the Python packages"
            )
            return str(where / PACKAGES)
        if _same(entry, Path(k4opt.__file__).resolve().parent.parent):
            beside: dict[str, Path] | None = {}  # a checkout of k4opt: no module there reads a file
        else:
            beside = _beside(entry, files)
        if beside is None:
            self.stay[entry] = _builds.TOO_LARGE
            return entry
        files |= {name: path for name, path in beside.items() if taken(name)}
        copy = self.part("python", files, entry)
        self.code[copy.name] = real
        return str(copy)

    def not_copied(self, entry: str) -> set[str]:
        """The top-level names of ``entry`` that are not copied with it: k4opt, which is copied
        apart, and the import hooks of the packages whose copies need none."""
        names = {"k4opt"}
        for info in _own_metadata(entry):
            recorded = overlays.recorded_files(entry, info)
            names |= {info, *(name.split("/", 1)[0] for name in recorded)}
        for each in self.copied:
            if _same(each.directory, entry) and not each.paths:
                names |= set(each.files)
        return names

    def plain(self, entry: str, name: str, path: str) -> Path:
        """The file ``path`` to copy as ``name`` of ``entry``: itself, but the ``direct_url.json``
        of a package in place that is copied, which is in place no more. Without that file, the
        package would be recorded as a release of its version."""
        info, _, file = name.partition("/")
        if file == "direct_url.json" and any(
            each.info == info and _same(each.directory, entry) for each in self.copied
        ):
            said = json.loads(Path(path).read_text(encoding="utf-8"))
            return self.written(json.dumps({**said, "dir_info": {}}).encode())
        return Path(os.path.realpath(path))

    # --- what makes the environment

    def own(self) -> str:
        """The copy of k4opt, from where this process imported it."""
        package = Path(k4opt.__file__).resolve().parent
        held = overlays.packaged(str(package))
        files = {f"k4opt/{name}": Path(os.path.realpath(path)) for name, path in held.items()}
        for entry in dict.fromkeys(p for p in [*sys.path, *overlays.sites()] if p):
            if own := _own_metadata(entry):
                metadata = overlays.packaged(os.path.join(entry, own[0]))
                files |= {
                    f"{own[0]}/{name}": Path(os.path.realpath(p)) for name, p in metadata.items()
                }
                break
        copied = {f"{PACKAGES}/{name}": path for name, path in files.items()}
        return str(self.part("k4opt", copied, "k4opt") / PACKAGES)

    def user_base(self) -> str:
        """The directory whose one ``.pth`` file leads to the copies of the site directories."""
        lines: list[str] = []
        for directory in _site_directories():
            lines.append(self.directory(directory))
            left_out = self.not_copied(directory)
            for name in sorted(os.listdir(directory)):
                if not name.endswith(".pth") or name in left_out or _UNUSED.fullmatch(name):
                    continue
                if name.endswith("-nspkg.pth"):  # of old setuptools, for the directory it is in:
                    continue  # its namespace package is found without
                text = Path(directory, name).read_text(encoding="utf-8", errors="replace")
                for line in map(str.rstrip, text.splitlines()):
                    if line.startswith(("import ", "import\t")):
                        lines.append(line)
                    elif line and not line.startswith("#"):
                        added = os.path.normpath(os.path.join(directory, line))
                        lines.append(self.directory(added))
        lines += [str(self.hooked(each.places)) for each in self.copied if each.places]
        up = os.path.relpath(self.into, self.into / "site" / PACKAGES)  # wherever the copies are
        inside = f"{self.into}{os.sep}"
        text = "".join(
            f"{os.path.join(up, line.removeprefix(inside)) if line.startswith(inside) else line}\n"
            for line in lines
        )
        self.check_seen("Python", lines)
        pth = {f"{PACKAGES}/k4opt.pth": self.written(text.encode())}
        return str(self.part("site", pth))

    def hooked(self, places: Mapping[str, str]) -> Path:
        """The copy of the packages and modules in ``places``, to which only an import hook led."""
        files: dict[str, Path] = {}
        for name, place in places.items():
            if os.path.isdir(place):
                found = overlays.packaged(place)
                files |= {f"{name}/{n}": Path(os.path.realpath(p)) for n, p in found.items()}
            elif os.path.isfile(place):
                suffix = os.path.basename(place).removeprefix(name)
                files[f"{name}{suffix}"] = Path(os.path.realpath(place))
        return self.part("python", files, f"the package {next(iter(places))}")

    def programs(self, directory: str) -> str:
        """The copy of the programs in the ``bin`` ``directory`` of the virtual environment."""
        names = [name for name in os.listdir(directory) if not _INTERPRETER.fullmatch(name)]
        return self.bin({name: os.path.join(directory, name) for name in names}, directory)

    def user_programs(self, directory: str) -> str | None:
        """The copy of the programs the user's packages installed in ``directory``, ``None`` if
        there are none. What else is there (it is a directory of the user's own) stays there."""
        packages = site.getusersitepackages()
        if not site.ENABLE_USER_SITE or not os.path.isdir(packages):
            return None
        paths = [
            os.path.normpath(os.path.join(packages, name))
            for info in sorted(os.listdir(packages))
            if info.endswith(".dist-info")
            for name in overlays.recorded_files(packages, info)
        ]
        found = {os.path.basename(p): p for p in paths if _same(os.path.dirname(p), directory)}
        return self.bin(found, directory) if found else None

    def bin(self, programs: Mapping[str, str], directory: str) -> str:
        files = {}
        for name, path in sorted(programs.items()):
            if os.path.isfile(path) and os.access(path, os.X_OK):
                script = _for_any_python(path, directory)
                real = Path(os.path.realpath(path))
                files[f"bin/{name}"] = real if script is None else self.written(script, 0o755)
        return str(self.part("bin", files, "the programs of the Python packages") / "bin")

    def path(self, given: str) -> tuple[str, list[str]]:
        """``PATH`` with the programs of the Python packages from their copies, and what was left
        out of it because the batch machines do not see it."""
        own = os.path.realpath(os.path.join(sys.prefix, "bin"))
        users = os.path.realpath(os.path.join(site.getuserbase(), "bin"))
        kept: list[str] = []
        unseen: list[str] = []
        for entry in given.split(os.pathsep):
            real = os.path.realpath(entry) if entry else ""
            if real == own and sys.prefix != sys.base_prefix:
                kept.append(self.programs(entry))
                continue
            if real == users and (copied := self.user_programs(entry)) is not None:
                kept.append(copied)
            if overlays.is_local(entry) and self.unreachable([Path(entry)]):
                unseen.append(entry)
            else:
                kept.append(entry)
        return os.pathsep.join(kept), unseen

    def with_python(self, path: str) -> str:
        """``path``, on which the first ``python3`` is of the version of this process's, whose
        packages were copied: where it is not (a virtual environment made with a Python that is not
        on it), with a link to this one in front."""
        if (said := _other_python(path)) is None:
            return path
        # of a virtual environment, the Python it was made with: it may hold a copy of the program
        python = os.path.realpath(getattr(sys, "_base_executable", None) or sys.executable)
        if self.unreachable([Path(python)]):
            raise RunError(
                f"k4opt runs on {python}, which the batch machines do not see, and the Python the "
                f"study would run on is another ({said}); make the virtual environment with the "
                "Python of the Key4hep stack, once the stack is set up"
            )
        links = {}
        for name in ("python3", "python"):
            links[f"bin/{name}"] = Path(tempfile.mkdtemp(dir=self.scratch), name)
            links[f"bin/{name}"].symlink_to(python)
        return f"{self.part('bin', links) / 'bin'}{os.pathsep}{path}"

    def check_seen(self, name: str, entries: Sequence[str]) -> None:
        """Raise :class:`RunError` for one of ``entries``, to which ``name`` leads, that is local
        and neither copied nor seen by the batch machines."""
        for entry in entries:
            copied = Path(entry).is_relative_to(self.into)
            if overlays.is_local(entry) and not copied and self.unreachable([Path(entry)]):
                raise RunError(
                    f"{name} needs {entry}, which is not copied and which the batch machines do "
                    "not see. Put it on a filesystem they share (at CERN: EOS, AFS) and start again"
                )

    def build(self, original: str, files: Callable[[], Mapping[str, Path]]) -> None:
        """Copy the ``files`` of the build or checkout ``original``, unless it has to stay."""
        try:
            self.builds[original] = str(self.part("build", files(), homed(original)))
        except _builds.StaysError as exc:
            self.stay[original] = str(exc)
        except OSError as exc:
            said = os.path.basename(exc.filename or "") or "a file of it"
            self.stay[original] = f"{said} cannot be read: {exc.strerror or exc}"

    def with_builds(self, variables: Mapping[str, str]) -> dict[str, str]:
        """``variables``, leading into the copies of the local builds, made now."""
        prefixes = _builds.prefixes(variables)
        for prefix in prefixes:
            self.build(prefix, partial(_builds.installation, prefix, self.scratch))
        before = variables.get("LD_LIBRARY_PATH", "")
        while self.builds:
            places = {each: self.builds.get(each, each) for each in prefixes}
            now = _builds.moved(before, self.builds)
            differ = _builds.loading_otherwise(places, before, now)
            if not differ:
                break
            why = dict.fromkeys(differ, "a library of it would load another file than now")
            if not any(each in self.builds for each in why):  # one that stays loads an original
                why = {
                    each: f"{homed(user)}, which is not copied either, loads a library of it"
                    for user, used in differ.items()
                    for each in used
                }
            for prefix in [each for each in why if each in self.builds] or list(self.builds):
                self.parts.pop(os.path.basename(self.builds.pop(prefix)), None)
                self.stay[prefix] = why.get(prefix, "what its libraries load cannot be compared")
        self.refused = [each for each in prefixes if each in self.stay]
        for name in _builds.CHECKOUTS:
            given = variables.get(name, "")
            root = os.path.normpath(given)
            moved = _builds.moved(given, self.builds) != given
            if overlays.is_local(given) and not moved and root not in self.stay:
                self.build(root, partial(_builds.checkout, root, prefixes))
        return {
            name: _builds.moved(value, self.builds, _builds.searched(name))
            for name, value in variables.items()
        }

    def environment(self) -> Frozen:
        variables = {
            name: _absolute(name, value)
            for name, value in carried_variables().items()
            if not NOT_CARRIED.fullmatch(name)
        }
        secret = [n for n, v in variables.items() if secrets_in(os.fsencode(f"{n}={v}"))]
        for name in secret:
            del variables[name]
        variables = self.with_builds(variables)
        for each in self.kept:
            package = each.info.removesuffix(".dist-info").rpartition("-")[0]
            self.check_seen(f"The package {package} (pip install -e)", [each.project])
        for name, value in variables.items():
            if name in ("KEY4HEP_STACK", *_builds.CHECKOUTS) or (
                overlays.role_of(name) is not None and name != "PYTHONPATH"
            ):
                entries = re.split(r"[:\s]+", value) if name == "LD_PRELOAD" else value.split(":")
                self.check_seen(name, entries)
        given = variables.get("PYTHONPATH")
        # set to nothing, it is as if unset; an empty entry would be the working directory
        entries = [self.directory(e) for e in given.split(os.pathsep)] if given else []
        self.check_seen("PYTHONPATH", entries)
        variables["PYTHONPATH"] = os.pathsep.join([self.own(), *entries])
        variables["PYTHONUSERBASE"] = self.user_base()
        variables["PATH"], unseen = self.path(variables.get("PATH", os.defpath))
        variables["PATH"] = self.with_python(variables["PATH"])
        lines = [f"export {name}={shlex.quote(value)}" for name, value in sorted(variables.items())]
        kept = tuple(dict.fromkeys([*self.stay, *(each.project for each in self.kept)]))
        parts = tuple(self.parts.values())
        originals = {os.path.basename(copy): path for path, copy in self.builds.items()}
        hooked = "Python would not import a copy of what pip install -e put there"
        why = {each.project: hooked for each in self.kept}
        why |= {path: reason for path, reason in self.stay.items() if reason}
        left_out = (tuple(secret), tuple(unseen))
        return Frozen(tuple(lines), parts, *left_out, kept, originals, why, self.code)


def _same(one: str | Path, other: str | Path) -> bool:
    """Whether both paths lead to the same place, however they are written."""
    return os.path.realpath(one) == os.path.realpath(other)


def _absolute(name: str, value: str) -> str:
    """The ``value`` of the variable ``name`` with each relative entry that is there made absolute:
    it is read from the directory k4opt was started in, and the study runs in another."""
    if not _builds.searched(name) and name not in _builds.CHECKOUTS:
        return value

    def there(found: re.Match[str]) -> str:
        entry = found[0]
        if name == "LD_PRELOAD" and "/" not in entry:  # looked up on the library path
            return entry
        return os.path.abspath(entry) if os.path.exists(entry) else entry

    return re.sub(r"[^:\s]+" if name == "LD_PRELOAD" else "[^:]+", there, value)


def _asked_first() -> set[str]:
    """The modules whose import hooks Python asks before it looks on its path."""
    found: set[str] = set()
    for finder in sys.meta_path:
        if finder is importlib.machinery.PathFinder:
            break
        found.add((finder if isinstance(finder, type) else type(finder)).__module__)
    return found


def _certain(package: overlays.Editable, early: set[str]) -> bool:
    """Whether a copy of ``package``, on the path, is what Python imports: no hook of its is asked
    before the path (meson-python, scikit-build-core), and a directory on the path leads to it, or
    setuptools' hook says where each of its packages is."""
    if not early.isdisjoint(package.hooks):
        return False
    if package.paths:
        return True
    places = package.places
    return places is not None and not package.namespaces and not any("." in name for name in places)


def _site_directories() -> list[str]:
    """The site directories to copy: the virtual environment's and the user's, in the order Python
    reads them. Those of the Python it was made from are that one's still."""
    found = []
    if sys.prefix != sys.base_prefix:
        inside = os.path.realpath(sys.prefix) + os.sep
        found = [d for d in site.getsitepackages() if os.path.realpath(d).startswith(inside)]
    if site.ENABLE_USER_SITE:
        found.append(site.getusersitepackages())
    # once each: lib64 may be a link to lib
    by_place = {os.path.realpath(each): each for each in reversed(found) if os.path.isdir(each)}
    return [each for each in found if by_place.get(os.path.realpath(each)) == each]


def _of_a_build(entry: str) -> bool:
    """Whether the directory ``entry`` holds the Python modules of a local build whose libraries are
    loaded too, as ``k4_local_repo`` sets one up. They may read any file of the build by its place
    beside them, and a rebuild stops the study whether they are copied or not."""
    if any(_same(entry, each) for each in _site_directories()):
        return False
    found = re.fullmatch(r"(.+)/(python|lib(64)?/python[\d.]+/site-packages)", entry)
    if found is None:
        return False
    values = [os.environ.get(n, "") for n, role in overlays.ROLES.items() if role == "libraries"]
    loaded = {os.path.realpath(e) for value in values for e in value.split(os.pathsep) if e}
    return any(os.path.realpath(f"{found[1]}/{name}") in loaded for name in ("lib", "lib64"))


def _own_metadata(entry: str) -> list[str]:
    """The metadata of k4opt in the directory ``entry`` of Python's path, if it is there."""
    try:
        names = os.listdir(entry)
        return [name for name in names if re.fullmatch(r"k4opt-[^-]+\.dist-info", name)]
    except OSError:
        return []


def _beside(entry: str, listed: Mapping[str, Path]) -> dict[str, Path] | None:
    """The other files of the directory ``entry``, which its modules may read, but credentials and
    what no workspace's copy holds; ``None`` if they are too many or too large to copy."""
    root, found, size = Path(entry), {}, 0
    secret = of_the_account()
    for name in _snapshot.walked(root):
        path = root / name
        if name in listed or name.endswith(".pyc") or not path.is_file():
            continue
        if credentials_named(name) or secret(path) or secret(os.path.realpath(path)):
            continue
        found[name] = Path(os.path.realpath(path))
        size += path.stat().st_size
        if len(found) > overlays.MAX_FILES or size > _snapshot.LIMIT:
            return None
    return found


def _real(path: str) -> str:
    return os.path.realpath(path)


def _of_namespaces(entry: str) -> dict[str, Path]:
    """The files of the packages without ``__init__.py`` in the site directory ``entry``: also the
    libraries and data of a wheel (``nvidia/…``), which may hold no module at all."""
    found = {}
    for top in os.listdir(entry):
        directory = Path(entry, top)
        if not top.isidentifier() or top == "__pycache__" or not directory.is_dir():
            continue
        if not any(directory.glob("__init__.*")):
            for name in _snapshot.walked(directory):
                path = directory / name
                if path.is_file() and path.suffix != ".pyc":
                    found[f"{top}/{name}"] = Path(os.path.realpath(path))
    return found


def _for_any_python(program: str, directory: str) -> bytes | None:
    """The script ``program`` of the ``bin`` ``directory`` of a virtual environment, run by the
    first ``python3`` on ``PATH`` in place of that environment's; ``None`` for what does not run
    on it. Where the path of an interpreter is long, installers write a script of the shell that
    is also one of Python (``#!/bin/sh``, then ``'''exec' PYTHON "$0" "$@"``)."""
    with open(program, "rb") as file:
        if file.read(2) != b"#!":  # compiled, and maybe large
            return None
        script = b"#!" + file.read()
    # what "pip install --user" writes runs on the environment it was called in
    own = os.path.join(sys.prefix, "bin") if sys.prefix != sys.base_prefix else directory
    given = {path(each) for each in (directory, own) for path in (os.path.normpath, _real)}
    pythons = tuple(os.fsencode(os.path.join(each, "python")) for each in given)
    first, _, rest = script.partition(b"\n")
    if first == b"#!/bin/sh" and rest.startswith(b"'''exec' "):
        command, _, rest = rest.partition(b"\n")
        if not any(python in command for python in pythons):
            return None
        rest = rest.partition(b"\n")[2]  # the line that ends the string: ' '''
        return b"#!/usr/bin/env python3\n" + rest
    words = first.removeprefix(b"#!").split(None, 1)
    if not words or not words[0].startswith(pythons):
        return None
    if len(words) > 1:
        return b"#!/usr/bin/env -S python3 " + words[1] + b"\n" + rest
    return b"#!/usr/bin/env python3\n" + rest


def _other_python(path: str) -> str | None:
    """What the first ``python3`` on ``path``, which runs the study, is, if it is not of the version
    of this process's; ``None`` if it is."""
    ours = f"{sys.version_info.major}.{sys.version_info.minor}"
    found = shutil.which("python3", path=path)
    if found is not None and os.path.realpath(found) == os.path.realpath(sys.executable):
        return None
    said = "none"
    if found is not None:
        show = "import sys; print('%d.%d' % sys.version_info[:2])"
        done = subprocess.run([found, "-c", show], capture_output=True, text=True, check=False)
        said = done.stdout.strip() or f"{found}, which does not run"
    return None if said == ours else said
