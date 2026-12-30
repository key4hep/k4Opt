"""The components of k4opt depend on each other one way only, and never on another's private
modules: what defines a problem knows nothing of its records, nor do records of what executes
candidates."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from k4opt.revision import NO_STAGE_CODE

PACKAGE = Path(__file__).resolve().parents[2] / "k4opt"
# each component may use only those before it
ORDER = (
    "init",
    "auth",
    "geometry",
    "ddsim",
    "k4run",
    "software",
    "evaluation",
    "study",
    "measurement",
    "plan",
    "problem",
    "record",
    "execution",
    "optimization",
    "publication",
    "hub",
    "visualization",
)


def imports(path: Path) -> list[str]:
    """Every module ``path`` imports from k4opt, by its dotted name."""
    found = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom):
            package = ("k4opt", *path.relative_to(PACKAGE).parent.parts)
            above = package[: len(package) + 1 - node.level] if node.level else ()
            module = ".".join([*above, *filter(None, [node.module])])
            if module.split(".")[0] == "k4opt":
                found.append(module)
                found += [f"{module}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.Import):
            found += [alias.name for alias in node.names if alias.name.startswith("k4opt")]
    return found


@pytest.mark.parametrize("component", ORDER)
def test_a_component_uses_only_those_before_it_and_their_non_private_modules(
    component: str,
) -> None:
    later, wrong = ORDER[ORDER.index(component) + 1 :], []
    for path in sorted((PACKAGE / component).rglob("*.py")):
        for name in imports(path):
            parts = name.split(".")
            if len(parts) < 2 or parts[1] == component or parts[1] not in ORDER:
                continue
            if parts[1] in later:
                wrong.append(f"{path.relative_to(PACKAGE)}: {name} (a later component)")
            elif len(parts) > 2 and parts[2].startswith("_"):
                wrong.append(f"{path.relative_to(PACKAGE)}: {name} (a private module)")
    assert wrong == []


def test_nothing_that_runs_a_stage_imports_what_its_signature_leaves_out() -> None:
    assert all((PACKAGE / name / "__init__.py").is_file() for name in NO_STAGE_CODE)
    seen, wrong = set(), []
    # its commands are those of the whole program, and run a stage only through the rest
    pending = [p for p in sorted((PACKAGE / "execution").rglob("*.py")) if p.name != "cli.py"]
    while pending:
        path = pending.pop()
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        for name in imports(path):
            parts = name.split(".")[1:]
            if parts and parts[0] in NO_STAGE_CODE:
                wrong.append(f"{path.relative_to(PACKAGE)}: {name}")
            for depth in range(len(parts) + 1):  # importing a.b.c runs a and a.b first
                module = PACKAGE.joinpath(*parts[:depth])
                pending += [module / "__init__.py", module.with_suffix(".py")]
    assert wrong == [] and PACKAGE / "ddsim" / "run.py" in seen


def test_only_the_visualization_imports_plotly_and_nothing_optuna_plots() -> None:
    wrong = []
    for path in sorted(PACKAGE.rglob("*.py")):
        component = path.relative_to(PACKAGE).parts[0]
        for name in imports_any(path):
            top = name.split(".")[0]
            if name.startswith(("optuna.visualization", "optuna_dashboard")):
                wrong.append(f"{path.relative_to(PACKAGE)}: {name}")
            elif top == "plotly" and component != "visualization":
                wrong.append(f"{path.relative_to(PACKAGE)}: {name} (only k4opt.visualization)")
    assert wrong == []


def imports_any(path: Path) -> list[str]:
    """Every module ``path`` imports, by its dotted name."""
    found = []
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.ImportFrom) and node.module and not node.level:
            found.append(node.module)
        elif isinstance(node, ast.Import):
            found += [alias.name for alias in node.names]
    return found


def test_only_the_optuna_strategy_imports_optuna() -> None:
    """Optuna is one strategy of the optimization component: running a study of another, reading
    any study back, publishing and drawing it need none of it."""
    wrong = [
        f"{path.relative_to(PACKAGE)}: {name}"
        for path in sorted(PACKAGE.rglob("*.py"))
        for name in imports_any(path)
        if name.split(".")[0] == "optuna"
        and path.relative_to(PACKAGE).as_posix() != "optimization/_optuna.py"
    ]
    assert wrong == []


def test_a_relative_import_is_seen_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(globals(), "PACKAGE", tmp_path)
    (tmp_path / "execution").mkdir()
    for name in ("a.py", "__init__.py"):
        (path := tmp_path / "execution" / name).write_text(
            "from ..hub import x\nfrom . import b\nfrom .c import d\nfrom .. import e\n"
        )
        found = ["k4opt.hub", "k4opt.execution", "k4opt.execution.c", "k4opt"]
        assert [each for each in imports(path) if each in found] == found
