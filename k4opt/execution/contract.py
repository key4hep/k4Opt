"""What a problem asks of the implementations that measure it.

A session checks each binding of the problem against the
:class:`~k4opt.execution.results.Declaration` of the implementation it is given, once
(:func:`check_entries`, :func:`check_bindings`), and each result of a measurement as it comes
(:func:`check_result`). Each caller passes its own error.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

from k4opt.errors import K4OptError
from k4opt.execution.results import Declaration, Status
from k4opt.execution.spec import ProblemSpec
from k4opt.execution.tasks import TaskId


def check_entries(
    spec: ProblemSpec, declarations: Mapping[str, Declaration], error: type[K4OptError]
) -> None:
    """Each binding of the problem (``declarations``: what its class declares, by binding) is given
    roles exactly if its class declares inputs. Raises ``error``."""
    for entry in spec.measurements:
        declaration, name = declarations[entry.binding], entry.binding
        if entry.roles and not declaration.roles:
            raise error(
                f"measurement {name!r} has no inputs the problem names; "
                "remove inputs: from its entry"
            )
        if declaration.roles and not entry.roles:
            raise error(
                f"measurement {name!r} has the inputs {', '.join(declaration.roles)}; "
                "say what each reads under inputs: in its entry"
            )


def check_bindings(
    spec: ProblemSpec, declarations: Mapping[str, Declaration], error: type[K4OptError]
) -> None:
    """Each measurement gets for its roles what its implementation declares: every role and no
    other, one item unless the role reads ``many``, measurements where the role reads them (of
    measurements that declare the artifacts it reads) and the files of its stage otherwise. Raises
    ``error``."""
    for entry in spec.measurements:
        declared = declarations[entry.binding].roles
        if not entry.roles or declared is None:
            continue  # check_entries: roles exactly for a measurement that declares them
        where = f"measurement {entry.binding!r}"
        unknown = [role for role in entry.roles if role not in declared]
        missing = [role for role in declared if role not in entry.roles]
        if unknown or missing:
            raise error(
                f"{where}: its inputs are {', '.join(declared)}"
                + (f"; unknown {', '.join(unknown)}" if unknown else "")
                + (f"; missing {', '.join(missing)}" if missing else "")
            )
        for name, role in declared.items():
            items, at = entry.roles[name], f"{where}: input {name!r}"
            if not role.many and len(items) > 1:
                raise error(
                    f"{at} reads one item, but the problem gives {len(items)}: "
                    f"{', '.join(item.label for item in items)}"
                )
            for item in items:
                if role.stage is not None:
                    if item.stage != role.stage:
                        raise error(
                            f"{at} reads the {role.stage} file of a sample, as "
                            f"{{sample: ..., stage: {role.stage}}}; got {item.label}"
                        )
                    continue
                if item.measurement is None:
                    raise error(
                        f"{at} reads measurements, as {{measurement: ...}}; "
                        f"got the stage {item.label}"
                    )
                upstream = declarations[item.measurement]
                absent = [name for name in role.artifacts if name not in (upstream.artifacts or ())]
                if absent:
                    raise error(
                        f"{at} reads the artifact(s) {', '.join(absent)} of {item.label}, but "
                        f"{item.measurement} does not declare "
                        f"{'it' if len(absent) == 1 else 'them'}"
                    )


def check_result(
    task: TaskId,
    declaration: Declaration,
    status: Status,
    artifacts: Collection[str],
    error: type[K4OptError],
) -> None:
    """The artifacts the measurement ``task`` returned with ``status``, by name: none that
    ``declaration`` does not declare, and for a ``valid`` one every one it declares. Raises
    ``error``."""
    names = declaration.artifacts
    if names is not None:
        where = f"measurement {task.label!r}"
        unknown = [name for name in artifacts if name not in names]
        if unknown:
            raise error(
                f"{where} returned the artifact(s) {', '.join(unknown)}, which it does not "
                f"declare; it declares {', '.join(names) or 'none'}"
            )
        lacking = [name for name in names if name not in artifacts]
        if lacking and status is Status.VALID:
            raise error(
                f"{where} returned a valid result without its declared artifact(s) "
                f"{', '.join(lacking)}"
            )
