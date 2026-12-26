#!/bin/sh
# Start Nginx with what the deployment decides: where the published studies are (STUDIO_PUBLICATION)
# and the catalog of k4OptHub (STUDIO_HUB, the address of the file), and the name servers of the
# machine, which Nginx does not read by itself. Only /tmp is written to.
set -eu

# the addresses are written into Nginx's configuration: nothing but an address may be in one, on one line
is_address() {
  case $1 in
    *[!A-Za-z0-9.:/_-]*) return 1 ;;
    http://?* | https://?*) ;;
    *) return 1 ;;
  esac
}

publication=${STUDIO_PUBLICATION:-https://k4opt-data.web.cern.ch}
publication=${publication%/}
if ! is_address "${publication}"; then
  echo "STUDIO_PUBLICATION is no http(s) address of a publication" >&2
  exit 1
fi
hub=${STUDIO_HUB:-https://key4hep.github.io/k4Opt/hub/hub.json}
if ! is_address "${hub}" || [ "${hub%.json}" = "${hub}" ]; then
  echo "STUDIO_HUB is no http(s) address of a .json file" >&2
  exit 1
fi

servers=$(awk '/^nameserver/ { print ($2 ~ /:/ ? "[" $2 "]" : $2) }' /etc/resolv.conf | tr '\n' ' ')
{
  echo "resolver ${servers:-127.0.0.1} valid=60s;"
  echo "map \"\" \$publication { default \"${publication}\"; }"
  echo "map \"\" \$hub { default \"${hub}\"; }"
} > /tmp/publication.conf

exec nginx -g "daemon off;"
