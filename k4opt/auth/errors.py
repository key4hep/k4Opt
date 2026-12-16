"""Exceptions raised by the auth component."""

from __future__ import annotations

from k4opt.errors import K4OptError


class AuthError(K4OptError):
    """The key that keeps Kerberos tickets valid cannot be made, or makes no ticket.

    The message says why, and what to do.
    """
