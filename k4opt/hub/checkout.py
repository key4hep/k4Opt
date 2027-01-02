"""A k4OptHub checkout as ``k4opt hub export`` reads it: the files git tracks, their history, and
what the comments of its files say."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from k4opt.errors import K4OptError

FORMAT = "k4opt.hub/1"
REPOSITORY = "https://github.com/key4hep/k4OptHub"
HOLDS = ("measurements", "problems", "studies")
"""The directories whose files are entries of the Hub."""


class HubError(K4OptError):
    """The checkout holds something no ``hub.json`` can be made from; the message names the file."""


@dataclass
class Hub:
    """A k4OptHub checkout: the files git tracks, and what was noticed while reading them."""

    root: Path
    revision: str
    modified: bool  # tracked files differ from the revision: it does not describe them
    tracked: frozenset[str]
    added: dict[str, str] = field(default_factory=dict)  # the day each file was first committed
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

    def check_tracked(self, files: list[str], what: str) -> None:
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
    hub = Hub(
        root=root,
        revision=_git(root, "rev-parse", "HEAD").strip(),
        modified=bool(_git(root, "status", "--porcelain", "--untracked-files=no")),
        tracked=frozenset(path for path in listed if path and (root / path).is_file()),
        added=_added(root),
    )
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


def note(text: str) -> str | None:
    """What the comment at the top of a YAML file says, its paragraphs each on one line, without
    its indented lines (commands)."""
    lines = []
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        lines.append("" if line.startswith("#  ") else line.lstrip("#").strip())
    said = "\n".join(lines).replace("``", "`")
    paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", said.strip()) if p.strip()]
    return "\n\n".join(paragraphs) or None
