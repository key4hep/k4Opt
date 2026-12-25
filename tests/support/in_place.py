"""The ``k4opt`` command in a process of its own that runs a study there, as a program that calls
k4opt does, not from copies of its code (tests/unit/optimization/test_frozen_studies.py tests
those): for tests that look at the process, its workers and what a fake stack was told."""

from __future__ import annotations

import sys

IN_PLACE = (
    "from k4opt.execution import cli; cli._started_here = lambda args, workers, *rest: workers; "
)
"""What a ``python -c`` program that runs k4opt's command in place does first."""

K4OPT = (
    sys.executable,
    "-c",
    f"import sys; {IN_PLACE}from k4opt.cli import main; sys.exit(main())",
)
"""The command, to be followed by its arguments."""
