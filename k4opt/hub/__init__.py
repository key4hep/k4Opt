"""Hub component: k4OptHub's studies, problems, samples and evaluators as one file, which k4opt
Studio and the documentation show (``k4opt hub export``).

It reads a checkout of k4OptHub as a study would, with the k4opt k4OptHub pins: evaluators are
loaded, which runs their files, and problems and studies are read, but nothing is simulated.
"""

from k4opt.hub.catalog import inventory
from k4opt.hub.checkout import FORMAT, Hub, HubError, open_hub

__all__ = ["FORMAT", "Hub", "HubError", "inventory", "open_hub"]
