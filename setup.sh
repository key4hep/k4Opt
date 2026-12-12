#!/bin/bash
# Set up a Key4hep-based development environment for k4opt.
#
#   source setup.sh
#
# Sources the Key4hep stack (unless one is already active), creates a CVMFS-aware virtual
# environment on top of it, installs the development tools, k4opt itself in editable mode and the
# pre-commit hooks.
#
# The stack is Key4hep's current build: the LCG nightly view (devkey-head) on AlmaLinux 9 and 10.
# Its weekday slot holds a new build every week, so it cannot be pinned; k4opt records the build
# every run ran on. To use another weekday's build, source it before this script:
#
#   source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh -r Fri
#   source setup.sh

K4OPT_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"  # through links: as Python says it
export K4OPT_REPO

if [ -z "${KEY4HEP_STACK:-}" ]; then
    # The stack's own setup only advertises its other variants: its output is shown when it fails.
    _stack_log="$(mktemp)"
    source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh > "${_stack_log}"
    if [ -z "${KEY4HEP_STACK:-}" ]; then
        cat "${_stack_log}"
        rm -f "${_stack_log}"
        unset _stack_log
        echo "❌ Sourcing the Key4hep stack failed."
        return 1
    fi
    rm -f "${_stack_log}"
    unset _stack_log
    echo "✅ Key4hep stack: ${KEY4HEP_STACK%/setup.sh}"
else
    echo "✅ KEY4HEP_STACK is already set. Skipping Key4HEP environment setup."
fi

# Python virtual environment layered on the CVMFS stack
mkdir -p ~/.local/bin
export PATH=~/.local/bin:"${PATH}"

if [ ! -f ~/.local/bin/cvmfs-venv ]; then
    curl -fsL https://raw.githubusercontent.com/jbeirer/cvmfs-venv/main/cvmfs-venv.sh -o ~/.local/bin/cvmfs-venv || {
        rm -f ~/.local/bin/cvmfs-venv
        echo "❌ Could not download cvmfs-venv."
        return 1
    }
    chmod +x ~/.local/bin/cvmfs-venv
fi

if [ ! -d "${K4OPT_REPO}/py-venv" ]; then
    cvmfs-venv "${K4OPT_REPO}/py-venv" || return 1
else
    echo "✅ Virtual environment 'py-venv' already exists. Skipping creation."
fi

if [ "${VIRTUAL_ENV:-}" != "${K4OPT_REPO}/py-venv" ]; then
    echo "🔄 Activating virtual environment..."
    . "${K4OPT_REPO}/py-venv/bin/activate" || return 1
else
    echo "✅ Virtual environment is already active."
fi

# A py-venv made elsewhere (in the devcontainer, at /srv/py-venv) activates nothing here: pip
# would then install into ~/.local, where that copy of k4opt shadows every environment of this
# account. Stop instead, and say how to make one here.
if [ "$(python -c 'import os, sys; print(os.path.realpath(sys.prefix))' 2>/dev/null)" \
    != "$(realpath "${K4OPT_REPO}/py-venv")" ]; then
    echo "❌ ${K4OPT_REPO}/py-venv was made elsewhere (see its pyvenv.cfg) and does not work here."
    echo "   Remove it and source this script again: rm -rf ${K4OPT_REPO}/py-venv"
    deactivate 2>/dev/null || true  # leave no environment active that does not work
    return 1
fi

# Development tools and k4opt itself (editable). Dependencies are never resolved
# by pip: they come from the Key4hep stack, and resolving them would make pip
# parse the metadata of every installed package (some are broken on CVMFS).
# --ignore-installed keeps pip from even looking at the stack's copies.
# k4opt is built with the stack's setuptools, whose plugins (pbr) warn about their own
# deprecations at every build: PYTHONWARNINGS keeps those out of the terminal, errors still show.
pip install --quiet --no-dependencies --ignore-installed -r "${K4OPT_REPO}/requirements.txt" || return 1
PYTHONWARNINGS=ignore pip install --quiet --no-build-isolation --no-deps --ignore-installed \
    -e "${K4OPT_REPO}" || return 1

# Some nightlies ship an unusable pytest package; fill the gap, again without
# dependency resolution.
if ! python -c "import pytest; pytest.__version__" &>/dev/null; then
    pip install --quiet --no-dependencies --ignore-installed \
        pytest pytest-cov coverage pluggy iniconfig packaging pygments || return 1
fi

# (Re)install the git hook on every run (not in CI, where nobody commits): the hook records the interpreter that
# installed it, so a hook created under a different stack or venv goes stale.
if [ -n "${CI:-}" ]; then
    echo "ℹ️  CI detected: skipping the git hook installation."
elif (cd "${K4OPT_REPO}" && python -m pre_commit install --install-hooks > /dev/null); then
    echo "✅ Pre-commit hooks installed."
else
    echo "⚠️  Could not install the pre-commit hooks; run 'python -m pre_commit install' manually."
fi

if [ -z "${K4GEO:-}" ] || [ ! -d "${K4GEO}" ]; then
    echo "⚠️  \$K4GEO='${K4GEO:-}' does not exist in this stack (incomplete nightly?)."
    echo "   Relative geometry paths will not resolve; in a new shell, try another weekday's build:"
    echo "   source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh -r Fri && source setup.sh"
fi
echo "✅ k4opt environment ready (K4GEO=${K4GEO:-unset})."
