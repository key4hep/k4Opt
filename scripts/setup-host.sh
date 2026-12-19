#!/bin/bash
# k4opt alone, on a machine whose system Key4hep does not run on, to run Key4hep in a container
# that a profile names. Run by `source setup.sh --host [--container COMMAND]`, which then activates
# what it makes; needs neither Key4hep nor CVMFS on the machine. It makes, in the checkout:
#
#   py-venv-host/         k4opt (editable) and its dependencies, for a Python of this machine's
#                         (3.13.4 or later: one found here, or one that uv fetches)
#   .k4opt/payload-HASH/  what k4opt brings into Key4hep's own Python: a link to its package, and
#                         the pure-Python packages a build of Key4hep may lack, named by what they
#                         are; .k4opt/payload names the current one
#
# and nothing again, from no network, while neither k4opt's pyproject.toml nor those packages change.
#
# $1: the container's command, if given: Key4hep's nightly is then set up once in it, to show now
# what would fail later.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
container="${1:-}"
venv="${repo}/py-venv-host"
kept="${repo}/.k4opt"

# What a build of Key4hep may lack, pinned, each pure Python: Optuna (the default strategy of
# k4opt optimize; the pin of requirements.txt), and Rich with what it imports (how k4opt draws in
# the terminal; stable releases have none). Their other dependencies come from Key4hep.
packages=(
    "$(grep -E '^optuna==' "${repo}/requirements.txt")"
    rich==15.0.0 markdown-it-py==4.0.0 mdurl==0.1.2 pygments==2.21.0
)

fail() {
    echo "❌ $1" >&2
    exit 1
}

export PATH="${PATH}:${HOME}/.local/bin"
if ! command -v uv > /dev/null; then
    echo "🔄 Fetching uv into ~/.local/bin."
    mkdir -p ~/.local/bin
    curl -fsSL https://astral.sh/uv/install.sh \
        | env UV_INSTALL_DIR="${HOME}/.local/bin" INSTALLER_NO_MODIFY_PATH=1 sh > /dev/null 2>&1 \
        || fail "Could not fetch uv, which sets k4opt up here: install it (https://docs.astral.sh/uv/) and try again."
fi

# A virtual environment works only at the path it was made at and with the Python it was made
# from: both are stamped into it, and it is made again when either differs (a copied checkout,
# whose environment would run the k4opt of the original; a Python that was replaced or is gone)
stamp() {
    echo "${venv} $("${venv}/bin/python" -I -c \
        'import sys; print(sys.prefix, sys.base_prefix, sys.version.split()[0])' 2> /dev/null)"
}
if [ ! -e "${venv}/made-for" ] || [ "$(cat "${venv}/made-for")" != "$(stamp)" ]; then
    echo "🔄 Making 'py-venv-host' (k4opt for this machine)."
    rm -rf "${venv}"
    uv venv --quiet --python '>=3.13.4' "${venv}" \
        || fail "No Python 3.13.4 or later was found here, and none could be fetched."
    stamp > "${venv}/made-for"
fi
if [ ! -e "${venv}/k4opt-installed" ] || [ "${repo}/pyproject.toml" -nt "${venv}/k4opt-installed" ]; then
    uv pip install --quiet --python "${venv}/bin/python" -e "${repo}" \
        || fail "Installing k4opt into 'py-venv-host' failed."
    touch "${venv}/k4opt-installed"
fi

# k4opt's own metadata goes with it: where Python reads its version, which records name
metadata="$(echo "${venv}"/lib/python3*/site-packages/k4opt-*.dist-info)"
wanted="$(printf '%s\n' "${packages[@]}" "${repo}/k4opt"; sha256sum < "${metadata}/METADATA")"
current="${kept}/$(cat "${kept}/payload" 2> /dev/null || echo none)"
if [ "$(cat "${current}/.k4opt-payload" 2> /dev/null)" != "${wanted}" ]; then
    mkdir -p "${kept}"
    name="payload-$(echo "${wanted}" | sha256sum | cut -c1-12)"
    if [ ! -e "${kept}/${name}/.k4opt-payload" ]; then
        new="$(mktemp -d "${kept}/new.XXXXXX")"
        trap 'rm -rf "${new}"' EXIT
        uv pip install --quiet --python "${venv}/bin/python" --target "${new}" \
            --no-deps --only-binary :all: "${packages[@]}" \
            || fail "Fetching the packages k4opt brings into Key4hep failed."
        if grep -qv 'none-any$' < <(grep -h '^Tag:' "${new}"/*.dist-info/WHEEL); then
            fail "One of ${packages[*]} is not pure Python: it cannot be brought into another Python."
        fi
        mkdir "${new}/$(basename "${metadata}")"
        cp "${metadata}/METADATA" "${new}/$(basename "${metadata}")/"
        ln -s "${repo}/k4opt" "${new}/k4opt"
        echo "${wanted}" > "${new}/.k4opt-payload"
        chmod 755 "${new}"
        # an older one stays: a study under way may run from it
        mv -T "${new}" "${kept}/${name}" 2> /dev/null || [ -e "${kept}/${name}/.k4opt-payload" ] \
            || fail "Could not make ${kept}/${name}."
    fi
    echo "${name}" > "${kept}/payload.$$" && mv "${kept}/payload.$$" "${kept}/payload"
    current="${kept}/${name}"
fi
echo "✅ k4opt is set up on this machine, to run Key4hep in a container."

if [ -n "${container}" ]; then
    echo "🔄 Setting Key4hep's nightly up in the container, to check it."
    # as a study on a profile that names it would be started: the same words, checks and recipe
    "${venv}/bin/python" -P - "${container}" << 'PYTHON' || exit 1
import sys

from k4opt import K4OptError
from k4opt.execution._entry import try_container

try:
    warnings = try_container(sys.argv[1])
except K4OptError as exc:
    sys.exit(f"❌ {exc}")
for warning in warnings:
    print(f"⚠️  {warning}")
PYTHON
    echo "✅ Key4hep's nightly runs in that container."
fi

cat << EOF

Name the container in a profile, in ~/.config/k4opt/profiles.yaml:

  schema_version: k4opt.profiles/v1alpha1
  profiles:
    el9:
      backend: local
      container: ${container:-apptainer exec -B /cvmfs /path/to/el9.sif}
      software: {key4hep: nightly}

and run studies on it:

  k4opt evaluate STUDY --on el9 --output DIR

EOF
