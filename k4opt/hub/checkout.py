"""A k4OptHub checkout as the catalog reads it: the files git tracks, and what their texts say."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from k4opt.errors import K4OptError

FORMAT = "k4opt.hub/1"
REPOSITORY = "https://github.com/key4hep/k4OptHub"
DOCS = "https://key4hep.github.io/k4Opt/hub/explore"
HOLDS = ("evaluators", "problems", "samples", "studies")
"""The directories whose every file is of the catalog; what they refer to may be elsewhere."""

type Entry = dict[str, Any]


class HubError(K4OptError):
    """The checkout holds something no catalog can be made from; the message names the file."""


def read_labels(text: str) -> dict[str, list[str]]:
    """The labels an evaluator may have, by group: labels.yaml."""
    held = yaml.safe_load(text) or {}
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
    titles: Mapping[str, str]
    labels: Mapping[str, list[str]]
    warnings: list[str] = field(default_factory=list)

    def files(self, directory: str, name: str) -> list[str]:
        """The tracked files below ``directory`` whose name matches the glob ``name``."""
        below = (path for path in self.tracked if path.startswith(f"{directory}/"))
        return sorted(path for path in below if Path(path).match(name))

    def text(self, path: str) -> str:
        return (self.root / path).read_text(encoding="utf-8")


def _git(root: Path, *arguments: str) -> str:
    # safe.directory: in a container the checkout belongs to another user
    command = ["git", "-c", "safe.directory=*", "--no-optional-locks", *arguments]
    try:
        done = subprocess.run(command, cwd=root, check=True, capture_output=True, text=True)
    except (OSError, subprocess.CalledProcessError) as exc:
        said = (getattr(exc, "stderr", "") or str(exc)).strip()
        raise HubError(f"{root}: git cannot say what it holds: {said}") from None
    return done.stdout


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
    tracked = frozenset(path for path in listed if path and (root / path).is_file())
    titles = yaml.safe_load((root / "titles.yaml").read_text()) if "titles.yaml" in tracked else {}
    if not isinstance(titles, dict):
        raise HubError("titles.yaml: must map the path of a problem to its title")
    hub = Hub(
        root=root,
        revision=_git(root, "rev-parse", "HEAD").strip(),
        modified=bool(_git(root, "status", "--porcelain", "--untracked-files=no")),
        tracked=tracked,
        titles={str(key): str(title) for key, title in titles.items()},
        labels=read_labels((root / "labels.yaml").read_text()) if "labels.yaml" in tracked else {},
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
