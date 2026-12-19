#!/bin/sh
# Start Nginx with what the deployment decides: where the published studies are (STUDIO_PUBLICATION),
# and the name servers of the machine, which Nginx does not read by itself. Only /tmp is written to.
set -eu

publication=${STUDIO_PUBLICATION:-https://k4opt-data.web.cern.ch}
publication=${publication%/}
case ${publication} in
  http://* | https://*) ;;
  *) publication= ;;
esac
# the address is written into Nginx's configuration: nothing but an address may be in it
if [ -z "${publication}" ] || printf %s "${publication}" | grep -q '[^A-Za-z0-9.:/_-]'; then
  echo "STUDIO_PUBLICATION is no http(s) address of a publication" >&2
  exit 1
fi

servers=$(awk '/^nameserver/ { print ($2 ~ /:/ ? "[" $2 "]" : $2) }' /etc/resolv.conf | tr '\n' ' ')
{
  echo "resolver ${servers:-127.0.0.1} valid=60s;"
  echo "map \"\" \$publication { default \"${publication}\"; }"
} > /tmp/publication.conf

exec nginx -g "daemon off;"
