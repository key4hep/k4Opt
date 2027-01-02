"""The components of k4opt depend on each other one way only, and never on another's private
modules: records know nothing of what executes candidates. The engine's model comes before both:
they use it, and it knows neither."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import pytest

import k4opt
import k4opt.strategy
from k4opt import revision
from k4opt.revision import NO_STAGE_CODE

PACKAGE = Path(__file__).resolve().parents[2] / "k4opt"
MODEL = (
    "candidate",
    "contract",
    "errors",
    "resolve",
    "results",
    "spec",
    "stages",
    "statistics",
    "tasks",
)
"""The modules of execution that are the engine's model: what writes records uses them, so they use
nothing of the rest of execution, which uses both."""
# each component may use only those before it
ORDER = (
    "init",
    "auth",
    "geometry",
    "ddsim",
    "k4run",
    "software",
    "study",
    "measurement",
    "strategy",
    "plan",
    "execution model",
    "record",
    "execution",
    "run",
    "hub",
)


def imports(path: Path, *, when_run: bool = False) -> list[str]:
    """Every module ``path`` imports from k4opt, by its dotted name. ``when_run``: only those that
    running it may import, not those of type checking or of a module's names that are loaded when
    first asked for (``__getattr__``)."""
    found = []
    for node in ast.walk(
        _run(ast.parse(path.read_text())) if when_run else ast.parse(path.read_text())
    ):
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


def _run(tree: ast.Module) -> ast.Module:
    """``tree`` without what only type checking runs (its ``else:`` runs), nor a module's
    ``__getattr__``."""
    body: list[ast.stmt] = []
    for node in tree.body:
        if isinstance(node, ast.If) and ast.unparse(node.test) == "TYPE_CHECKING":
            body += node.orelse
        elif not (isinstance(node, ast.FunctionDef) and node.name == "__getattr__"):
            body.append(node)
    tree.body = body
    return tree


def component_of(parts: list[str]) -> str:
    """The component of the module ``k4opt.<parts>``: the model's modules are one of their own."""
    if parts[0] == "execution" and len(parts) > 1 and parts[1] in MODEL:
        return "execution model"
    return parts[0]


def files(component: str) -> list[Path]:
    if component == "execution model":
        return [PACKAGE / "execution" / f"{name}.py" for name in MODEL]
    paths = sorted((PACKAGE / component).rglob("*.py"))
    return [
        path
        for path in paths
        if component_of(list(path.relative_to(PACKAGE).with_suffix("").parts)) == component
    ]


@pytest.mark.parametrize("component", ORDER)
def test_a_component_uses_only_those_before_it_and_their_non_private_modules(
    component: str,
) -> None:
    later, wrong = ORDER[ORDER.index(component) + 1 :], []
    for path in files(component):
        for name in imports(path):
            parts = name.split(".")[1:]
            if not parts or (other := component_of(parts)) == component or other not in ORDER:
                continue
            if other in later:
                wrong.append(f"{path.relative_to(PACKAGE)}: {name} (a later component)")
            elif len(parts) > 1 and parts[1].startswith("_"):
                wrong.append(f"{path.relative_to(PACKAGE)}: {name} (a private module)")
    assert wrong == []


def test_the_model_is_imported_without_the_engine() -> None:
    modules = ", ".join(f"k4opt.execution.{name}" for name in MODEL)
    code = f"import sys, {modules}; print(*(m for m in sys.modules if m.startswith('k4opt.')))"
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    loaded = {name: component_of(name.split(".")[1:]) for name in run.stdout.split()}
    assert "execution model" in loaded.values()
    assert "record" not in loaded.values()
    # of the engine only the package, whose names are loaded when first asked for
    assert [name for name, of in loaded.items() if of == "execution"] == ["k4opt.execution"]


MEASURING = ("_binding.py", "_instances.py", "_measure.py")
"""The modules of execution that bind and call measurement classes: what those classes are reaches a
stage only through what the problem says of it, which its signature holds."""
LAZY = {
    name: "strategy" if name in k4opt.strategy.__all__ else "measurement"
    for name in k4opt.__all__
    if name not in vars(k4opt)
}
"""The component of each name of k4opt that is loaded when first asked for, as its ``__getattr__``
finds it."""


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
        measures = path.parent == PACKAGE / "execution" and path.name in MEASURING
        for name in imports(path, when_run=True):
            parts = name.split(".")[1:]
            if parts and parts[0] in LAZY:
                parts = [LAZY[parts[0]]]
            if parts and parts[0] in NO_STAGE_CODE:
                if not (measures and parts[0] == "measurement"):
                    wrong.append(f"{path.relative_to(PACKAGE)}: {name}")
                continue
            for depth in range(len(parts) + 1):  # importing a.b.c runs a and a.b first
                module = PACKAGE.joinpath(*parts[:depth])
                pending += [module / "__init__.py", module.with_suffix(".py")]
    assert wrong == [] and PACKAGE / "ddsim" / "run.py" in seen
    assert {PACKAGE / "execution" / name for name in MEASURING} <= seen


def test_what_only_type_checking_or_a_lazy_name_imports_does_not_run(tmp_path: Path) -> None:
    (path := tmp_path / "a.py").write_text(
        "from typing import TYPE_CHECKING\n"
        "from k4opt.errors import E\n"
        "if TYPE_CHECKING:\n    from k4opt.study import S\n"
        "else:\n    from k4opt.plan import P\n"
        "def __getattr__(name):\n    import k4opt.strategy\n"
        "def f():\n    import k4opt.hub\n"
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(globals(), "PACKAGE", tmp_path)
        run = ["k4opt.errors", "k4opt.errors.E", "k4opt.plan", "k4opt.plan.P", "k4opt.hub"]
        assert imports(path, when_run=True) == run
        assert "k4opt.study" in imports(path) and "k4opt.strategy" in imports(path)


def test_the_names_loaded_when_first_asked_for_are_listed() -> None:
    import k4opt.execution

    for package in (k4opt, k4opt.execution):
        assert set(package.__all__) <= set(dir(package)), package.__name__


def test_each_lazy_name_of_k4opt_is_of_its_own_component() -> None:
    assert {name: getattr(k4opt, name).__module__.split(".")[1] for name in LAZY} == LAZY
    assert LAZY["Strategy"] == "strategy" and LAZY["Measurement"] == "measurement"


def test_a_change_of_what_no_stage_runs_keeps_the_stage_fingerprint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sources = dict(revision._own_sources())
    before = revision.stage_fingerprint()
    for name in ("study/schema.py", "strategy/__init__.py", "hub/cli.py", "measurement/base.py"):
        assert name in sources
        monkeypatch.setattr(revision, "_own_sources", {**sources, name: "changed"}.copy)
        assert revision.stage_fingerprint() == before
    monkeypatch.setattr(revision, "_own_sources", {**sources, "ddsim/run.py": "changed"}.copy)
    assert revision.stage_fingerprint() != before


def test_a_relative_import_is_seen_too(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(globals(), "PACKAGE", tmp_path)
    (tmp_path / "execution").mkdir()
    for name in ("a.py", "__init__.py"):
        (path := tmp_path / "execution" / name).write_text(
            "from ..run import x\nfrom . import b\nfrom .c import d\nfrom .. import e\n"
        )
        found = ["k4opt.run", "k4opt.execution", "k4opt.execution.c", "k4opt"]
        assert [each for each in imports(path) if each in found] == found
