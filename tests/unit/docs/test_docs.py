"""The documentation against the code: every example of a study is one k4opt accepts, every class
measures, every command line parses, every included file exists, and the reference tables list
exactly what the code knows. Needs no Key4hep stack."""

from __future__ import annotations

import re
import runpy
import shlex
import shutil
import sys
import types
from pathlib import Path

import pytest
import yaml

from k4opt import Measurement
from k4opt.cli import build_parser
from k4opt.plan import cost_of, explain, plan_of
from k4opt.study import load, schema
from k4opt.study.values import UNITS

REPO = Path(__file__).resolve().parents[3]
DOCS = REPO / "docs"
WORKSPACE = REPO / "examples" / "workspace"
PAGES = [*sorted(DOCS.rglob("*.md")), REPO / "README.md"]
STUDIES = sorted((WORKSPACE / "studies").glob("*.yaml"))

FENCE = re.compile(
    r"^(?P<indent> *)```(?P<lang>[\w-]*)[^\n]*\n(?P<body>.*?)^(?P=indent)```", re.M | re.S
)
SNIPPET = re.compile(r'^--8<-- "(?P<path>[^":]+)(?::[0-9:]*)?"$', re.M)
INCLUDE = re.compile(r"^-+ *8 *<.*$", re.M)  # every include, also one a formatter mangled


def ids(value: object) -> str:
    if isinstance(value, Path):
        return str(value.relative_to(REPO))
    return str(value).splitlines()[0]


def blocks(language: str) -> list[tuple[Path, str]]:
    return [
        (page, match["body"])
        for page in PAGES
        for match in FENCE.finditer(page.read_text())
        if match["lang"] == language and not SNIPPET.search(match["body"])
    ]


def is_study(body: str) -> bool:
    return set(yaml.safe_load(body) or ()) <= set(schema.STUDY.keys)  # or a comment alone


@pytest.mark.parametrize(("page", "body"), blocks("yaml"), ids=ids)
def test_every_yaml_example_is_a_part_of_a_study_or_a_profile(
    page: Path, body: str, tmp_path: Path
) -> None:
    if not is_study(body):
        assert page.name in ("profiles.md", *(f"run-{x}.md" for x in RUNS)), "no key of a study"
        return
    file = tmp_path / "study.yaml"
    file.write_text(body if "k4opt: 1" in body else f"k4opt: 1\n{body}")
    # in place of the files it takes over, one that says what the examples change
    for name in re.findall(r"\w+/\w+\.yaml", body):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        removed = "optimize: {trials: 1}\n" if "optimize: null" in body else ""
        (tmp_path / name).write_text(
            f"k4opt: 1\nsimulation: {{with: {{physics.list: FTFP_BERT}}}}\n{removed}"
        )
    load(file, whole=False)


RUNS = ("on-htcondor", "on-slurm", "in-a-container")


@pytest.mark.parametrize(("page", "body"), [x for x in blocks("yaml") if "<<:" in x[1]], ids=ids)
def test_every_example_of_shared_settings_measures_with_them(
    page: Path, body: str, tmp_path: Path
) -> None:
    shutil.copytree(WORKSPACE, tmp_path / "w", ignore=shutil.ignore_patterns("runs", "__pycache__"))
    (tmp_path / "w" / "studies" / "shared.yaml").write_text(f"k4opt: 1\n{body}")
    plan = plan_of(load(tmp_path / "w" / "studies" / "shared.yaml"))
    written = yaml.safe_load(body)["measurements"]  # PyYAML merges as a study file does
    assert not plan.unknown and {n: m.given for n, m in plan.measurements.items()} == {
        name: each["with"] for name, each in written.items()
    }


@pytest.mark.parametrize(
    ("page", "body"), [x for x in blocks("python") if "(Measurement)" in x[1]], ids=ids
)
def test_every_class_in_the_docs_measures_what_it_says(
    page: Path, body: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = types.ModuleType("example")
    monkeypatch.setitem(sys.modules, "example", module)
    exec(compile(body, ids(page), "exec"), vars(module))
    made = [x for x in vars(module).values() if isinstance(x, type) and x.__module__ == "example"]
    assert made
    for cls in made:
        assert issubclass(cls, Measurement)
        assert cls.k4opt.metrics
    for name, each in list(vars(module).items()):
        if name.startswith("test_"):
            each()


def command_lines() -> list[tuple[Path, str]]:
    return [
        (page, line.split("  #")[0].strip())
        for page, body in blocks("bash")
        for given in body.splitlines()
        for line in given.split(" && ")
        if line.strip().startswith("k4opt ")
    ] + [  # what the script tells a person to run
        (script, line.strip())
        for script in (REPO / "scripts" / "setup-host.sh",)
        for line in script.read_text().splitlines()
        if line.startswith("  k4opt ")
    ]


@pytest.mark.parametrize(("page", "line"), command_lines(), ids=ids)
def test_every_k4opt_command_line_parses(page: Path, line: str) -> None:
    arguments = shlex.split(line.split(" > ")[0])[1:]
    if "--help" not in arguments and "--version" not in arguments:
        build_parser().parse_args(arguments)


def test_every_link_to_the_docs_from_the_code_leads_to_a_page() -> None:
    link = re.compile(r"key4hep\.github\.io/k4Opt/([a-z/-]*)")
    sources = [
        *(REPO / "k4opt").rglob("*.py"),
        *(REPO / "k4opt" / "init" / "template").iterdir(),
        *(REPO / "studio" / "src").rglob("*.ts*"),
    ]
    found = {page for path in sources for page in link.findall(path.read_text()) if page}
    assert found and [p for p in found if not (DOCS / f"{p.rstrip('/')}.md").is_file()] == []


def includes() -> list[tuple[Path, str]]:
    return [(page, m[0]) for page in PAGES for m in INCLUDE.finditer(page.read_text())]


@pytest.mark.parametrize(("page", "line"), includes(), ids=ids)
def test_every_include_names_an_existing_file(page: Path, line: str) -> None:
    match = SNIPPET.fullmatch(line)
    assert match, f"malformed include {line!r}"
    assert (REPO / match["path"]).is_file()


@pytest.mark.parametrize("path", STUDIES, ids=ids)
def test_every_example_study_can_be_planned(path: Path, tmp_path: Path) -> None:
    # in a copy, as every reader has one of their own
    shutil.copytree(WORKSPACE, tmp_path / "w", ignore=shutil.ignore_patterns("runs", "__pycache__"))
    plan = plan_of(load(tmp_path / "w" / path.relative_to(WORKSPACE)))
    assert not plan.notes
    assert "simulations" in explain(plan, cost_of(plan))


def table_keys(page: str, heading: str) -> set[str]:
    """What the first column of the first table under ``heading`` names."""
    text = (DOCS / "reference" / page).read_text()
    lines = iter(text[text.index(f"\n{heading}\n") + len(heading) + 2 :].splitlines())
    rows = []
    for line in lines:
        if line.startswith("|"):
            rows.append(line)
        elif rows:
            break
    return {key for row in rows for key in re.findall(r"`([\w%/]+)`", row.split("|")[1])}


def keys_of(section: schema.Shape) -> set[str]:
    assert isinstance(section, schema.Section)
    return set(section.keys)


@pytest.mark.parametrize(
    ("heading", "known"),
    [
        ("## Top level", keys_of(schema.STUDY)),
        ("## `samples`", keys_of(schema.SAMPLE)),
        ("## `reconstruction`", keys_of(schema.RECONSTRUCTION)),
        ("## `parameters`", keys_of(schema.PARAMETER)),
        ("## `optimize`", keys_of(schema.OPTIMIZE)),
    ],
)
def test_the_reference_lists_exactly_the_keys_of_a_study(heading: str, known: set[str]) -> None:
    assert table_keys("study.md", heading) == known


def test_the_reference_lists_the_keys_of_a_measurement_and_of_what_it_is_given() -> None:
    text = (DOCS / "reference" / "study.md").read_text()
    section = text[text.index("## `measurements`") : text.index("## `optimize`")]
    named = set(re.findall(r"^\| `(\w+)`", section, re.M))
    assert named == keys_of(schema.MEASUREMENT) | keys_of(schema.REFERENCE)


@pytest.mark.parametrize(
    ("heading", "sections"),
    [
        ("## Top level", (schema.STUDY.keys["geometry"].shape,)),
        ("## `samples`", (schema.SAMPLE.keys["simulation"].shape,)),
        (
            "## `optimize`",
            (
                schema.OBJECTIVE,
                schema.CONSTRAINT,
                schema.CONFIRM,
                schema.INNER,
                schema.INNER.keys["strategy"].shape,
            ),
        ),
    ],
)
def test_the_reference_names_the_keys_inside_a_key(
    heading: str, sections: tuple[schema.Shape, ...]
) -> None:
    text = (DOCS / "reference" / "study.md").read_text()
    start = text.index(f"\n{heading}\n")
    section = text[start : text.find("\n## ", start + 1)]
    named = {key for each in sections for key in keys_of(each)}
    assert [key for key in named if not re.search(rf"[`{{ ]{key}[:`]", section)] == []


def test_the_reference_names_everything_measurements_and_strategies_are_written_with() -> None:
    import k4opt
    import k4opt.measurement
    import k4opt.strategy

    text = "".join((DOCS / "reference" / page).read_text() for page in API)
    public = {*k4opt.__all__, *k4opt.measurement.__all__, *k4opt.strategy.__all__} - SHARED
    assert [name for name in sorted(public) if not re.search(rf"`{name}[`(]", text)] == []


API = ("measurement-api.md", "strategy-api.md")
SHARED = {"ConfigError", "K4OptError", "__version__", "Configured", "Declared", "configure"}
"""What is no part of writing a class: the errors of all of k4opt, and what measurements and
strategies are made of alike."""


def test_the_reference_lists_every_unit() -> None:
    text = (DOCS / "reference" / "study.md").read_text()
    section = text[text.index("## Units") :]
    rows = "".join(re.findall(r"^\|.*$", section, re.M))
    assert set(re.findall(r"`(.+?)`", rows)) == {unit for unit in UNITS if unit != "1"}


def test_the_command_line_reference_is_current() -> None:
    script = runpy.run_path(str(REPO / "scripts" / "cli_reference.py"))
    assert (DOCS / "reference" / "cli.md").read_text() == script["render"]()
