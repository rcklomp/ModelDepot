#!/usr/bin/env bash
# Build the ModelDepot image for the NAS on THIS machine, test it, and save it as one file to copy to the NAS.
#
#   git clone http://klompnas3971.lan:3000/ronald/ModelDepot.git && cd ModelDepot     # the folder git creates; it holds the Dockerfile
#   scripts/build-image.sh
#
# It checks everything first and says in plain words what is wrong, instead of failing somewhere in the middle of a build.
# Result: dist/modeldepot-<version>.tar.gz (the image for linux/amd64, the NAS's CPU). Nothing is sent anywhere.
# Optional: PLATFORM=linux/arm64 scripts/build-image.sh   (for an ARM NAS; the DS713+ is amd64)
set -u
cd "$(dirname "$0")/.." || exit 1
PLATFORM="${PLATFORM:-linux/amd64}"
PORT="${SMOKE_PORT:-18090}"
NAME="modeldepot-smoke-$$"

die() { printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }
say() { printf '\n== %s\n' "$*"; }

say "1/5 Checking this machine"
[ -f Dockerfile ] && [ -f server/__init__.py ] || die "this is not the ModelDepot folder (no Dockerfile here). Run: cd <the folder you cloned ModelDepot into>, then scripts/build-image.sh"
command -v docker >/dev/null 2>&1 || die "Docker is not installed. Install Docker Desktop (https://www.docker.com/products/docker-desktop/), start it, then run this again."
docker info >/dev/null 2>&1 || die "Docker is installed but not running. Start it (Mac: open -a Docker), wait until the whale icon in the menu bar stops moving and 'docker info' shows a 'Server:' section (1-2 minutes), then run this again."
command -v curl >/dev/null 2>&1 || die "curl is missing (needed for the self-test)."
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' server/__init__.py)"
[ -n "$VERSION" ] || die "cannot read the version from server/__init__.py."
HOST_ARCH="$(uname -m)"
echo "ModelDepot $VERSION, building for $PLATFORM on this $HOST_ARCH machine."
if [ "$HOST_ARCH" = "arm64" ] && [ "$PLATFORM" = "linux/amd64" ]; then
  echo "This Mac has an Apple chip and the NAS does not: the build runs under emulation. Expect 5-15 minutes the first time (it looks stuck at 'pip install'; it is not)."
  echo "Faster: Docker Desktop > Settings > General > 'Use Rosetta for x86_64/amd64 emulation on Apple Silicon'."
fi
FREE_KB="$(df -Pk . | awk 'NR==2{print $4}')"
[ "${FREE_KB:-0}" -gt 3000000 ] || die "less than 3 GB free on this disk; the build and the saved image need room."

say "2/5 Building the image (needs the internet: Docker Hub and PyPI)"
if ! docker build --platform "$PLATFORM" -t modeldepot:latest -t "modeldepot:$VERSION" .; then
  die "the build failed; the lines above say where. Common causes: no internet or a proxy ('could not resolve', 'timeout'); Docker Desktop out of memory or disk (Settings > Resources: give it 4 GB+); on Apple chips 'exec format error' or 'qemu: uncaught target signal' = turn on Rosetta (Settings > General) and run this again."
fi

say "3/5 Testing the image: start it and ask it which version it is"
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1; }
trap cleanup EXIT
docker run -d --rm --platform "$PLATFORM" --name "$NAME" -p "127.0.0.1:$PORT:8000" modeldepot:latest >/dev/null 2>&1 \
  || die "the container did not start (port $PORT busy? try SMOKE_PORT=18091 scripts/build-image.sh)."
UP=""
for _ in $(seq 1 45); do
  if curl -fsS --max-time 3 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then UP=1; break; fi
  sleep 2
done
if [ -z "$UP" ]; then docker logs "$NAME" 2>&1 | tail -15; die "the container started but never became healthy (log above)."; fi
RUNNING="$(curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/hub/status" | sed -n 's/.*"version":"\([^"]*\)".*/\1/p')"
[ "$RUNNING" = "$VERSION" ] || die "the container says version '$RUNNING', the code says '$VERSION': the build is not what you think it is."
echo "OK: the image answers, version $RUNNING."
cleanup; trap - EXIT

say "4/5 Saving the image to one file"
mkdir -p dist
OUT="dist/modeldepot-$VERSION.tar.gz"
docker save "modeldepot:$VERSION" modeldepot:latest | gzip > "$OUT" || die "could not write $OUT (disk full?)."
echo "$OUT ($(du -h "$OUT" | cut -f1))"

say "5/5 Done. Next: put it on the NAS (steps 4 to 6 of method B in docs/DEPLOYMENT.md section 1):"
cat <<EOF
  4. Copy the file, docker-compose.yml and .env (.env.example filled in) to the NAS, e.g.:
       scp $OUT docker-compose.yml .env <nas-user>@<nas>:/volume1/docker/modeldepot-app/
  5. On the NAS (ssh in; on Synology Docker needs root, so use sudo):
       cd /volume1/docker/modeldepot-app
       sudo docker load < modeldepot-$VERSION.tar.gz
       sudo docker-compose up -d          # the old DS713+ has docker-compose with a dash
  6. Check the running version: http://<nas>:8090 (footer, bottom right) or curl -s http://<nas>:8090/api/hub/status
EOF
