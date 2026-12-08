"""Internal: the helper process through which k4opt talks to an HTCondor schedd.

It runs apart from k4opt, under the Python that has HTCondor's own bindings (``htcondor2``,
``classad2``: on CERN's machines the system's, ``/usr/bin/python3``), and imports nothing of k4opt:
this file is run as a script (``python -I _htcondor_client.py ARGS``) and must work with Python
3.9. Its caller (:mod:`k4opt.execution.batch.htcondor`) bounds every call it makes: a native call
that does not return in time is ended by killing this process, never waited for.

It reads one JSON request per line on its standard input and writes one JSON answer per line on its
standard output: ``{"ok": ...}`` or ``{"error": "..."}``. The first line it writes says which
schedd it reached (``{"ok": {"schedd": NAME}}``), or why it reached none. It ends at ``quit``, at
the end of its input, or with the process that started it (``PR_SET_PDEATHSIG``), whatever it is
doing then.

Requests (``op``):

* ``submit`` a ``description`` (submit commands, already escaped by the caller), one job:
  ``{"cluster": N}``;
* ``query`` the queue: ``constraint``, ``projection`` → the ads, each attribute evaluated;
* ``history``: ``constraint``, ``projection``, ``match``, ``since`` (a ClassAd expression at which
  the scan of the history, newest first, stops) → the ads;
* ``remove`` ``ids`` (``"cluster.proc"``) with a ``reason`` → what the schedd says it did;
* ``credential``: give the schedd's credential service the user's Kerberos credential, as
  ``condor_submit`` does, so that jobs that ask for it (``SendCredential``) get it;
* ``quit``.
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import signal
import sys
from typing import IO, Any

PR_SET_PDEATHSIG = 1

DEFAULT_CREDD = "default"
"""The credential service the bindings find for this machine."""


def _die_with_parent(parent: int) -> None:
    """End with the process that started this one, even within a native call."""
    with contextlib.suppress(OSError, AttributeError):
        ctypes.CDLL(None, use_errno=True).prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
    if os.getppid() != parent:  # it ended before the request took effect
        os._exit(1)


def _value(value: Any, classad2: Any) -> Any:
    """A ClassAd value as JSON: a string, a number, a boolean, a list, or ``None`` for
    ``undefined`` and ``error`` (which the bindings give as members of an integer enumeration:
    never to be taken for numbers)."""
    if isinstance(value, classad2.Value):
        return None
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_value(each, classad2) for each in value]
    if isinstance(value, classad2.ClassAd):
        return None  # no attribute k4opt asks for is an ad
    return None  # Undefined, Error, an expression that does not evaluate


def _ad(ad: Any, projection: list[str], classad2: Any) -> dict[str, Any]:
    """The attributes ``projection`` names of ``ad``, each evaluated."""
    found: dict[str, Any] = {}
    for name in projection:
        if name not in ad:
            continue
        try:
            found[name] = _value(ad.eval(name), classad2)
        except Exception:  # an expression that cannot be evaluated: not known
            found[name] = None
    return found


def serve(
    bindings: tuple[Any, Any],
    schedd: Any,
    stdin: IO[str],
    stdout: IO[str],
    credd: Any = DEFAULT_CREDD,
) -> None:
    """Answer the requests read from ``stdin`` on ``stdout`` with the schedd ``schedd`` of the
    ``bindings`` (a pair of the ``htcondor2`` and ``classad2`` modules), until ``quit`` or the
    end of ``stdin``. ``credd`` is where the schedd's credential service is, or what finds it
    when it is called (each time a credential is given: a service that was not found, or could
    not be asked for, is looked for again): :data:`DEFAULT_CREDD` for the one the bindings find
    for this machine, ``None`` if there is none, which the ``credential`` request says."""
    htcondor2, classad2 = bindings
    for line in stdin:
        answer: Any
        said: dict[str, Any]
        try:
            request = json.loads(line)
            op = request["op"]
            if op == "quit":
                return
            if op == "submit":
                result = schedd.submit(htcondor2.Submit(request["description"]), count=1)
                answer = {"cluster": int(result.cluster())}
            elif op == "query":
                projection = request["projection"]
                ads = schedd.query(constraint=request["constraint"], projection=projection)
                answer = [_ad(ad, projection, classad2) for ad in ads]
            elif op == "history":
                projection = request["projection"]
                ads = schedd.history(
                    constraint=request["constraint"],
                    projection=projection,
                    match=request["match"],
                    # as an expression: bindings before 25.0.8 take a string for a job id
                    since=classad2.ExprTree(request["since"]),
                )
                answer = [_ad(ad, projection, classad2) for ad in ads]
            elif op == "remove":
                # a reason is given as a pair with its code: the bindings drop a plain string
                result = schedd.act(
                    htcondor2.JobAction.Remove, list(request["ids"]), (request["reason"], None)
                )
                answer = {key: _value(result.eval(key), classad2) for key in result}
            elif op == "credential":
                where = credd() if callable(credd) else credd
                if where is None:
                    raise LookupError("the credential service of the schedd was not found")
                service = htcondor2.Credd() if where is DEFAULT_CREDD else htcondor2.Credd(where)
                service.add_user_cred(htcondor2.CredType.Kerberos, None)
                answer = True
            else:
                raise ValueError("unknown request %r" % op)
            said = {"ok": answer}
        except Exception as exc:
            said = {"error": "%s: %s" % (type(exc).__name__, exc)}
        stdout.write(json.dumps(said) + "\n")
        stdout.flush()


def main(argv: list[str]) -> int:
    """``_htcondor_client.py PARENT SETTINGS``: ``SETTINGS`` is JSON with the ``schedd`` (a name, or
    ``null`` for the pool's default) and ``pool`` (a collector, or ``null``) to reach, and ``own``:
    whether the schedd is this machine's own, whatever name a first helper found for it."""
    _die_with_parent(int(argv[0]))
    settings = json.loads(argv[1])
    stdout = sys.stdout
    try:
        import classad2
        import htcondor2
    except ImportError as exc:
        stdout.write(json.dumps({"error": "no HTCondor bindings here: %s" % exc}) + "\n")
        stdout.flush()
        return 2
    try:
        wanted, pool = settings.get("schedd"), settings.get("pool")
        # by its name, or the one of the pool asked for, or this machine's: found through the
        # collector, which gives the name it is known by (a later helper asks for that name) and
        # never another schedd in its place
        collector = htcondor2.Collector(pool)
        if wanted:
            located = collector.locate(htcondor2.DaemonType.Schedd, wanted)
        else:
            located = collector.locate(htcondor2.DaemonType.Schedd)
        if located is None:  # the bindings' answer for a name the collector does not know
            raise LookupError("the collector knows no schedd %r" % (wanted or "of its own"))
        schedd = htcondor2.Schedd(located)
        name = located.get("Name") or wanted
        if not name:
            raise LookupError("the schedd reached has no name to find it by again")
    except Exception as exc:
        stdout.write(
            json.dumps({"error": "no schedd reached: %s: %s" % (type(exc).__name__, exc)}) + "\n"
        )
        stdout.flush()
        return 3
    stdout.write(json.dumps({"ok": {"schedd": name}}) + "\n")
    stdout.flush()

    def credd() -> Any:
        """The credential service of the schedd reached, not this machine's default one,
        unless the schedd is this machine's own (none asked for by name or pool) and has none
        of its name."""
        found = collector.locate(htcondor2.DaemonType.Credd, name)
        if found is None and settings.get("own"):
            return DEFAULT_CREDD
        return found

    serve((htcondor2, classad2), schedd, sys.stdin, stdout, credd)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
