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
#
# On a machine whose system Key4hep does not run on (SLES, say), k4opt runs Key4hep in a container
# that a profile names (container:). Set up k4opt alone, for this machine, with
#
#   source setup.sh --host [--container "apptainer exec -B /cvmfs /path/to/el9.sif"]
#
# which needs neither Key4hep nor CVMFS here: a virtual environment with k4opt (py-venv-host), and
# the pure-Python packages k4opt brings into Key4hep's own Python (.k4opt/payload-*). With
# --container, Key4hep is also set up once in that container, to show now what would fail later.

# Run instead of sourced, all of this would end with its own shell
if [ "${BASH_SOURCE[0]:-}" = "$0" ]; then
    echo "❌ Source this script: source setup.sh"
    exit 1
fi

K4OPT_REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"  # through links: as Python says it
export K4OPT_REPO

# Leave an active venv (this one, or another). Deactivating it restores the paths from before it:
# those of a stack sourced since are kept. A shell started from one with an active venv has its
# paths, but no deactivate.
if [ -n "${VIRTUAL_ENV:-}" ]; then
    _without_venv() { tr ':' '\n' <<< "$1" | grep -vF "${VIRTUAL_ENV}/" | paste -sd: -; }
    _path="$(_without_venv "${PATH}")"
    _pythonpath="$(_without_venv "${PYTHONPATH:-}")"
    _pythonhome="${PYTHONHOME:-}"
    if declare -F deactivate > /dev/null; then
        deactivate
    fi
    unset VIRTUAL_ENV PYTHONPATH
    export PATH="${_path}"
    [ -z "${_pythonpath}" ] || export PYTHONPATH="${_pythonpath}"
    [ -z "${_pythonhome}" ] || export PYTHONHOME="${_pythonhome}"
    unset -f _without_venv
    unset _path _pythonpath _pythonhome
fi

# Only its own options are read: sourced without any, it is given those of the script it is
# sourced from, which are not for it.
_k4opt_host=0
_k4opt_container=""
case "${1:-}" in
    --host | --container)
        while [ $# -gt 0 ]; do
            case "$1" in
                --host) _k4opt_host=1 ;;
                --container)
                    _k4opt_host=1
                    _k4opt_container="${2:-}"
                    [ $# -lt 2 ] || shift
                    [ -n "${_k4opt_container}" ] || {
                        echo "❌ --container needs the command that runs a program in the container."
                        unset _k4opt_host _k4opt_container
                        return 1
                    }
                    ;;
                *)
                    echo "❌ Unknown option $1 (--host, --container \"COMMAND\")."
                    unset _k4opt_host _k4opt_container
                    return 1
                    ;;
            esac
            shift
        done
        ;;
esac
if [ "${_k4opt_host}" = 1 ]; then
    bash "${K4OPT_REPO}/scripts/setup-host.sh" "${_k4opt_container}" || {
        unset _k4opt_host _k4opt_container
        return 1
    }
    unset _k4opt_host _k4opt_container
    . "${K4OPT_REPO}/py-venv-host/bin/activate"
    return
fi
unset _k4opt_host _k4opt_container

if [ -z "${KEY4HEP_STACK:-}" ]; then
    # The stack's own setup only advertises its other variants: its output is shown when it fails,
    # which KEY4HEP_STACK tells (|| true: under set -e, as in CI, the shell would end first).
    _stack_log="$(mktemp)"
    source /cvmfs/sw-nightlies.hsf.org/key4hep/setup.sh > "${_stack_log}" || true
    [ -n "${KEY4HEP_STACK:-}" ] || cat "${_stack_log}"
    if [ -z "${KEY4HEP_STACK:-}" ] && grep -q "Unsupported OS" "${_stack_log}"; then
        echo "ℹ️  Key4hep does not run on this machine's system. To run it in a container that"
        echo "   k4opt starts for you, set up k4opt alone here: source setup.sh --host"
    fi
    rm -f "${_stack_log}"
    unset _stack_log
fi
if [ -z "${KEY4HEP_STACK:-}" ]; then
    echo "❌ Sourcing the Key4hep stack failed."
    return 1
fi
echo "✅ Key4hep stack: ${KEY4HEP_STACK%/setup.sh}"

# Python virtual environment layered on the CVMFS stack
mkdir -p ~/.local/bin
export PATH=~/.local/bin:"${PATH}"

# Made executable once it is complete: an interrupted download is tried again
if [ ! -x ~/.local/bin/cvmfs-venv ]; then
    curl -fsSL --retry 5 https://raw.githubusercontent.com/jbeirer/cvmfs-venv/main/cvmfs-venv.sh -o ~/.local/bin/cvmfs-venv || {
        rm -f ~/.local/bin/cvmfs-venv
        echo "❌ Could not download cvmfs-venv."
        return 1
    }
    chmod +x ~/.local/bin/cvmfs-venv
fi

# A venv works only at the path it was made at and with the Python it was made from. Both are
# stamped into it, and it is made again (it holds only what this script installs) when either
# differs: a container mounting this checkout elsewhere, another stack or weekday's build.
_venv="${K4OPT_REPO}/py-venv"
_python="$(command -v python3 || echo python3)"
_stamp="${_venv} ${_python}"
if ! _stamp+=" $(python3 -c 'import platform; print(platform.python_version())' 2>/dev/null)"; then
    echo "❌ ${_python} does not run with the Key4hep stack: another Python environment"
    echo "   (conda?) is active. Source setup.sh in a new shell without it."
    unset _venv _python _stamp
    return 1
fi
unset _python
if [ "$(cat "${_venv}/made-for" 2>/dev/null)" != "${_stamp}" ]; then
    if [ -d "${_venv}" ]; then
        echo "🔄 'py-venv' was made for another path or Key4hep stack. Making it again."
        rm -rf "${_venv}"
    else
        echo "🔄 Making the virtual environment 'py-venv'."
    fi
    # --no-update: pip and setuptools are not upgraded from the network; k4opt is built with the
    # stack's setuptools. Older copies of cvmfs-venv exit with 0 even when they fail: the activate
    # script tells.
    if ! cvmfs-venv --no-update "${_venv}" || [ ! -f "${_venv}/bin/activate" ]; then
        echo "❌ Making 'py-venv' failed."
        unset _venv _stamp
        return 1
    fi
    echo "${_stamp}" > "${_venv}/made-for"
fi
unset _stamp

. "${_venv}/bin/activate" || return 1
unset _venv

# Development and test tools and k4opt itself (editable), installed by uv (the stack's, or one
# that cvmfs-venv installs), which installs only into an active venv. Dependencies are never
# resolved: they come from the Key4hep stack, and resolving them would parse the metadata of every
# installed package (some are broken on CVMFS). uv's cache and the venv may be on different
# filesystems: files are copied. k4opt is built with the stack's setuptools, whose plugins (pbr)
# warn about their own deprecations at every build: PYTHONWARNINGS keeps those out of the
# terminal, errors still show. Building k4opt takes seconds, and its code is used from the
# checkout: it is installed again only when pyproject.toml changed since.
uv pip install --quiet --link-mode=copy --no-deps -r "${K4OPT_REPO}/requirements.txt" || return 1
if [ "${K4OPT_REPO}/pyproject.toml" -nt "${VIRTUAL_ENV}/k4opt-installed" ]; then
    PYTHONWARNINGS=ignore uv pip install --quiet --link-mode=copy --no-build-isolation --no-deps \
        -e "${K4OPT_REPO}" || return 1
    touch "${VIRTUAL_ENV}/k4opt-installed"
fi

# (Re)install the git hook on every run (not in CI, where nobody commits): the hook records the
# interpreter that installed it, so a hook created under a different stack or venv goes stale.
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
