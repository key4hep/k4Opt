"""Strategies: they say which candidate a search measures next.

A strategy sees what may vary and all trials so far, and proposes one candidate at a time. It keeps
nothing: the same trials and the same random numbers give the same proposal, so a search that was
stopped goes on as if it had not been.
"""

from k4opt.strategy.base import Choice, Number, Range, State, Stop, Strategy, Trial
from k4opt.strategy.grid import Grid

__all__ = ["Choice", "Grid", "Number", "Range", "State", "Stop", "Strategy", "Trial"]
