"""Internal: start a program that dies with the thread that started this launcher (Linux).

Run by its file path, ``python -I _launch.py PARENT REPORT PROGRAM ARGS...``, from the thread of
the process PARENT that starts the program (:func:`k4opt.program.execute`). It has the kernel send
it SIGKILL once that thread ends (``PR_SET_PDEATHSIG``), checks that PARENT is still its parent
and becomes PROGRAM: ``exec`` keeps the process, its group and that signal. So no code runs
between fork and exec in PARENT, whose libraries (ROOT) may have started threads of their own.
It needs nothing but the standard library: ``-I`` keeps the environment's packages out.

REPORT is the descriptor of a pipe to PARENT, on which the launcher says how far it got, since its
own exit status could not: a program that exits with 1 and a launcher that could not become it
would end alike. It writes :data:`READY` once nothing is left but to become the program, and then,
only if it could not, why. The descriptor closes as it becomes the program, which ends the report:
:data:`READY` alone says the program started, nothing at all that the launcher never got there,
and anything else is why the program never ran.
"""

from __future__ import annotations

import ctypes
import os
import signal
import sys
from collections.abc import Sequence

PR_SET_PDEATHSIG = 1  # prctl(2): the signal a process gets when its parent thread ends

READY = b"+"
"""What the launcher reports before it becomes the program: all it reports, if it does."""


def main(argv: Sequence[str]) -> str:
    """Become the program ``argv[2:]``, to be killed once the parent ``argv[0]`` ends; why it
    cannot, if it cannot, which it also reports on the descriptor ``argv[1]`` (it does not return
    otherwise)."""
    parent, report, program = int(argv[0]), int(argv[1]), list(argv[2:])
    try:
        os.set_inheritable(report, False)  # closed as this becomes the program: the report's end
        if ctypes.CDLL(None, use_errno=True).prctl(PR_SET_PDEATHSIG, signal.SIGKILL) != 0:
            error = os.strerror(ctypes.get_errno())
            raise OSError(f"it cannot be made to end with its worker process (prctl: {error})")
        if os.getppid() != parent:
            raise OSError("the worker process that starts it ended before it started")
        os.write(report, READY)
        os.execv(program[0], program)
    except Exception as exc:
        why = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        os.write(report, f"{program[0]}: {why}".encode(errors="replace"))
        return f"k4opt: {program[0]} was not started: {why}"
    raise AssertionError("exec returned")  # pragma: no cover - it returns only by raising


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
