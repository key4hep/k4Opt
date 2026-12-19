#!/usr/bin/env bash
# List what runs every 5 min while a shell sets up Key4hep, and end that shell after 20 min. The
# setup reads from CVMFS and the network and prints little: a stall then fails early, and the log
# shows where it was. Stopped by SIGTERM, once the setup is done.
#
#   .github/scripts/watch-setup.sh PID &
set -uo pipefail

shell="${1:?the process ID of the shell that sets up}"
trap 'kill $(jobs -p) 2> /dev/null; exit 0' TERM

# each read with a limit: even the command of a process that waits for CVMFS may not be readable
list() {
    local process command
    for process in /proc/[0-9]*; do
        command="$(timeout 5 cat "${process}/cmdline" 2> /dev/null | tr '\0\n' '  ' | cut -c1-200)"
        if [ -n "${command}" ]; then  # not a thread of the kernel, nor one that ended
            echo "  ${process#/proc/} [$(timeout 5 cat "${process}/wchan" 2> /dev/null)] ${command}"
        fi
    done
}

for minutes in 5 10 15 20; do
    sleep 300 &
    wait "$!"
    if [ "${minutes}" -lt 20 ]; then
        echo "⏳ Still setting up after ${minutes} min. What runs (process, what it waits for, command):"
        list &  # in the background: however long it takes, the setup ends after 20 min
    fi
done
echo "::error::Setting up Key4hep and k4opt took more than 20 min. What ran is listed above."
kill -KILL "${shell}"  # whatever the setup does with the other signals
