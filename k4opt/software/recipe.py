"""How the software a session runs on is made again where a job runs: a *recipe*.

A batch job runs where the coordinator does not: another machine, with the environment its batch
system gives it, which says nothing of the session's software. Nothing of the coordinator's
environment is sent there (its values may be anyone's, and some are credentials). The job's
environment is made instead, the same way the session's was, from a :class:`Recipe`: the shell
lines a person sources to set up the software (the Key4hep stack, the local builds, a virtual
environment, the variables a study sets), run in an environment emptied first. What the recipe
made is then checked against the session's software as every worker checks it
(:class:`~k4opt.software.Software`): a recipe that does not make it, there, refuses the job.

:func:`launcher` is the command that does it, a small program run by the system's own Python
(``/usr/bin/python3 -I -S``), kept in a file beside the recipe's (a batch system's job arguments
hold no program of several lines), so that nothing of the inherited environment runs before it
is emptied:

0. given a log, it sends its output and errors there first, and everything it runs after it: a
   job's log lies in its attempt's directory, written by the job itself, wherever the batch
   system would put a job's output. A log that cannot be opened (the filesystem of the run
   directory is not there) ends the job with :data:`LOG_UNWRITABLE`, said on the output it was
   started with;

1. the new environment holds what a job needs of the machine and nothing else: the credentials
   it was given (:func:`~k4opt.software.identity.is_credential`: a Kerberos cache, a token),
   ``HOME``, ``USER``, ``LOGNAME`` and ``TMPDIR`` (:data:`PASSED`), and ``PATH`` set to
   :data:`BASE_PATH`; a batch system's own variables (``_CONDOR_*``, ``SLURM_*``,
   ``OMP_NUM_THREADS`` it sets for a slot), a shell's start-up files (``BASH_ENV``, ``ENV``) and
   exported functions are gone;
2. ``bash --noprofile --norc`` then sources the recipe's file, each line of which must succeed,
   or the job ends with :data:`RECIPE_FAILED` before anything runs;
3. it goes back to the working directory it was given, whatever the recipe ``cd``'d to (or
   ends so), and runs the command.

Each line runs as it would in the shell of the person who wrote it: at the top level, never as
part of a ``||`` or an ``if``, where bash ignores ``set -e``. A script a line sources that sets
``-e`` therefore ends the shell at its first failing command, as it does when sourced by hand,
instead of going on half set up; whatever ends the shell before the recipe's last line (that, an
``exit`` in a sourced script, a ``return`` at the top of a line) ends the job with
:data:`RECIPE_FAILED`, through a trap on the shell's exit that the recipe's last line removes.
The recipe and what it sources see no positional parameters (``"$@"`` is empty, as in a new
login shell): a setup script that parses its own options (the Key4hep one does) never takes the
launcher's arguments for them.

The recipe is the person's: it is kept in a private file, never in the command line, a log or
anything a batch system shows, and records name it by its SHA-256 alone. A recipe that holds what
looks like a secret is refused (:func:`~k4opt.credentials.secrets_in`), but that check cannot see
every secret: a credential belongs in the machine's environment, which the job is given, never in
a recipe.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from k4opt.credentials import CREDENTIAL_NAME, secrets_in
from k4opt.jsonio import publish
from k4opt.software.errors import SoftwareError
from k4opt.software.identity import CREDENTIALS

RECIPE_FAILED = 98
"""The exit status of a job whose recipe failed (a line of it, or entering its working directory,
before the recipe or after it): nothing of the job ran."""

LOG_UNWRITABLE = 97
"""The exit status of a job whose log could not be opened where it runs: nothing of the job ran,
and the filesystem of its run directory, not its software, is why."""

PASSED = ("HOME", "USER", "LOGNAME", "TMPDIR")
"""What a job's environment takes of the machine's, besides its credentials: who and where it
runs. ``HOME`` is compared as any variable is (a ``~/.rootrc`` changes what ROOT does): a recipe
sets it where a machine's differs."""

BASE_PATH = "/usr/bin:/bin"
"""The ``PATH`` a recipe starts from."""

PYTHON = "/usr/bin/python3"
"""The system's Python, which empties the environment before anything else runs."""

_LINE = "k4opt_recipe_line"  # the shell variable that holds the line of the recipe that runs
_DONE = "done"  # what it holds once every line succeeded

# what the shell runs: the working directory, then the recipe, sourced there at the top level
# (so that a ``set -e`` of a script it sources is obeyed), under a trap that turns whatever ends
# the shell before the recipe's last line into RECIPE_FAILED, naming the line; then the working
# directory again (a recipe may leave it: ``cd ~/k4geo && k4_local_repo``), and the command. A
# recipe so reads its relative paths (``source ./setup.sh``) from the session's working directory
# wherever the job starts, as the probe of the coordinator's does
_SCRIPT = (
    # the launcher's own arguments, kept apart: a script the recipe sources sees no "$@" (one
    # that parses its options, as the Key4hep setup does, would take them for its own)
    'k4opt_recipe_file=$1 k4opt_recipe_cwd=$2; shift 2; k4opt_recipe_argv=("$@"); set --; '
    'cd -- "$k4opt_recipe_cwd" || { echo "k4opt: cannot enter $k4opt_recipe_cwd" >&2; '
    f"exit {RECIPE_FAILED}; }}; "
    f"{_LINE}=0; "
    f"trap 'echo \"k4opt: line ${_LINE} of the recipe failed\" >&2; exit {RECIPE_FAILED}' EXIT; "
    'source "$k4opt_recipe_file"; '
    f'[ "${{{_LINE}-}}" = {_DONE} ] || exit {RECIPE_FAILED}; '
    "trap - EXIT; "
    f'cd -- "$k4opt_recipe_cwd" || exit {RECIPE_FAILED}; exec "${{k4opt_recipe_argv[@]}}"'
)

# the launcher, run by the system's Python (3.6 or later), with nothing of k4opt; static: only
# the names it keeps and the pattern of credential names are filled in. Its arguments: the
# recipe's file, the working directory, the log ("" for none), "--", the command
_LAUNCHER = f"""\
import os, re, sys
names = set({json.dumps(sorted({*PASSED, *CREDENTIALS}))})
credential = re.compile({json.dumps(CREDENTIAL_NAME)}, re.IGNORECASE)
recipe, cwd, log, argv = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[5:]
if log:
    try:
        out = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    except OSError as exc:
        if sys.stderr is not None:  # none, started with its errors closed
            sys.stderr.write("k4opt: cannot open the job's log %s: %s\\n" % (log, exc))
        sys.exit({LOG_UNWRITABLE})
    for stream in (sys.stdout, sys.stderr):
        if stream is not None:
            stream.flush()
    for descriptor in (1, 2):
        if out != descriptor:
            os.dup2(out, descriptor)
        else:
            os.set_inheritable(out, True)
    if out > 2:
        os.close(out)
env = dict((k, v) for k, v in os.environ.items() if k in names or credential.search(k))
env["PATH"] = {json.dumps(BASE_PATH)}
script = {json.dumps(_SCRIPT)}
shell = ["bash", "--noprofile", "--norc", "-c", script, "k4opt-recipe", recipe, cwd]
os.execve("/bin/bash", shell + argv, env)
"""


@dataclass(frozen=True, slots=True)
class Recipe:
    """The shell lines that set up the session's software, in order, each a command (or a block)
    that must succeed: ``source /cvmfs/.../key4hep/setup.sh``, ``cd ~/k4geo && k4_local_repo``,
    ``source ~/venv/bin/activate``, ``export LANG=C.UTF-8 MY_SCALE=1.2``. Raises
    :class:`~k4opt.software.SoftwareError` for one that holds what looks like a secret."""

    commands: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.commands or not all(isinstance(c, str) and c.strip() for c in self.commands):
            raise SoftwareError("a recipe is a list of shell commands, none of them empty")
        found = secrets_in(self.script.encode())
        if found:
            what = ", ".join(sorted({kind for kind, _, _ in found}))
            raise SoftwareError(
                f"the recipe holds what looks like a secret ({what}); a credential belongs in "
                "the environment of the machine that runs the job, never in a recipe"
            )

    @property
    def script(self) -> str:
        """The file a job sources: each command at the top level, as a person's shell would run
        it, then an end with :data:`RECIPE_FAILED` if it failed. The launcher's trap names the
        line that failed, never its text (:data:`_SCRIPT`), also where the command itself ended
        the shell (a sourced script that sets ``-e``, or exits)."""
        lines = ["# k4opt: the recipe of a session's software"]
        for number, command in enumerate(self.commands, start=1):
            lines += [
                f"{_LINE}={number}",
                f"{{\n{command}\n}}",
                f"[ $? -eq 0 ] || exit {RECIPE_FAILED}",
            ]
        lines.append(f"{_LINE}={_DONE}")
        return "\n".join(lines) + "\n"

    @property
    def sha256(self) -> str:
        """What a record names the recipe by: the SHA-256 of its :attr:`script`."""
        return hashlib.sha256(self.script.encode()).hexdigest()

    def write(self, directory: Path) -> Path:
        """The recipe's file in ``directory``, readable by its owner alone, written once
        (``recipe-<the first 16 digits of its sha256>.sh``): one already there with that name is
        that recipe."""
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        path = directory / f"recipe-{self.sha256[:16]}.sh"
        try:
            publish(path, self.script, private=True)
        except FileExistsError:
            if path.read_text(encoding="utf-8") != self.script:
                raise SoftwareError(f"{path} is not the recipe it is named after") from None
        return path


def launcher(recipe: Path, cwd: Path, argv: Sequence[str], log: Path | None = None) -> list[str]:
    """The command that runs ``argv`` in the working directory ``cwd`` in an environment made by
    the recipe in the file ``recipe`` (:meth:`Recipe.write`), from nothing but the machine's
    credentials and :data:`PASSED`, its output and errors in ``log`` if given (otherwise where
    whoever starts it sends them). It names files and the command alone: no value of any
    variable, and no argument of more than one line. The launcher's program is written beside
    the recipe, once (``launcher-<the first 16 digits of its sha256>.py``)."""
    # absolute: what runs it starts wherever its batch system starts it
    recipe_, cwd_ = os.path.abspath(recipe), os.path.abspath(cwd)
    program = _program(Path(recipe_).parent)
    log_ = os.path.abspath(log) if log is not None else ""
    return [PYTHON, "-I", "-S", str(program), recipe_, cwd_, log_, "--", *argv]


_PROGRAMS: set[Path] = set()
"""The launcher files this process wrote, or found to be the launcher: looked at once each."""


def _program(directory: Path) -> Path:
    """The launcher's program in a file of ``directory``, readable by its owner alone, written
    once: one already there with that name is that program. This process reads it once: a
    command for a later job only looks whether it is still there (a directory removed and made
    again has it written again), and writes nothing."""
    sha256 = hashlib.sha256(_LAUNCHER.encode()).hexdigest()
    path = directory / f"launcher-{sha256[:16]}.py"
    if path in _PROGRAMS and os.path.exists(path):  # one look; written again if it went
        return path
    try:
        publish(path, _LAUNCHER, private=True)
    except FileExistsError:
        if path.read_text(encoding="utf-8") != _LAUNCHER:
            raise SoftwareError(f"{path} is not the launcher it is named after") from None
    _PROGRAMS.add(path)
    return path
