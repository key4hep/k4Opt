"""ddsim component: run Key4hep's ``ddsim`` on a prepared geometry.

The primaries come from a particle gun or from an input event file.

Translates the generation settings of a problem into ``ddsim`` options (units included, the
direction distribution checked against what ``ddsim`` offers) and the ddsim options a problem
sets (``physics.list: FTFP_BERT``) into arguments, the way ddsim's command line reads each kind
of option. Says which options a parameter of a problem can set, and how its value is written
(:class:`Settable`). Protects the options that k4opt manages, runs the executable of the active
Key4hep environment and keeps command, exit code and logs. It does not read the output; that is
up to the caller. See https://key4hep.github.io/k4Opt/reference/executors/.

Typical use::

    from pathlib import Path
    from k4opt.ddsim import simulate

    run = simulate(
        compact=Path("geometry/CLD_o2_v09.xml"),
        workdir=Path("run/simulation"),  # must not exist yet
        events=100,
        seed=42,
        particle_gun={...},  # the generation stage of a problem file
        # or input_file=Path("events.hepmc") instead
        options={"physics.list": "FTFP_BERT"},
    )
    print(run.error or run.output)
"""

from k4opt.ddsim.command import (
    DIRECTION_DISTRIBUTIONS,
    FILE_OPTIONS,
    check_arguments,
    check_gun_is_not_boosted,
    check_options,
    check_partial_gun,
    check_particle_gun,
    output_collections,
    settable_gun,
    settable_option,
    threads,
)
from k4opt.ddsim.errors import DdsimError
from k4opt.ddsim.run import LOG_FILES, SimulationRun, simulate

__all__ = [
    "DIRECTION_DISTRIBUTIONS",
    "FILE_OPTIONS",
    "LOG_FILES",
    "DdsimError",
    "SimulationRun",
    "check_arguments",
    "check_gun_is_not_boosted",
    "check_options",
    "check_partial_gun",
    "check_particle_gun",
    "output_collections",
    "settable_gun",
    "settable_option",
    "simulate",
    "threads",
]
