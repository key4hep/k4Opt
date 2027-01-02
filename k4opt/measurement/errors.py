"""How a measurement says that it has no result."""

from __future__ import annotations

from k4opt.errors import K4OptError


class InvalidError(K4OptError):
    """The detector is wrong, for example because volumes overlap."""


class InconclusiveError(K4OptError):
    """This measurement cannot tell, for example because too few events are left."""
