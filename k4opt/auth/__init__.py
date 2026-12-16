"""Auth component: Kerberos tickets that stay valid for as long as a study runs.

A Kerberos ticket lasts about a day, and Kerberos renews it for a few days at most. A longer study
needs new ones, which take a password, or a key made from it (a *keytab*). ``k4opt auth setup``
keeps such a key, readable by the user alone; every study then runs under ``k5start``, which makes
its tickets from the key (:mod:`k4opt.execution`).

k4opt handles no password and makes no ticket itself. The site's own program asks for the password
and makes the key (at CERN, ``cern-get-keytab``), and ``k5start`` does the rest.

Typical use::

    from k4opt.auth import saved

    key = saved()  # None: nothing was set up
    if key is not None:
        print(key.principal, key.refused())  # why Kerberos makes no ticket from it, if it does not
"""

from __future__ import annotations

from k4opt.auth.errors import AuthError
from k4opt.auth.key import Key, saved, system_environment

__all__ = ["AuthError", "Key", "saved", "system_environment"]
