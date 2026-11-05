#!/usr/bin/env bash
# Build the ModelDepot image on THIS computer, test it, and save it as one file.
#
#   git clone <repository-address>
#   cd ModelDepot                            # the folder git created; it holds the Dockerfile
#   scripts/build-image.sh                   # an image for THIS computer's CPU type
#   scripts/build-image.sh linux/amd64       # an image for a computer with an Intel/AMD CPU (x86-64)
#   scripts/build-image.sh linux/arm64       # an image for a computer with an ARM CPU
#
# It checks everything first, starts Docker Desktop itself on a Mac when Docker is not running, and says in plain words what is
# wrong instead of failing somewhere in the middle of a build. When it is done it tells you how to start ModelDepot on this
# computer and how to move the image to another one. Nothing is sent anywhere.
# Result: dist/modeldepot-<version>.tar.gz
set -u
cd "$(dirname "$0")/.." || exit 1
PORT="${SMOKE_PORT:-18090}"
NAME="modeldepot-smoke-$$"
DOCKER_SAYS="$(mktemp "${TMPDIR:-/tmp}/modeldepot-docker.XXXXXX")"
STARTED=""
cleanup() { [ -n "$STARTED" ] && docker rm -f "$NAME" >/dev/null 2>&1; STARTED=""; rm -f "$DOCKER_SAYS"; }
trap cleanup EXIT

die() { printf '\nSTOPPED: %s\n' "$*" >&2; exit 1; }
say() { printf '\n== %s\n' "$*"; }
usage() {
  cat <<'EOT'
Usage: scripts/build-image.sh [linux/amd64 | linux/arm64]

  (no argument)  build for the CPU type of THIS computer
  linux/amd64    build for a computer with an Intel/AMD CPU (x86-64: most PCs, servers and NAS models)
  linux/arm64    build for a computer with an ARM CPU (Apple-silicon Mac, Raspberry Pi, some NAS models)

Run it in the ModelDepot folder (the one with the Dockerfile). Set SMOKE_PORT=<number> if port 18090 is busy.
EOT
}
case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  "") PLATFORM="${PLATFORM:-}" ;;
  linux/amd64|linux/arm64) PLATFORM="$1" ;;
  *) usage >&2; die "'$1' is not a platform I know. Use linux/amd64, linux/arm64, or nothing." ;;
esac

# `docker info` hangs while Docker Desktop is half started, so it gets 10 seconds, then it is stopped. (A shell `alarm` does not work:
# the docker command ignores that signal; `kill` works.) What Docker answered is kept in $DOCKER_SAYS.
docker_ready() {
  docker info >"$DOCKER_SAYS" 2>&1 &
  local pid=$! n=0
  while kill -0 "$pid" 2>/dev/null; do
    if [ "$n" -ge 10 ]; then kill "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; return 1; fi
    sleep 1; n=$((n + 1))
  done
  wait "$pid"
}
# Wait up to $1 seconds for Docker to answer, printing a dot every few seconds.
wait_ready() {
  local limit=$1 started=$SECONDS
  until docker_ready; do
    [ $((SECONDS - started)) -ge "$limit" ] && return 1
    printf '.'; sleep 3
  done
  return 0
}

say "1/5 Checking this computer"
[ -f Dockerfile ] && [ -f server/__init__.py ] || die "this is not the ModelDepot folder (no Dockerfile here). Go into the folder that git clone created, then run scripts/build-image.sh again."
command -v docker >/dev/null 2>&1 || die "Docker is not installed. Install Docker (Docker Desktop on a Mac or Windows PC: https://www.docker.com/products/docker-desktop/), then run this again."
if ! docker_ready; then
  if [ "$(uname -s)" = "Darwin" ] && [ -d /Applications/Docker.app ]; then
    echo "Docker is not running. Starting Docker Desktop; this takes 1-2 minutes."
    open -a Docker
    if ! wait_ready 150; then
      # Seen in practice: Docker Desktop opens but its virtual machine never starts. Nothing is running in it then, and a clean quit + start fixes it.
      echo
      echo "Docker Desktop did not start. Quitting it completely and starting it once more."
      osascript -e 'tell application "Docker" to quit' >/dev/null 2>&1
      n=0; while pgrep -f com.docker.backend >/dev/null 2>&1 && [ "$n" -lt 40 ]; do sleep 2; n=$((n + 1)); done
      pgrep -f com.docker.backend >/dev/null 2>&1 && die "Docker Desktop will not quit. Quit it by hand (whale icon in the menu bar > Quit), open it again, wait until 'docker info' shows a 'Server:' line, then run this script again."
      open -a Docker
      wait_ready 240 || die "Docker Desktop still did not become ready. Restart the computer or reinstall Docker Desktop, then run this script again."
    fi
    echo " Docker is ready."
  else
    echo "Docker did not answer. It said:" >&2
    tail -n 4 "$DOCKER_SAYS" >&2
    die "Docker is installed but this script cannot use it. If it says 'permission denied', run this script again with sudo, or add your user to the 'docker' group. If it says 'Cannot connect', start Docker (on Linux: sudo systemctl start docker; on Windows: start Docker Desktop), wait until 'docker info' shows a 'Server:' line, then run this again."
  fi
fi
command -v curl >/dev/null 2>&1 || die "curl is missing (needed for the self-test)."
VERSION="$(sed -n 's/^__version__ = "\(.*\)"/\1/p' server/__init__.py)"
[ -n "$VERSION" ] || die "cannot read the version from server/__init__.py."

# The CPU type Docker runs containers for on this computer.
case "$(docker info --format '{{.Architecture}}' 2>/dev/null)" in
  aarch64|arm64) HERE=linux/arm64 ;;
  x86_64|amd64)  HERE=linux/amd64 ;;
  *) HERE="" ;;
esac
if [ -z "$PLATFORM" ]; then
  [ -n "$HERE" ] || die "cannot tell the CPU type of this computer. Say which one the image is for: scripts/build-image.sh linux/amd64  (Intel/AMD)  or  scripts/build-image.sh linux/arm64  (ARM)."
  PLATFORM="$HERE"
fi
case "$PLATFORM" in
  linux/amd64) CPU="an Intel/AMD (x86-64) CPU" ;;
  linux/arm64) CPU="an ARM CPU" ;;
esac
if [ "$PLATFORM" = "$HERE" ]; then WHERE="this computer"; else WHERE="another computer than this one"; fi
echo "ModelDepot $VERSION, building for $PLATFORM ($WHERE)."
if [ -n "$HERE" ] && [ "$PLATFORM" != "$HERE" ]; then
  echo "This computer has a different CPU type than the image is for, so the build and the self-test run under emulation."
  echo "Expect 5-15 minutes the first time (it looks stuck at 'pip install'; it is not)."
  if [ "$(uname -s)" = "Darwin" ] && [ "$HERE" = "linux/arm64" ]; then
    echo "Faster: Docker Desktop > Settings > General > 'Use Rosetta for x86_64/amd64 emulation on Apple Silicon'."
  fi
fi
FREE_KB="$(df -Pk . | awk 'NR==2{print $4}')"
[ "${FREE_KB:-0}" -gt 3000000 ] || die "less than 3 GB free on this disk; the build and the saved image need room."

say "2/5 Building the image (needs the internet: Docker Hub and PyPI)"
if ! docker build --platform "$PLATFORM" -t modeldepot:latest -t "modeldepot:$VERSION" .; then
  die "the build failed; the lines above say where. Common causes: no internet or a proxy ('could not resolve', 'timeout'); Docker out of memory or disk (Docker Desktop: Settings > Resources, give it 4 GB+); on an Apple chip building for linux/amd64, 'exec format error' or 'qemu: uncaught target signal' = turn on Rosetta (Settings > General) and run this again."
fi

say "3/5 Testing the image: start it and ask it which version it is"
STARTED=1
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
docker rm -f "$NAME" >/dev/null 2>&1; STARTED=""

say "4/5 Saving the image to one file"
mkdir -p dist
OUT="dist/modeldepot-$VERSION.tar.gz"
docker save "modeldepot:$VERSION" modeldepot:latest | gzip > "$OUT" || die "could not write $OUT (disk full?)."
echo "$OUT ($(du -h "$OUT" | cut -f1))"

say "5/5 Done. The image for $PLATFORM is built and tested; it is also saved in $OUT."
if [ "$PLATFORM" = "$HERE" ]; then
  cat <<EOT

To run ModelDepot on THIS computer (in this folder):
    docker compose up -d
  Then open http://localhost:8090 in a browser; the footer (bottom right) shows Version $VERSION.
  The data goes into the folder ./data here. To keep it somewhere else, or to use another port: cp .env.example .env
  and set DATA_DIR / PORT in .env before the command above. If Docker says 'compose' is not a command, type docker-compose (with a dash).
EOT
fi
cat <<EOT

To run it on ANOTHER computer (any computer with Docker and $CPU):
  1. Put these files in one folder on that computer: $OUT and docker-compose.yml (and .env, if you made one from .env.example).
     Any way of copying works: a USB disk, a file share, or scp $OUT docker-compose.yml <user>@<address>:<folder>/
  2. In that folder, on that computer:
       docker load < modeldepot-$VERSION.tar.gz
       docker compose up -d
     If Docker says 'permission denied', put sudo in front of both commands. If it says 'compose' is not a command, type docker-compose (with a dash).
  3. Open http://<address of that computer>:8090 in a browser; the footer shows Version $VERSION.
EOT
