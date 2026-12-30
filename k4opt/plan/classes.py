"""The class that a measurement or a strategy names: loaded, and checked to be one."""

from __future__ import annotations

from pathlib import Path

from k4opt.errors import CodeLoadError, ConfigError
from k4opt.measurement import Measurement
from k4opt.strategy import Strategy
from k4opt.study.errors import Place, StudyError
from k4opt.usercode import load_class
from k4opt.workspace import check_belongs, check_reference


def measurement_class(reference: str, root: Path, place: Place) -> type[Measurement] | str:
    """The class ``reference``, written at ``place`` in a study of the workspace ``root``. A text
    says which module it needs that is not installed here: the rest of the study can still be
    explained."""
    return _class_of(reference, root, place, Measurement, "measure")


def strategy_class(reference: str, root: Path, place: Place) -> type[Strategy]:
    """The same for a strategy, without which nothing can be said of the search."""
    cls = _class_of(reference, root, place, Strategy, "propose")
    if isinstance(cls, str):
        raise StudyError("class-invalid", cls, place)
    return cls


def _class_of[T](
    reference: str, root: Path, place: Place, kind: type[T], method: str
) -> type[T] | str:
    where, _, _ = reference.rpartition(":")
    if where.endswith(".py") or "/" in where:
        if problem := check_reference(where, external=False):
            raise StudyError("class-invalid", f"{where} {problem}", place)
        if not (root / where).is_file():
            hint = f"paths start at the workspace, {root}"
            raise StudyError("class-invalid", f"{where} does not exist", place, hint)
        try:
            check_belongs(root, root / where, where)
        except ConfigError as exc:
            raise StudyError("class-invalid", str(exc), place) from None
        reference = str(root / reference)
    try:
        cls = load_class(reference, kind.__name__.lower())
    except SystemExit:
        raise StudyError("class-invalid", f"{where} ends Python when it is loaded", place) from None
    except CodeLoadError as exc:
        if isinstance(exc.__cause__, ModuleNotFoundError) and exc.__cause__.name:
            missing = str(exc.__cause__.name)
            if there := _in_workspace(missing, root, where):
                message = f"{where} needs {missing}, which is no installed module"
                raise StudyError("class-invalid", message, place, there) from None
            file = f"{missing.replace('.', '/')}.py"
            beside = Path(where).parent / file if where.endswith(".py") else Path(file)
            return f"{where} needs {missing}: it is not installed here, and there is no {beside}"
        raise StudyError("class-invalid", str(exc), place) from exc
    if not issubclass(cls, kind) or cls is kind:
        message = f"{cls.__name__} is no {kind.__name__.lower()}"
        hint = f"class {cls.__name__}({kind.__name__}), from k4opt import {kind.__name__}"
        raise StudyError("class-invalid", message, place, hint)
    if getattr(cls, method) is getattr(kind, method):
        raise StudyError("class-invalid", f"{cls.__name__} has no {method}()", place)
    return cls


def _in_workspace(module: str, root: Path, where: str) -> str | None:
    """How ``where``, a file or a module, can reach ``module`` if that is a file of the workspace,
    which Python does not search."""
    path = Path(*module.split("."))
    if where.endswith(".py"):
        if not (root / f"{path}.py").is_file() and not (root / path).is_dir():
            return None
        folder = Path(where).parent / "NAME.py"
        return f"it finds the files beside it, by their names alone: import NAME for {folder}"
    if (root / f"{path}.py").is_file():
        return f"the workspace has {path}.py: a study names a class of it as {path}.py:CLASS"
    if (root / path).is_dir():
        return f"the workspace has {path}/: a study names a class of it as {path}/FILE.py:CLASS"
    return None
