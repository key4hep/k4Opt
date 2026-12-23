"""Classes of the user's own code, whatever their kind: one file that defines an evaluator and a
strategy is one module, imported and identified once; a class is checked for the methods its kind
needs. Loading in all its detail is tested through ``load_evaluator``
(``tests/unit/evaluation/test_loader.py``)."""

from __future__ import annotations

import hashlib
import importlib
import sys
import textwrap
import time
from pathlib import Path

import pytest

from k4opt.errors import CodeLoadError
from k4opt.evaluation import load_evaluator
from k4opt.usercode import load_class, raised, read_at_import, source_of

BOTH = """
    from k4opt.evaluation import Evaluator

    class Measure(Evaluator):
        name, version = "demo.measure", "1"

        def evaluate(self, request):
            return {("analysis", "x"): 1.0}

    class Search:
        def propose(self, trial): ...

        def proposed(self, trial, proposal): ...

        def tell(self, trial, feedback): ...
"""


@pytest.fixture
def both(tmp_path: Path) -> Path:
    path = tmp_path / "study_code.py"
    path.write_text(textwrap.dedent(BOTH), encoding="utf-8")
    return path


def test_a_file_of_an_evaluator_and_a_strategy_is_one_module_identified_once(both: Path) -> None:
    evaluator = load_evaluator(f"{both}:Measure")
    strategy = load_class(f"{both}:Search", "strategy", ("propose", "proposed", "tell"))
    assert evaluator.__module__ == strategy.__module__
    digest = hashlib.sha256(both.read_bytes()).hexdigest()
    assert source_of(evaluator)["sha256"] == source_of(strategy)["sha256"] == digest
    assert source_of(strategy)["reference"] == f"{both}:Search"
    assert source_of(strategy)["executed"] is True


def test_a_class_without_the_methods_of_its_kind_is_refused_naming_them(both: Path) -> None:
    with pytest.raises(CodeLoadError, match=r"Measure is not a strategy: it has no propose\(\)"):
        load_class(f"{both}:Measure", "strategy", ("propose", "proposed", "tell"))
    with pytest.raises(CodeLoadError, match=r"strategy 'Search': expected FILE\.py:Class"):
        load_class("Search", "strategy")
    with pytest.raises(CodeLoadError, match=r"evaluator .*missing\.py does not exist"):
        load_class(f"{both.parent / 'missing.py'}:Search", "evaluator")


@pytest.mark.parametrize("first", ["evaluator", "strategy"])
def test_the_classes_of_one_module_are_identified_alike_whichever_is_loaded_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str
) -> None:
    package = f"campaign_{first}_first"
    (tmp_path / package).mkdir()
    (tmp_path / package / "__init__.py").write_text("")
    (tmp_path / package / "algorithms.py").write_text(textwrap.dedent(BOTH), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    where = f"{package}.algorithms"
    load = {
        "evaluator": lambda: load_evaluator(f"{where}:Measure"),
        "strategy": lambda: load_class(f"{where}:Search", "strategy", ("propose", "tell")),
    }
    try:
        # the second finds the module imported, by k4opt itself for the first: identified alike
        sources = [source_of(load[kind]()) for kind in (first, *(set(load) - {first}))]
        digest = hashlib.sha256((tmp_path / package / "algorithms.py").read_bytes()).hexdigest()
        assert [s["sha256"] for s in sources] == [digest, digest]
        assert [s["executed"] for s in sources] == [True, True]
        assert sources[0]["helpers"] == sources[1]["helpers"]
    finally:
        for name in [n for n in sys.modules if n.partition(".")[0] == package]:
            del sys.modules[name]


def test_a_class_of_a_module_imported_before_k4opt_examined_it_is_not_identified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package = "campaign_imported_before"
    (tmp_path / package).mkdir()
    (tmp_path / package / "__init__.py").write_text("")
    (tmp_path / package / "algorithms.py").write_text(textwrap.dedent(BOTH), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        importlib.import_module(f"{package}.algorithms")  # which of its code runs is not known
        source = source_of(load_class(f"{package}.algorithms:Search", "strategy"))
        assert source.get("sha256") is None and source["reference"]
    finally:
        for name in [n for n in sys.modules if n.partition(".")[0] == package]:
            del sys.modules[name]


def test_an_error_is_said_with_the_last_line_of_the_users_code(tmp_path: Path) -> None:
    (tmp_path / "helper_of_mine.py").write_text("def scale(x):\n    return 1 / x\n")
    path = tmp_path / "mine.py"
    path.write_text(
        "import json\n"
        "from helper_of_mine import scale\n\n\n"
        "class Mine:\n"
        "    def in_helper(self):\n"
        "        return scale(0)\n\n"
        "    def in_library(self):\n"
        "        return json.loads('')\n"
    )
    mine = load_class(f"{path}:Mine", "strategy")
    with pytest.raises(ZeroDivisionError) as info:
        mine().in_helper()
    where = f"{tmp_path / 'helper_of_mine.py'}:2"
    assert raised(info.value, mine) == f"ZeroDivisionError: division by zero ({where})"
    with pytest.raises(ValueError, match="Expecting value") as inside:  # below it, a library's
        mine().in_library()
    assert raised(inside.value, mine).endswith(f" ({path}:10)")
    # raised nowhere in it: no line; k4opt's own errors say what is wrong without their type
    assert raised(KeyError(), mine) == "KeyError"
    assert raised(CodeLoadError("no such file"), mine) == "no such file"


@pytest.mark.parametrize("form", ["module", "file"])
def test_what_a_module_read_is_kept_for_every_class_of_it_and_of_what_imports_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    """The second class was loaded from the module as imported before, which reads nothing again:
    what it had read was forgotten for both."""
    monkeypatch.syspath_prepend(str(tmp_path))
    table = tmp_path / "table.txt"
    table.write_text("1")
    name = f"tables_{form}"
    (tmp_path / f"{name}.py").write_text(
        f"from pathlib import Path\nTABLE = Path({str(table)!r}).read_text()\n"
    )
    source = f"from {name} import TABLE\nclass A: pass\nclass B: pass\n"
    for each in ("one", "two"):  # both import it: the first executes it
        (tmp_path / f"{form}_{each}.py").write_text(source)
    time.sleep(0.02)  # a file system's clock may be this coarse

    def loaded(each: str, name: str) -> type:
        where = f"{tmp_path}/{form}_{each}.py" if form == "file" else f"{form}_{each}"
        return load_class(f"{where}:{name}", "evaluator")

    classes = [loaded("one", "A"), loaded("one", "B"), loaded("one", "A"), loaded("two", "A")]
    for cls in classes:
        assert list(read_at_import(cls)) == [str(table)]


@pytest.mark.parametrize("form", ["module", "file"])
def test_a_module_that_read_a_file_that_changed_meanwhile_is_refused_each_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str
) -> None:
    monkeypatch.syspath_prepend(str(tmp_path))
    table, name = tmp_path / "table.txt", f"changing_{form}"
    table.write_text("1")
    (tmp_path / f"{name}_helper.py").write_text(  # the shell writes it as someone else would
        "import subprocess\nfrom pathlib import Path\n"
        f"TABLE = Path({str(table)!r}).read_text()\n"
        f"subprocess.run(['sh', '-c', 'echo 200 > {table}'], check=True)\n"
    )
    (tmp_path / f"{name}.py").write_text(f"from {name}_helper import TABLE\nclass A: pass\n")
    where = f"{tmp_path}/{name}.py" if form == "file" else name
    for _ in range(2):  # Python keeps the module, and with it what it read
        with pytest.raises(CodeLoadError, match=f"{table} changed while .*{name}.* new process"):
            load_class(f"{where}:A", "evaluator")


def test_modules_that_read_two_versions_of_a_file_are_refused_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.syspath_prepend(str(tmp_path))
    table = tmp_path / "table.txt"
    read = f"from pathlib import Path\nTABLE = Path({str(table)!r}).read_text()\n"
    (tmp_path / "version_one.py").write_text(f"{read}class A: pass\n")
    (tmp_path / "version_two.py").write_text(f"import version_one\n{read}class A: pass\n")
    table.write_text("1")
    load_class("version_one:A", "evaluator")
    table.write_text("200")
    with pytest.raises(CodeLoadError, match=f"{table} changed while"):
        load_class("version_two:A", "evaluator")
