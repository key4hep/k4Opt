"""A k4OptHub checkout as the catalog reads it: the files git tracks, and what their texts say."""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from k4opt.errors import K4OptError

FORMAT = "k4opt.hub/1"
REPOSITORY = "https://github.com/key4hep/k4OptHub"
HOLDS = ("evaluators", "problems", "samples", "studies")
"""The directories whose every file is of the catalog; what they refer to may be elsewhere."""

type Entry = dict[str, Any]


class HubError(K4OptError):
    """The checkout holds something no catalog can be made from; the message names the file."""


def read_yaml(text: str, path: str) -> Any:
    """The YAML ``text`` of the file ``path``, ``{}`` for an empty one."""
    try:
        return yaml.safe_load(text) or {}
    except (yaml.YAMLError, ValueError) as exc:  # a date that is none is a ValueError
        raise HubError(f"{path}: {exc}") from exc


def read_labels(text: str) -> dict[str, list[str]]:
    """The labels an evaluator may have, by group: labels.yaml."""
    held = read_yaml(text, "labels.yaml")
    if not isinstance(held, dict) or not all(isinstance(each, list) for each in held.values()):
        raise HubError("labels.yaml: must hold a list of labels for each group")
    return {str(group): [str(label) for label in labels] for group, labels in held.items()}


@dataclass
class Hub:
    """A k4OptHub checkout: the files git tracks, and what was noticed while reading them."""

    root: Path
    revision: str
    modified: bool  # tracked files differ from the revision: it does not describe them
    tracked: frozenset[str]
    titles: Mapping[str, str] = field(default_factory=dict)
    labels: Mapping[str, list[str]] = field(default_factory=dict)
    added: Mapping[str, str] = field(default_factory=dict)  # the day each file was first committed
    warnings: list[str] = field(default_factory=list)

    def files(self, directory: str, name: str) -> list[str]:
        """The tracked files below ``directory`` whose name matches the glob ``name``."""
        below = (path for path in self.tracked if path.startswith(f"{directory}/"))
        return sorted(path for path in below if Path(path).match(name))

    def text(self, path: str) -> str:
        try:
            return (self.root / path).read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise HubError(f"{path}: must be text in UTF-8: {exc}") from exc

    def part(self, path: Path, what: str) -> list[str]:
        """The files of the checkout that ``path`` names, itself or those of a directory; none for
        a path elsewhere. Refuses one that is not there or that git does not track: a catalog of a
        revision must not depend on it. Refuses a link to another directory in one, too. ``what``
        names it in the message."""
        path = Path(os.path.abspath(path))
        if not path.is_relative_to(self.root):
            return []
        if not path.exists():
            raise HubError(f"{what} is no file of k4OptHub")
        below = sorted(path.rglob("*")) if path.is_dir() else [path]
        for each in below:  # a run reads what is behind it, which git knows by other paths
            if each != path and each.is_symlink() and each.is_dir():
                link = each.relative_to(self.root).as_posix()
                raise HubError(
                    f"{what}: {link} is a link to a directory; put the files themselves there"
                )
        inside = (p for p in below if p == path or (p.is_file() and p.suffix != ".pyc"))
        files = [p.relative_to(self.root).as_posix() for p in inside]
        self.check_tracked(files, what)
        return sorted(files)

    def check_tracked(self, files: Iterable[str], what: str) -> None:
        if lost := sorted(set(files) - self.tracked):
            raise HubError(f"{what}: git does not track {', '.join(lost)}; 'git add' it")


def _git(root: Path, *arguments: str) -> str:
    # safe.directory: in a container the checkout belongs to another user
    command = ["git", "-c", "safe.directory=*", "--no-optional-locks", *arguments]
    try:
        done = subprocess.run(command, cwd=root, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        said = (getattr(exc, "stderr", "") or str(exc)).strip()
        raise HubError(f"{root}: git cannot say what it holds: {said}") from None
    return done.stdout


def _added(root: Path) -> dict[str, str]:
    """The day each file was first committed (``2026-12-05``), also under an earlier name; a file
    that was deleted and is there again counts from its return. Empty for a checkout without its
    whole history, which cannot say it."""
    if _git(root, "rev-parse", "--is-shallow-repository").strip() != "false":
        return {}
    # oldest first; one walk for all files: 'git log --follow' takes a copy for a renamed file
    listed = _git(
        root, "-c", "log.showSignature=false", "log", "--reverse", "--topo-order", "--date=short",
        "--format=%x01%cd", "--name-status", "--find-renames", "--diff-filter=ADR", "-z",
    )  # fmt: skip
    added: dict[str, str] = {}
    for commit in listed.split("\x01")[1:]:
        day, *changes = (part.strip("\n") for part in commit.split("\0"))
        parts = iter(part for part in changes if part)
        new = {}
        for status in parts:
            path, first = next(parts), day
            if status != "A":  # the name is free again, also for another file of this commit
                first = added.pop(path, day)
            if status != "D":
                new[path if status == "A" else next(parts)] = first
        for path, first in new.items():
            added.setdefault(path, first)  # two branches may both have added it
    return added


def open_hub(root: Path) -> Hub:
    """The checkout ``root``. Its revision comes from git, so a copy without git is refused."""
    root = root.expanduser().resolve()
    if not (root / "studies").is_dir():
        raise HubError(f"{root} is no k4OptHub checkout: it has no studies/")
    if not (root / ".git").exists():
        raise HubError(f"{root} is no git checkout: clone {REPOSITORY}.git")
    listed = _git(root, "ls-files", "-z").split("\0")
    others = _git(root, "ls-files", "-z", "--others", "--exclude-standard", "--", *HOLDS)
    unknown = sorted(path for path in others.split("\0") if path)
    below = tuple(f"{directory}/" for directory in HOLDS)
    tracked = frozenset(path for path in listed if path and (root / path).is_file())
    hub = Hub(
        root=root,
        revision=_git(root, "rev-parse", "HEAD").strip(),
        modified=bool(_git(root, "status", "--porcelain", "--untracked-files=no")),
        tracked=tracked,
        added=_added(root),
    )
    if "titles.yaml" in tracked:
        titles = read_yaml(hub.text("titles.yaml"), "titles.yaml")
        if not isinstance(titles, dict) or not all(isinstance(t, str) for t in titles.values()):
            raise HubError("titles.yaml: must map the path of a problem to its title")
        hub.titles = titles
    if "labels.yaml" in tracked:
        hub.labels = read_labels(hub.text("labels.yaml"))
    if other := [
        path for path in sorted(tracked) if path.startswith(below) and path.endswith(".yml")
    ]:
        hub.warnings.append(f"left out: {', '.join(other)}: name a study or a problem .yaml")
    if hub.modified:
        hub.warnings.append(f"the checkout has changes that are not in {hub.revision[:7]}")
    if unknown:
        hub.warnings.append(f"left out until you 'git add' them: {', '.join(unknown)}")
    return hub


def pin(hub: Hub) -> str | None:
    """The commit of k4opt that k4OptHub runs with."""
    text = hub.text("requirements.txt") if "requirements.txt" in hub.tracked else ""
    found = re.search(r"^k4opt @ git\+https://github.com/key4hep/k4Opt@([0-9a-f]+)", text, re.M)
    return found[1] if found else None


def paragraphs(text: str) -> list[str]:
    """The paragraphs of a docstring, each on one line, its literals written as in Markdown."""
    text = text.replace("``", "`")
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]


def note(text: str) -> str | None:
    """What the comment at the top of a YAML file says, without its indented lines (commands)."""
    lines = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        lines.append("" if line.startswith("#  ") else line.lstrip("#").strip())
    return "\n\n".join(paragraphs("\n".join(lines))) or None


def first_sentence(text: str | None) -> str | None:
    """The first sentence of ``text``, which stands in for a title."""
    return re.split(r"(?<=[.?!])\s", text)[0].rstrip(".") if text else None


def without_example(paragraph: str) -> str:
    """``paragraph`` without the words that introduce a literal block, which is not shown."""
    return re.sub(r"(^|(?<=[.?!])\s+)[^.?!]*::$", "", paragraph).strip()


def applicability(docstring: str) -> str | None:
    """Which detectors an evaluator says it applies to: its section ``Applicability``, or its
    paragraph that starts with ``**For which`` or ``Works for``. No other text is taken for it."""
    section = re.search(
        r"^Applicability\n-+\n(.*?)(?=^[^\n]+\n(?:-{3,}|={3,})$|\Z)", docstring, re.M | re.S
    )
    if section:  # without its literal blocks, which hold settings, say
        found = paragraphs(re.sub(r"(::\n)(?:[ \t]+.*\n|\n)+", r"\1\n", section[1]))
    else:
        marked = (p for p in paragraphs(docstring) if p.startswith(("**For which", "Works for")))
        found = [next(marked, "")]
    return "\n\n".join(p for p in map(without_example, found) if p) or None
