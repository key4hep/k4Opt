#!/usr/bin/env bash
# Start Studio's image as OpenShift does, an arbitrary user with nothing writable but /tmp, beside a
# small publication, and check what it serves and passes on, and what it does not.
#
#   docker build -t k4opt-studio studio && studio/scripts/container.sh k4opt-studio
#
# DOCKER names another program than docker, and DOCKER_RUN more options of its `run`.
set -euo pipefail

image=$1
docker=${DOCKER:-docker}
base=http://127.0.0.1:8080
work=$(mktemp -d)
study=00000000-0000-4000-8000-000000000001
snapshot=0123456789abcdef

mkdir -p "${work}/studies/${study}/snapshots" "${work}/private"
echo '{"format": "k4opt.catalog/1", "studies": []}' > "${work}/catalog.json"
echo '{"a": "study"}' > "${work}/studies/${study}/snapshots/${snapshot}.json"
echo secret > "${work}/private/notes.json"
# what it was asked with, beside the files: nothing of a reader may be in it
python3 - "${work}" > "${work}/asked" 2> /dev/null <<'PY' &
import functools, http.server, sys
class Handler(http.server.SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Set-Cookie", "session=1")
        super().end_headers()
    def do_GET(self):
        print(self.path, sorted(name.lower() for name in self.headers), flush=True)
        super().do_GET()
http.server.ThreadingHTTPServer(("127.0.0.1", 18099), functools.partial(Handler, directory=sys.argv[1])).serve_forever()
PY
server=$!
name=studio-probe-$$
stop() {
  "${docker}" rm -f "${name}" > /dev/null 2>&1 || true
  kill "${server}" 2> /dev/null || true
  rm -r "${work}"
}
trap stop EXIT

# shellcheck disable=SC2086  # options, split as written
"${docker}" run -d --name "${name}" --network host ${DOCKER_RUN:---user 123456:0} --read-only \
  --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges \
  -e STUDIO_PUBLICATION=http://127.0.0.1:18099 "${image}" > /dev/null
for _ in $(seq 1 30); do
  if [ "$(curl -s "${base}/healthz")" = ok ]; then break; fi
  sleep 1
done

failed=0
check() { # what is checked, what is expected, what is found
  if [ "$2" = "$3" ]; then echo "ok    $1"; else
    echo "FAIL  $1: expected '$2', found '$3'"
    failed=1
  fi
}
status() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
header() { curl -s -o /dev/null -D - "$2" | tr -d '\r' | sed -n "s/^$1: //Ip"; }

check "it answers the probes" ok "$(curl -s "${base}/healthz")"
check "it serves both pages" "200 200" "$(status "${base}/") $(status "${base}/local.html")"
check "the catalog is passed on" "$(cat "${work}/catalog.json")" \
  "$(curl -s -H 'Cookie: reader=1' -H 'Referer: http://x.y/' "${base}/data/catalog.json?reader=1")"
path=data/studies/${study}/snapshots/${snapshot}.json
check "a study is passed on" '{"a": "study"}' "$(curl -s "${base}/${path}")"
check "a study may be kept for good" "public, max-age=31536000, immutable" "$(header Cache-Control "${base}/${path}")"
check "no cookie comes with it" "" "$(header Set-Cookie "${base}/${path}")"
check "a study that is not there" 404 "$(status "${base}/data/studies/${study}/snapshots/ffffffffffffffff.json")"
for other in private/notes.json "studies/${study}/" "studies/${study}/../../private/notes.json" \
  "studies/${study}/snapshots/..%2f..%2f..%2fprivate%2fnotes.json" ""; do
  check "nothing else is: /data/${other}" 404 "$(status --path-as-is "${base}/data/${other}")"
done
check "nothing is taken" "403 403" \
  "$(status -X POST "${base}/data/catalog.json") $(status -X PUT -d x "${base}/${path}")"
check "nothing of the reader is passed on" "/catalog.json ['host', 'user-agent']" \
  "$(head -1 "${work}/asked" | sed "s/'connection', //")"
kill "${server}" && wait "${server}" 2> /dev/null || true
check "what was read stays at hand without the publication" '{"a": "study"}' "$(curl -s "${base}/${path}")"
check "and the rest of Studio works" 200 "$(status "${base}/local.html")"
exit "${failed}"
