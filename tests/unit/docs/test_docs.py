"""The documentation against the code: every YAML block parses, every k4opt command line parses,
every included file exists, the examples
of evaluators work, every example problem and study loads and judges by metrics its
evaluators declare, the reference tables list exactly the keys the code accepts, and the
generated command-line reference is current. Needs no Key4hep stack."""

from __future__ import annotations

import re
import shlex
import subprocess
import sys
import textwrap
import types
import typing
from collections.abc import Mapping
from pathlib import Path

import pytest
import yaml

from k4opt import evaluation
from k4opt.cli import build_parser
from k4opt.evaluation import Evaluator, define, load_evaluator
from k4opt.execution import check_evaluators
from k4opt.optimization import _config as study_config
from k4opt.optimization import load_study
from k4opt.problem import _evaluators, _parameters, read_problem
from k4opt.problem import config as problem_config

REPO = Path(__file__).resolve().parents[3]
DOCS = REPO / "docs"
WORKSPACE = REPO / "examples" / "workspace"
PAGES = [*sorted(DOCS.rglob("*.md")), REPO / "README.md"]
PROBLEMS = sorted((WORKSPACE / "problems").glob("*.yaml"))
STUDIES = sorted((WORKSPACE / "studies").glob("*.yaml"))

FENCE = re.compile(
    r"^(?P<indent> *)```(?P<lang>[\w-]*)[^\n]*\n(?P<body>.*?)^(?P=indent)```", re.M | re.S
)
SNIPPET = re.compile(r'^--8<-- "(?P<path>[^":]+)(?::[0-9:]*)?"$', re.M)
INCLUDE = re.compile(r"^-+ *8 *<.*$", re.M)  # every include, also one a formatter mangled


def ids(path: Path) -> str:
    return str(path.relative_to(REPO))


def blocks(language: str) -> list[tuple[Path, str]]:
    return [
        (page, match["body"])
        for page in PAGES
        for match in FENCE.finditer(page.read_text())
        if match["lang"] == language and not SNIPPET.search(match["body"])
    ]


@pytest.mark.parametrize(
    ("page", "body"), blocks("yaml"), ids=lambda v: ids(v) if isinstance(v, Path) else ""
)
def test_every_yaml_block_parses(page: Path, body: str) -> None:
    # fragments may elide a list with [...]; the tags of composed files are read as data
    loader = type("Loader", (yaml.SafeLoader,), {})
    loader.add_multi_constructor("!", lambda loader, suffix, node: None)
    yaml.load(body, Loader=loader)  # a SafeLoader that ignores k4opt's tags


ATTRIBUTES = re.compile(r"\w+(: \w+| = (Events|Results))")  # of an evaluator, without its class


@pytest.mark.parametrize(
    ("page", "body"),
    [
        (page, body)
        for page, body in blocks("python")
        if "(Evaluator)" in body or "load_evaluator(" in body or ATTRIBUTES.match(body)
    ],
    ids=lambda v: ids(v) if isinstance(v, Path) else v.splitlines()[0],
)
def test_every_evaluator_in_the_docs_works(
    page: Path, body: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if ATTRIBUTES.match(body):
        body = (
            f"class Shown(Evaluator):\n{textwrap.indent(body, '    ')}    def evaluate(self): ...\n"
        )
    monkeypatch.chdir(WORKSPACE)  # an excerpt leaves out imports, never its classes
    module = types.ModuleType("example")
    monkeypatch.setitem(sys.modules, "example", module)
    names = vars(module)
    names |= {name: getattr(evaluation, name) for name in evaluation.__all__}
    names |= {"Literal": typing.Literal, "Mapping": Mapping, "Path": Path}
    exec(compile(body, ids(page), "exec"), names)
    made = [x for x in names.values() if isinstance(x, type) and x.__module__ == "example"]
    for cls in made:
        assert issubclass(cls, Evaluator)
        define(cls)
    tests = [each for name, each in names.items() if name.startswith("test_")]
    for test in tests:
        test()
    assert made or tests


def command_lines() -> list[tuple[Path, str]]:
    """Every k4opt command: a line of a bash block, or a "$ " line of a console block."""
    lines = []
    for language, prompt in (("bash", ""), ("console", "$ ")):
        for page, body in blocks(language):
            for line in body.splitlines():
                line = line.split("  #")[0].strip()
                if line.startswith(f"{prompt}k4opt "):
                    lines.append((page, line.removeprefix(prompt)))
    return lines


@pytest.mark.parametrize(
    ("page", "line"), command_lines(), ids=lambda v: ids(v) if isinstance(v, Path) else v
)
def test_every_k4opt_command_line_parses(page: Path, line: str) -> None:
    arguments = shlex.split(line)[1:]
    if arguments in (["--help"], ["--version"]) or "--help" in arguments:
        return
    build_parser().parse_args(arguments)


def includes() -> list[tuple[Path, str]]:
    return [(page, m[0]) for page in PAGES for m in INCLUDE.finditer(page.read_text())]


@pytest.mark.parametrize(
    ("page", "line"), includes(), ids=lambda v: ids(v) if isinstance(v, Path) else v
)
def test_every_include_names_an_existing_file_and_lines(page: Path, line: str) -> None:
    match = SNIPPET.fullmatch(line)
    assert match, f"{ids(page)}: malformed include {line!r}"
    path = REPO / match["path"]
    assert path.is_file(), f"{ids(page)} includes {match['path']}, which does not exist"
    first = re.search(r':(\d+):[0-9]*"$', line)
    if first:  # a range starts where the content starts, not at a blank line
        lines = path.read_text().splitlines()
        assert lines[int(first[1]) - 1].strip(), f"{ids(page)}: {line} starts at a blank line"


@pytest.mark.parametrize("path", PROBLEMS, ids=ids)
def test_every_example_problem_is_valid(path: Path) -> None:
    spec = read_problem(path)
    for entry in spec.evaluators:
        file = entry.implementation.split(":")[0]
        assert (WORKSPACE / file).is_file(), f"{entry.binding}: {file} does not exist"


@pytest.mark.parametrize("path", STUDIES, ids=ids)
def test_every_example_study_judges_by_declared_metrics(path: Path) -> None:
    study = load_study(path)
    criteria = study.criteria()
    classes = {
        entry.binding: load_evaluator(str(WORKSPACE / entry.implementation))
        for entry in study.problem.evaluators
    }
    check_evaluators(study.problem, classes, [criteria] if criteria else [])


def table_keys(page: Path, heading: str) -> set[str]:
    """The keys in the first column of the first table under ``heading``."""
    text = page.read_text()
    start = text.index(f"\n{heading}\n")
    section = text[start + len(heading) + 2 :]
    keys: set[str] = set()
    in_table = False
    for line in section.splitlines():
        if line.startswith("|"):
            in_table = True
            first = line.split("|")[1]
            keys.update(re.findall(r"`([a-z_]+)`", first))
        elif in_table:
            break
    return keys


REFERENCE = DOCS / "reference"


@pytest.mark.parametrize(
    ("page", "heading", "accepted"),
    [
        ("problem.md", "## Top level", problem_config._TOP_KEYS),
        ("problem.md", "## `geometry`", problem_config._GEOMETRY_KEYS),
        ("problem.md", "### Geometry changes", problem_config._CHANGE_KEYS),
        ("problem.md", "## `parameters`", _parameters._KEYS),
        ("problem.md", "### Targets", _parameters._TARGETS),
        ("problem.md", "## `evaluators`", _evaluators._KEYS),
        ("study.md", "## Top level", study_config._TOP),
        ("study.md", "## `optimization`", study_config._TOP_LEVEL),
        ("study.md", "### Nested levels", study_config._INNER),
    ],
)
def test_the_reference_tables_list_exactly_the_accepted_keys(
    page: str, heading: str, accepted: tuple[str, ...]
) -> None:
    assert table_keys(REFERENCE / page, heading) == set(accepted)


def test_the_command_line_reference_is_current() -> None:
    result = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "cli_reference.py"), "--check"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
