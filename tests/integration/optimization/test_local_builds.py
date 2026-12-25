"""What k4opt takes for granted of local builds of Key4hep packages, checked on the newest nightly:
what ``k4_local_repo`` sets, how the libraries lead to one another, where ``k4run`` finds an
algorithm; and a study with the real ddsim and k4run that goes on, and resumes, on what it was
started with (needs the Key4hep nightly, Optuna, the network and a compiler; ten minutes and more).

A failure here can say that Key4hep changed: a study could then run the original of a build it
copied, or not notice that one was changed.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from k4opt.software import overlays
from k4opt.software.recipe import Recipe, launcher
from tests.support import local_repo
from tests.support.geometry import CLD_COMPACT
from tests.support.shell import FREEZE
from tests.support.workspaces import copy_workspace, edit

pytestmark = pytest.mark.integration

EVENTS = 4
LIBRARY = "libk4geo.so"
LOADED = "a k4geo of my own"
# what k4_local_repo sets that names files no program of a study loads by itself
OTHERS = {"PATH", "CMAKE_PREFIX_PATH", "PKG_CONFIG_PATH"}
OF_K4GEO = {"K4GEO", "LCGEO", "k4geo_DIR", "lcgeo_DIR"}


def _nightly() -> None:
    if not os.environ.get("KEY4HEP_STACK") or not Path(local_repo.SETUP).is_file():
        pytest.skip("the Key4hep nightly is required")


@pytest.mark.parametrize("name", ["k4geo", "k4-project-template"])
def test_k4_local_repo_sets_the_variables_k4opt_knows(tmp_path: Path, name: str) -> None:
    _nightly()
    checkout = tmp_path / name
    (checkout / "install" / "lib").mkdir(parents=True)
    changed = local_repo.k4_local_repo(checkout, os.environ)
    own = {each for each in changed if each.lower() == f"{name.replace('-', '')}_dir"}
    known = OTHERS | set(overlays.ROLES) | own | (OF_K4GEO if name == "k4geo" else set())
    assert set(changed) <= known, (
        "k4_local_repo sets variables k4opt does not know. If programs load files through one, "
        "add it to k4opt.software.overlays.ROLES, so that a changed file is noticed"
    )
    first = changed["CMAKE_PREFIX_PATH"].split(":")[0]
    assert first == str(checkout / "install"), "k4opt finds a local build by CMAKE_PREFIX_PATH"
    if name == "k4geo":
        assert changed["K4GEO"] == str(checkout)


def test_an_algorithm_of_ones_own_runs_from_its_copy(tmp_path: Path) -> None:
    """The commands of a physicist, then ``k4run`` in the environment a study would run in, while
    the build is broken and once it is gone."""
    _nightly()
    if not shutil.which("k4run"):
        pytest.skip("k4run is required")
    checkout = local_repo.clone("k4-project-template", tmp_path)
    (source,) = (checkout / "k4ProjectTemplate").rglob("HelloWorldAlg.cpp")
    local_repo.says(source, "an algorithm of my own")
    prefix = local_repo.install(checkout)
    (example,) = (checkout / "k4ProjectTemplate").rglob("createHelloWorld.py")
    options = shutil.copy(example, tmp_path / "options.py")
    environment = {**os.environ, **local_repo.k4_local_repo(checkout, os.environ)}
    copies = tmp_path / "copies"
    copies.mkdir()
    done = subprocess.run(
        [sys.executable, "-P", "-c", FREEZE, str(copies)],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    lines, _, _, _, kept, originals, why = json.loads(done.stdout)
    assert str(prefix) not in kept, f"the build was not copied: {why}"
    assert str(prefix) in originals.values()
    assert not [line for line in lines if str(checkout) in line]
    recipe = Recipe(tuple(lines)).write(tmp_path / "ops")

    def runs() -> None:
        ran = subprocess.run(
            launcher(recipe, tmp_path, ["k4run", str(options), "-n", "1"]),
            env={"PATH": "/usr/bin:/bin", "HOME": "/", "USER": os.environ.get("USER", "x")},
            capture_output=True,
            text=True,
            check=False,
        )
        assert ran.returncode == 0, ran.stdout + ran.stderr
        assert "an algorithm of my own" in ran.stderr, ran.stdout + ran.stderr

    for library in prefix.rglob("*.so"):
        library.write_bytes(b"broken")
    runs()
    shutil.rmtree(checkout)
    runs()


def test_a_study_runs_on_its_copies_and_on_the_software_of_its_shell(tmp_path: Path) -> None:
    k4geo = os.environ.get("K4GEO")
    if not k4geo or not (Path(k4geo) / CLD_COMPACT).is_file() or not os.environ.get("CLDCONFIG"):
        pytest.skip("$K4GEO with the CLD geometry and $CLDCONFIG are required")
    if not all(shutil.which(p) for p in ("ddsim", "k4run")) or not importlib.util.find_spec(
        "podio"
    ):
        pytest.skip("ddsim, k4run and podio from the Key4hep stack are required")
    pytest.importorskip("optuna")
    searched = [Path(each) / LIBRARY for each in os.environ["LD_LIBRARY_PATH"].split(":")]
    library = next(path for path in searched if path.is_file())

    # a k4geo of one's own, which says when it is loaded and whose compact file differs; a
    # library in no build, which stays where it is; a package, used by the evaluator
    geometry = local_repo.clone("k4geo", tmp_path)
    compact = geometry / CLD_COMPACT
    compact.write_text(compact.read_text() + "<!-- of my own -->\n")
    local_repo.says(min((geometry / "detector" / "calorimeter").glob("*.cpp")), LOADED)
    prefix = local_repo.install(geometry)
    (tmp_path / "lib").mkdir()
    shutil.copy(library, tmp_path / "lib" / "libof_my_own.so")
    package = tmp_path / "packages" / "of_my_own.py"
    package.parent.mkdir()
    package.write_text("WORKS = True\n")
    workspace = copy_workspace(tmp_path / "workspace")
    evaluator = workspace / "evaluators" / "pfo_pi0.py"
    evaluator.write_text(evaluator.read_text() + "\nimport of_my_own\nassert of_my_own.WORKS\n")

    def few(study: dict[str, Any]) -> None:
        study["events"] = {"pi0_50gev": EVENTS}

    study = edit(workspace / "studies" / "cld-ecal-pi0-reco.yaml", few)
    (tmp_path / "home").mkdir()
    environment = {**os.environ, **local_repo.k4_local_repo(geometry, os.environ)}
    environment |= {
        "HOME": str(tmp_path / "home"),
        "XDG_CONFIG_HOME": str(tmp_path / "home" / ".config"),
        "LD_LIBRARY_PATH": f"{tmp_path / 'lib'}:{environment['LD_LIBRARY_PATH']}",
        "PYTHONPATH": f"{package.parent}:{environment.get('PYTHONPATH', '')}",
    }
    output = tmp_path / "runs" / "study"
    output.parent.mkdir()
    command = [sys.executable, "-P", "-m", "k4opt", "optimize", str(study), "--trials", "2"]
    command += ["--workers", "1", "--output", str(output)]
    log = tmp_path / "log"
    with log.open("w") as said:
        running = subprocess.Popen(
            command, env=environment, cwd=tmp_path, stdout=said, stderr=subprocess.STDOUT
        )
        first = output / "trial-000000"

        def wait_for(path: Path) -> None:
            deadline = time.monotonic() + 1800
            while not path.exists():
                assert running.poll() is None and time.monotonic() < deadline, log.read_text()
                time.sleep(1)

        wait_for(first / "samples" / "pi0_50gev" / "simulation")
        # while it simulates: another version of the package, an evaluator that fails, and a
        # rebuild of k4geo that does not work, of another geometry
        package.write_text("WORKS = False\n")
        evaluator.write_text("raise RuntimeError('edited')\n")
        for built in prefix.rglob("*.so"):
            built.unlink()
            built.write_bytes(b"broken")
        compact.write_text("<edited/>\n")
        wait_for(first / "summary.json")
        running.send_signal(signal.SIGINT)
        assert running.wait(timeout=300) == 1, log.read_text()
    shutil.rmtree(workspace)
    shutil.rmtree(package.parent)
    shutil.rmtree(geometry)
    # from a shell without any of it
    plain = {**os.environ, "HOME": environment["HOME"]}
    plain["XDG_CONFIG_HOME"] = environment["XDG_CONFIG_HOME"]
    resumed = subprocess.run(
        [*command, "--resume"], env=plain, cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert resumed.returncode == 0, resumed.stdout + resumed.stderr
    assert "trials:   2: 2 valid" in resumed.stdout, resumed.stdout
    assert str(tmp_path / "lib") in (output / "study.json").read_text()
    for number in range(2):
        summary = json.loads((output / f"trial-{number:06d}" / "summary.json").read_text())
        copy = Path(summary["geometry"]["source_root"])
        assert copy.parent == output.parent / ".k4opt" / "snapshots"
        manifest = output / f"trial-{number:06d}" / summary["geometry"]["manifest"]
        assert json.loads(manifest.read_text())["source"]["git"]["dirty"] is True  # of k4geo
        stages = summary["samples"]["pi0_50gev"]["stages"]
        assert stages["simulation"]["events_read"] == EVENTS
        assert stages["reconstruction"]["events_read"] == EVENTS
        for stage, program in (("simulation", "ddsim"), ("reconstruction", "k4run")):
            at = output / f"trial-{number:06d}" / "samples" / "pi0_50gev" / stage
            # of the trial that was interrupted, the log of each attempt: the last one ended
            said_by = max(at.rglob(f"{program}.stderr.log"), key=lambda path: path.stat().st_mtime)
            assert LOADED in said_by.read_text(), f"{program} loaded another k4geo"
