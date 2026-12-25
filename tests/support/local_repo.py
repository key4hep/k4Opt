"""Key4hep packages built as a physicist builds their own: cloned at the revision the nightly was
built from, changed, installed, and put in front of the stack by the stack's own ``k4_local_repo``
(network, a compiler and the Key4hep nightly)."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

from k4opt.software.stack import Release

SETUP = "/cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh"
FUNCTIONS = f"""
set --
source {SETUP} > /dev/null 2>&1
declare -p lcg_setup
declare -f k4_local_repo _replace_marlin_dll
"""


def clone(name: str, root: Path) -> Path:
    """The key4hep repository ``name`` in ``root/name``, as the nightly was built from it."""
    if not all(shutil.which(each) for each in ("git", "cmake")) or not Path(SETUP).is_file():
        pytest.skip("git, cmake and the Key4hep nightly are required")
    checkout = root / name
    source = f"https://github.com/key4hep/{name}.git"
    command = ["git", "clone", "-q", "--filter=blob:none", source, str(checkout)]
    subprocess.run(command, check=True)
    release = Release.of(os.environ.get("KEY4HEP_STACK"))
    package = release.package(name) if release else None
    if package is not None and package.revision is not None:
        subprocess.run(["git", "-C", str(checkout), "checkout", "-q", package.revision], check=True)
    return checkout


def says(source: Path, text: str) -> None:
    """Change ``source`` so that the library it is of says ``text`` on stderr when it is loaded."""
    code = source.read_text()
    source.write_text(
        f"#include <cstdio>\n{code}\n"
        f'namespace {{ [[maybe_unused]] const int of_my_own = std::fputs("{text}\\n", stderr); }}\n'
    )


def install(checkout: Path) -> Path:
    """Build ``checkout`` and install it into ``checkout/install``."""
    configure = ["cmake", "-S", ".", "-B", "build", "-DCMAKE_INSTALL_PREFIX=install"]
    configure += ["-DCMAKE_CXX_STANDARD=20", "-DBUILD_TESTING=OFF"]
    build = ["cmake", "--build", "build", "-j", str(min(os.cpu_count() or 1, 16))]
    for command in (configure, [*build, "--target", "install"]):
        done = subprocess.run(command, cwd=checkout, capture_output=True, text=True, check=False)
        assert done.returncode == 0, (done.stdout + done.stderr)[-4000:]
    return checkout / "install"


def k4_local_repo(checkout: Path, environment: Mapping[str, str]) -> dict[str, str]:
    """The variables the stack's ``k4_local_repo``, run in ``checkout``, sets otherwise than
    ``environment`` has them."""
    plain = {"PATH": "/usr/bin:/bin", "HOME": str(checkout.parent)}
    functions = subprocess.run(
        ["bash", "-c", FUNCTIONS], env=plain, capture_output=True, text=True, check=True
    ).stdout
    assert "k4_local_repo" in functions, f"{SETUP} defines no k4_local_repo any more"
    said = subprocess.run(
        ["bash", "-c", f"{functions}\nk4_local_repo > /dev/null; env -0"],
        env=dict(environment),
        cwd=checkout,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    after = dict(line.partition("=")[::2] for line in said.split("\0") if line)
    ours = {"PWD", "OLDPWD", "SHLVL", "_"}
    return {
        name: value
        for name, value in after.items()
        if environment.get(name) != value and name not in ours
    }
