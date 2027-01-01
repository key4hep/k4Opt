"""What a study of version 1 comes down to: which measurements are made, on which events."""

from k4opt.plan.inputs import Output, Run, outputs_of, runs_of
from k4opt.plan.parameters import Domain, Parameter, Parameters, Target, parameters_of

__all__ = [
    "Domain",
    "Output",
    "Parameter",
    "Parameters",
    "Run",
    "Target",
    "outputs_of",
    "parameters_of",
    "runs_of",
]
