"""Internal: the first thing ``k5start`` runs of a study (:mod:`k4opt.execution._kerberos`), which
then becomes the command the person gave.

Run as a file by the system's Python, with nothing of k4opt: ``_start_kept.py TOLD COMMAND...``,
where ``TOLD`` is JSON: ``errors``, the descriptor of the person's own standard error, and
``environment``, the variables ``k5start`` was started without. It gives the command

* that standard error back: the one it has goes to the k4opt that started ``k5start``, which is
  told first, on it, that Kerberos made a ticket (:data:`STARTED`);
* Ctrl-C, which ``k5start`` was started with blocked;
* the variable that says which ticket is kept valid for it.
"""

from __future__ import annotations

import json
import os
import signal
import sys
from typing import Any, NoReturn

STARTED = b"k4opt-started\n"
MANAGED = "K4OPT_KERBEROS"


def main(told: dict[str, Any], command: list[str]) -> NoReturn:
    errors = told["errors"]
    os.write(2, STARTED)
    os.dup2(errors, 2)
    if errors != 2:
        os.close(errors)
    signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGINT, signal.SIGQUIT})
    environment = dict(os.environ, **told["environment"])
    environment[MANAGED] = os.environ["KRB5CCNAME"]
    os.execve(command[0], command, environment)


if __name__ == "__main__":
    main(json.loads(sys.argv[1]), sys.argv[2:])
