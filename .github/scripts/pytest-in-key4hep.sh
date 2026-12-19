#!/usr/bin/env bash
# Run pytest with the given arguments inside the Key4hep container, with CVMFS mounted (CI sets it
# up first), on one worker per physical core (`-n auto`: a ddsim takes ~3 GB). It writes
# coverage.xml and junit.xml to the working directory, for Codecov. --init makes PID 1 a process
# that reaps orphans: bash runs pytest, its last command, in its own place, and the orphans the
# tests leave (test_program.py checks that a killed program's children are gone) would otherwise
# stay zombies.
#
#   .github/scripts/pytest-in-key4hep.sh tests/unit
set -euo pipefail

docker run --rm --init \
    --device /dev/fuse \
    --cap-add SYS_ADMIN \
    --cap-add SYS_PTRACE \
    --volume /cvmfs:/cvmfs:shared \
    --volume "${PWD}:/workspace" \
    --workdir /workspace \
    -e CI=true \
    "${CONTAINER_IMAGE:?the Key4hep image to run in}" bash -c '
    set -e
    tests=("$@")
    set --  # setup.sh reads the positional parameters as its own options

    # the image has it: only fetch the package metadata (~1.5 min) when it does not
    if ! command -v strace > /dev/null; then
        echo "::group::Install strace, which observes the stages"
        dnf install -y --disablerepo=cern strace
        echo "::endgroup::"
    fi

    # ends this shell if setting up takes more than 20 min; the limits of the jobs leave room for it
    .github/scripts/watch-setup.sh $$ &
    watcher=$!

    echo "::group::Set-up key4hep"
    source setup.sh
    echo "::endgroup::"

    echo "::group::Install k4opt"
    pip install --no-build-isolation --no-deps ".[test]"
    echo "::endgroup::"

    kill "${watcher}"

    python -m pytest -p xdist -n auto "${tests[@]}" --durations=20 \
        --cov --cov-report=xml:/workspace/coverage.xml \
        --junitxml=junit.xml -o junit_family=legacy
' bash "$@"
