#!/usr/bin/env bash
# install.sh: from a machine with Docker to a running OpenAssist, and safe to run again.
#
#   ./install.sh                     inside a checkout: install from it
#   OPENASSIST_REPO_URL=<git url> bash install.sh
#                                    anywhere else: clone into ./openassist (OPENASSIST_DIR) first
#   ./install.sh doctor              check a running install (deploy/doctor.py)
#   ./install.sh update [--now]      move a running install to the newest commit, or put it back as it was
#                                    (waits up to 10 minutes for running turns; --now does not wait)
#
# Checks Docker and Compose v2, memory, disk and port 8080; mints the services' bearers
# (deploy/mint-secrets.sh) under ~/.openassist (OPENASSIST_HOME); builds the images from source;
# writes the host's address for the vault's proxy into .env; brings the stack up and waits for it.
# Every step keeps what a previous run made: the bearers, the vault and its key are never replaced.
#
# Runs under the bash macOS ships (3.2), so no associative arrays and no `mapfile`. A second stack on
# one machine is COMPOSE_PROJECT_NAME=<name> ./install.sh; it still needs port 8080 free.
set -euo pipefail

PORT=8080                 # the console's published port, a literal in docker-compose.yml
MEM_FAIL_GIB=4            # deploy/doctor.py holds the same floors
MEM_WARN_GIB=6
DISK_FAIL_GIB=4           # a cold build peaked at 2.4 GB of Docker's disk; the rest is room to run
DISK_WARN_GIB=10
COMPOSE_MIN_MINOR=20      # Compose 2.20 or later

say()  { printf '  %-5s %s\n' "$1" "$2"; }
# Both to stderr: `find_checkout` runs inside `$(...)`, and a message on stdout would be swallowed there.
die()  { { say FAIL "$1"; [ -z "${2:-}" ] || printf '        fix: %s\n' "$2"; } >&2; exit 1; }
warn() { { say WARN "$1"; [ -z "${2:-}" ] || printf '        fix: %s\n' "$2"; } >&2; }
is_mac() { [ "$(uname -s)" = Darwin ]; }
as_gib() { awk -v b="$1" 'BEGIN { printf "%.1f", b / 1073741824 }'; }

# ---------------------------------------------------------------- where the checkout is
is_checkout() { [ -f "$1/docker-compose.yml" ] && [ -f "$1/deploy/mint-secrets.sh" ]; }

find_checkout() {
  local here=""
  # Piped into bash (`curl ... | bash`) there is no script file, so BASH_SOURCE names no checkout.
  if [ -n "${BASH_SOURCE[0]:-}" ] && [ -f "${BASH_SOURCE[0]}" ]; then
    here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  fi
  if [ -n "$here" ] && is_checkout "$here"; then echo "$here"; return 0; fi
  if is_checkout "$PWD"; then echo "$PWD"; return 0; fi
  local dir="${OPENASSIST_DIR:-$PWD/openassist}"
  if is_checkout "$dir"; then echo "$dir"; return 0; fi
  if [ -e "$dir" ]; then
    die "$dir exists and is not an OpenAssist checkout" "set OPENASSIST_DIR to an empty or absent directory"
  fi
  [ -n "${OPENASSIST_REPO_URL:-}" ] || die "not inside an OpenAssist checkout, and no repository to clone" \
    "clone the repository and run ./install.sh inside it, or set OPENASSIST_REPO_URL=<its git url>"
  command -v git >/dev/null 2>&1 || die "git is not installed" "install git, then run this again"
  git clone --depth 1 "$OPENASSIST_REPO_URL" "$dir" >&2 || die "git clone $OPENASSIST_REPO_URL failed" "check the url and your network"
  echo "$dir"
}

# ---------------------------------------------------------------- the checks
check_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    if is_mac; then die "Docker is not installed" "install Docker Desktop (docker.com) or OrbStack (orbstack.dev)"; fi
    die "Docker is not installed" "install Docker Engine: https://docs.docker.com/engine/install/"
  fi
  local err
  if ! err="$(docker info --format '{{.ServerVersion}}' 2>&1)"; then
    if is_mac; then die "Docker is not running" "start Docker Desktop or OrbStack, wait until it says running, then run this again"; fi
    case "$err" in
      *"permission denied"*) die "this user cannot reach Docker" "sudo usermod -aG docker \$USER, then log out and in again" ;;
      *) die "Docker is not running" "sudo systemctl start docker" ;;
    esac
  fi
  say OK "Docker engine $err"
  local compose
  if ! compose="$(docker compose version --short 2>/dev/null)"; then
    die "Docker Compose v2 is missing (\`docker compose\`; the old docker-compose v1 is not enough)" \
      "install the Compose plugin: https://docs.docker.com/compose/install/linux/"
  fi
  compose="${compose#v}"
  local major minor
  major="${compose%%.*}"; minor="${compose#*.}"; minor="${minor%%.*}"
  if [ "${major:-0}" -lt 2 ] || { [ "$major" -eq 2 ] && [ "${minor:-0}" -lt "$COMPOSE_MIN_MINOR" ]; }; then
    die "Docker Compose $compose is too old" "upgrade Docker or its Compose plugin to 2.$COMPOSE_MIN_MINOR or later"
  fi
  say OK "Docker Compose $compose"
}

check_memory() {
  local bytes where gib=$((1024 * 1024 * 1024))
  bytes="$(docker info --format '{{.MemTotal}}')"
  if is_mac; then where="Docker Desktop: Settings > Resources > Memory; OrbStack: Settings > System > Memory limit"
  else where="close other programs or add memory to this machine"; fi
  # Nine tenths of the floor: a VM given 8 GiB reports about 7.7 to the containers.
  if [ "$bytes" -lt $((MEM_FAIL_GIB * gib * 9 / 10)) ]; then
    die "Docker has $(as_gib "$bytes") GiB of memory; OpenAssist needs ${MEM_FAIL_GIB}" "give Docker ${MEM_WARN_GIB} GiB ($where)"
  fi
  if [ "$bytes" -lt $((MEM_WARN_GIB * gib * 9 / 10)) ]; then
    warn "Docker has $(as_gib "$bytes") GiB of memory; ${MEM_WARN_GIB} is comfortable" "$where"
  else
    say OK "Docker has $(as_gib "$bytes") GiB of memory"
  fi
}

check_disk() {
  # Docker's own disk where it is on this machine (Engine); on a Mac the VM's disk image grows on the home disk.
  local where free_kb
  where="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
  if is_mac || [ ! -d "$where" ]; then where="$HOME"; fi
  free_kb="$(df -Pk "$where" | awk 'NR==2 {print $4}')"
  local gib=$((free_kb / 1024 / 1024))
  if [ "$gib" -lt "$DISK_FAIL_GIB" ]; then
    die "${gib} GiB free on the disk holding $where; the build needs ${DISK_FAIL_GIB}" \
      "free some space (docker system prune removes unused images; never add --volumes)"
  fi
  if [ "$gib" -lt "$DISK_WARN_GIB" ]; then
    warn "${gib} GiB free on the disk holding $where" "docker system prune (never add --volumes)"
  else
    say OK "${gib} GiB free on the disk holding $where"
  fi
}

port_in_use() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

check_port() {
  if [ -n "$(docker compose ps --status running -q console 2>/dev/null)" ]; then
    say OK "port $PORT is this install's console, already running"
  elif port_in_use "$PORT"; then
    die "port $PORT is in use by another program" \
      "stop it (lsof -nP -iTCP:$PORT -sTCP:LISTEN names it), then run this again"
  else
    say OK "port $PORT is free"
  fi
}

# ---------------------------------------------------------------- the steps
# `OPENASSIST_HOME` belongs in `.env`, where compose and every later run read it. Exported to
# mint-secrets.sh it would count as a one-off choice, and the exec public key would never be written.
settle_home() {
  local env_file="$1/.env" have=""
  [ -n "${OPENASSIST_HOME:-}" ] || return 0
  [ -f "$env_file" ] && have="$(grep -m1 '^OPENASSIST_HOME=' "$env_file" | cut -d= -f2- || true)"
  if [ -z "$have" ]; then
    append_line "OPENASSIST_HOME=$OPENASSIST_HOME" "$env_file"
    say OK "OPENASSIST_HOME=$OPENASSIST_HOME written to .env"
  elif [ "$have" != "$OPENASSIST_HOME" ]; then
    die "this checkout already keeps its state in $have, not $OPENASSIST_HOME" \
      "unset OPENASSIST_HOME, or edit .env if you mean to move the install"
  fi
  unset OPENASSIST_HOME
}

# 0 minted; 1 every file written but no exec public key yet (mint-secrets.sh exits 3: no uv and no image);
# anything else stops the install.
# The first attempt (`first`) runs before the build: on exit 3 its FAILED lines are expected, so they become one note.
mint() {
  local out rc=0
  out="$(env -u OPENASSIST_HOME bash deploy/mint-secrets.sh 2>&1)" || rc=$?
  if [ "$rc" -eq 3 ] && [ "${1:-}" = first ]; then
    out="$(printf '%s\n' "$out" | grep -v FAILED || true)"
    out="$out
note     no uv here: the image derives the runner's key after the build"
  fi
  printf '%s\n' "$out" | sed 's/^ */        /'
  [ "$rc" -eq 0 ] && return 0
  [ "$rc" -eq 3 ] && return 1
  die "minting the services' bearers failed (exit $rc)"
}

# NO LINE WITHOUT uv: the install does not need it (the image derives the runner's key, and the README names uv only for checking a plugin
# you wrote), so a missing uv is not a warning, and a warning printed on every run is one a newcomer learns to skip.
check_uv() {
  if command -v uv >/dev/null 2>&1; then
    say OK "uv $(uv --version 2>/dev/null | awk '{print $2}')"
  fi
}

# What `host.docker.internal` means inside a container on THIS engine: 192.168.65.254 on Docker
# Desktop, 172.17.0.1 on Docker Engine, 0.250.250.254 on OrbStack. The vault's proxy maps the name
# to it and allows that one address (docker-compose.yml, `smokescreen`). A value already in `.env`
# is kept: it was set by hand.
settle_host_ip() {
  local env_file="$1/.env" have ip
  have="$(grep -m1 '^OPENASSIST_MACHINE_HOST_IP=' "$env_file" 2>/dev/null | cut -d= -f2- || true)"
  ip="$(docker run --rm --pull never --network none --add-host host.docker.internal:host-gateway \
        openassist:local python -c "import socket; print(socket.gethostbyname('host.docker.internal'))" 2>/dev/null \
        | tail -n 1 || true)"
  # Only an IPv4 address goes into `.env` (deploy/doctor.py reads the engine's answer the same way).
  printf '%s' "$ip" | grep -Eq '^[0-9]{1,3}(\.[0-9]{1,3}){3}$' || ip=""
  if [ -n "$have" ]; then
    if [ -n "$ip" ] && [ "$ip" != "$have" ]; then
      warn "keeping OPENASSIST_MACHINE_HOST_IP=$have from .env; this engine's host is $ip" \
        "delete that line from .env and run this again if Ollama on this machine is refused"
    else
      say OK "the host's address for local models: $have"
    fi
  elif [ -n "$ip" ]; then
    append_line "OPENASSIST_MACHINE_HOST_IP=$ip" "$env_file"
    say OK "the host's address for local models: $ip (written to .env)"
  else
    warn "could not ask the engine for the host's address; local models assume Docker Desktop's" \
      "set OPENASSIST_MACHINE_HOST_IP in .env to what host.docker.internal resolves to in a container"
  fi
}

# Appends one line to a file, first ending its last line when a hand edit left it open: else the two join into one (`LAST=1NAME=…`), and
# the next run, finding no `NAME=` line, appends again. `deploy/mint-secrets.sh` has the same helper: it runs on its own, and this file may
# run piped into bash before any checkout exists to share one from.
append_line() {
  if [ -s "$2" ] && [ -n "$(tail -c 1 "$2")" ]; then printf '\n' >> "$2"; fi
  printf '%s\n' "$1" >> "$2"
}

# Removes every `$2=` line from the file `$1`, or leaves it byte for byte as it was and says so (status 1). The new file is written beside
# the old one as a copy of it (`cp -p`, so a 0600 `.env` stays 0600) and renamed over it only when grep finished: its exit 1 (no line left)
# is success, anything else (a full disk, an unreadable file) is not, and neither is an empty result from a file that had other lines.
drop_env_line() {
  local file="$1" name="$2" tmp="$1.tmp.$$" rc=0
  if cp -p "$file" "$tmp" 2>/dev/null; then
    grep -v "^$name=" "$file" > "$tmp" 2>/dev/null || rc=$?
  else
    rc=2
  fi
  if [ "$rc" -le 1 ] && { [ "$rc" -eq 1 ] || [ -s "$tmp" ]; } && mv "$tmp" "$file"; then
    return 0
  fi
  rm -f "$tmp"
  warn "could not rewrite $file to drop $name; it was left as it was" "remove the $name line from it by hand"
  return 1
}

# Whether `docker` here talks to an engine on another machine: a DOCKER_HOST that is not a socket, or else a context picked with
# `docker context use` (or DOCKER_CONTEXT) whose endpoint is not one. DOCKER_HOST outranks the context, as it does for docker itself. A context
# that cannot be read is the local engine: the default context is this machine's socket.
remote_engine() {
  local host="${DOCKER_HOST:-}"
  [ -n "$host" ] || host="$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null || true)"
  case "$host" in ""|unix://*) return 1 ;; *) return 0 ;; esac
}

# The Docker bridge's gateway, kept in `.env` as OPENASSIST_OLLAMA_BIND_IP ONLY WHEN it is the host address above: then it is where Ollama on
# this machine must listen, and the console names it in that fix (core/inference/ollama_reach.py). Docker Engine on this machine only: on a
# Mac, Docker Desktop or a remote engine the line is removed, so no other address reaches the sentence. Rewritten each run, since it is derived.
settle_bridge_ip() {
  local env_file="$1/.env" host="" gateways="" have want=""
  have="$(grep -m1 '^OPENASSIST_OLLAMA_BIND_IP=' "$env_file" 2>/dev/null | cut -d= -f2- || true)"
  if ! is_mac && ! remote_engine \
     && ! docker info --format '{{.OperatingSystem}}' 2>/dev/null | grep -q "Docker Desktop"; then
    host="$(grep -m1 '^OPENASSIST_MACHINE_HOST_IP=' "$env_file" 2>/dev/null | cut -d= -f2- || true)"
    gateways="$(docker network inspect bridge --format '{{range .IPAM.Config}}{{.Gateway}} {{end}}' 2>/dev/null || true)"
    case " $gateways " in *" $host "*) [ -z "$host" ] || want="$host" ;; esac
  fi
  [ "$want" = "$have" ] && return 0
  if [ -n "$have" ]; then
    drop_env_line "$env_file" OPENASSIST_OLLAMA_BIND_IP || return 0
  fi
  if [ -n "$want" ]; then
    append_line "OPENASSIST_OLLAMA_BIND_IP=$want" "$env_file"
    say OK "the Docker bridge, where Ollama on this machine listens: $want (written to .env)"
  fi
}

# The rooms broker reaches the engine through its socket, which Docker Engine gives to the `docker` group: the broker's container user joins
# that group by number (`OPENASSIST_DOCKER_GID`, docker-compose.yml `rooms`). Without it the stack comes up and the console cannot reach rooms.
# Docker Desktop and OrbStack give a container the socket as root's, which the compose file's default (0) already covers, so nothing is
# written there. A value already in `.env` is kept. `$2` is the socket, for tests/deploy/test_install_script.py.
settle_docker_gid() {
  local env_file="$1/.env" sock="${2:-/var/run/docker.sock}" have gid
  is_mac && return 0
  if remote_engine; then
    say OK "docker talks to a remote engine (DOCKER_HOST or docker context use), so this machine's socket group is not written to .env"
    return 0
  fi
  case "$(docker info --format '{{.OperatingSystem}}' 2>/dev/null || true)" in *"Docker Desktop"*) return 0 ;; esac
  [ -e "$sock" ] || return 0
  have="$(grep -m1 '^OPENASSIST_DOCKER_GID=' "$env_file" 2>/dev/null | cut -d= -f2- | tr -d "\"'" || true)"
  gid="$(stat -c %g "$sock" 2>/dev/null || true)"
  printf '%s' "$gid" | grep -Eq '^[0-9]+$' || gid=""
  if [ -n "$have" ]; then
    if [ -n "$gid" ] && [ "$gid" != "$have" ]; then
      warn "keeping OPENASSIST_DOCKER_GID=$have from .env; the Docker socket's group is $gid" \
        "delete that line from .env and run this again if plugins cannot start"
    else
      say OK "the Docker socket's group for plugins: $have"
    fi
  elif [ -n "$gid" ]; then
    append_line "OPENASSIST_DOCKER_GID=$gid" "$env_file"
    say OK "the Docker socket's group for plugins: $gid (written to .env)"
  else
    warn "could not read the Docker socket's group; plugins will not start" \
      "echo \"OPENASSIST_DOCKER_GID=\$(stat -c %g $sock)\" >> .env, then run this again"
  fi
}

# ONE SERVICE PER IMAGE. Compose labels an image with the service that built it, so eight services building openassist:local race for
# the tag and an unchanged tree gets a new image id, which restarts every container on a rerun. For the same reason, no provenance
# attestation: it carries the build's time. tests/deploy/test_install_script.py holds that these three cover every image the compose file
# builds. `$1` may be `OPENASSIST_EXEC_PUBLIC_KEY=`: before the key is derived, compose warns for every service that names it, and the build uses none.
build_images() {
  # shellcheck disable=SC2086  # $1 is one optional NAME= word or nothing: quoted, an empty one would be a bad env argument
  env ${1:-} BUILDX_NO_DEFAULT_ATTESTATIONS=1 docker compose build console sentinel smokescreen || return 1
}

# ---------------------------------------------------------------- update
# `./install.sh update [--now]`, in this order (docs/specs/basics-1.md, A): record the commit and tag the running images
# `:previous`; pull and build while the stack serves; wait until no turn or task runs, at most UPDATE_IDLE_MAX_S, then go on anyway
# (`--now` does not wait: the rows it reads are the agent's, so a compromised agent can delay an update, never stop it); stop the agent
# (its drain: running turns finish or stop with a sentence), then the rest; copy the state database with SQLite's backup call into its own
# volume (`openassist update copy`, 0600, `core/db/update.py`); start and wait for health. A failure after the stop puts back the
# commit, the images and the database copy, carries every approval spent since the copy forward, starts again and names the step that
# failed. Rollback reaches back one update. tests/deploy/test_install_update.py drives it with fake `docker` and `git`.

#: Decision A2 (b): how long an update waits for running turns and tasks before it goes on anyway, and how often it asks.
UPDATE_IDLE_MAX_S=600
UPDATE_IDLE_EVERY_S=10
#: The images the build makes, kept as `:previous` for a rollback.
UPDATE_IMAGES="openassist openassist-gateway openassist-smokescreen"
# THE VOLUMES A ROLLBACK KNOWS. A new version's start may write only UPDATE_WRITES: `state` (the copy puts it back), `policy` (additive,
# kept), `audit` and the rooms broker's journal `roomslog` (append-only, kept). UPDATE_LEAVES are not migrated by a start and are left as
# they are; UPDATE_DERIVED are sockets and a derived host list, made again at every start. An update whose new compose file names a volume
# in none of the three is refused before anything stops (tests/deploy/test_install_update.py holds the lists to docker-compose.yml).
UPDATE_WRITES="state policy audit roomslog"
UPDATE_LEAVES="memory secrets memwrite anchor fileindex skills documents"
UPDATE_DERIVED="runner hops proxylist"
UPDATE_FROM=""

# Tags every image in UPDATE_IMAGES `:$1` as `:$2`; an image with no `:$1` is skipped.
update_retag() {
  local image
  for image in $UPDATE_IMAGES; do
    docker image inspect "$image:$1" >/dev/null 2>&1 || continue
    docker tag "$image:$1" "$image:$2" || return 1
  done
}

# Prints the first volume of this checkout's compose file that no update list names, and fails; quiet and 0 when every one is known.
update_unknown_volume() {
  local volumes v
  volumes="$(docker compose config --volumes)" || { echo "(the compose file could not be read)"; return 1; }
  for v in $volumes; do
    case " $UPDATE_WRITES $UPDATE_LEAVES $UPDATE_DERIVED " in *" $v "*) ;; *) echo "$v"; return 1 ;; esac
  done
}

update_wait_for_idle() {
  local waited=0 going
  while :; do
    going="$(docker compose exec -T console python -m core.cli update busy 2>/dev/null | tail -n 1 || true)"
    case "$going" in
      ""|*[!0-9]*) say NOTE "could not ask the console what is running; going on"; return 0 ;;
    esac
    if [ "$going" -eq 0 ]; then say OK "nothing is running"; return 0; fi
    if [ "$waited" -ge "$UPDATE_IDLE_MAX_S" ]; then
      warn "$going turn(s) or task(s) still running after $((UPDATE_IDLE_MAX_S / 60)) minutes; updating anyway" \
        "the agent finishes or stops each one cleanly, and every one stopped says so in its chat"
      return 0
    fi
    [ "$waited" -gt 0 ] || say WAIT "$going turn(s) or task(s) running; waiting up to $((UPDATE_IDLE_MAX_S / 60)) minutes (--now does not wait)"
    sleep "$UPDATE_IDLE_EVERY_S"
    waited=$((waited + UPDATE_IDLE_EVERY_S))
  done
}

# Puts back the commit, the images and (given its sha256) the database copy, carries spent approvals forward, starts the old version, and
# exits naming the step that failed.
update_back() {
  local step="$1" digest="${2:-}" carried
  warn "the update failed at: $step; rolling back to ${UPDATE_FROM:0:12}"
  docker compose stop || true
  git reset -q --keep "$UPDATE_FROM" || warn "could not put the checkout back at $UPDATE_FROM" "git reset --keep $UPDATE_FROM"
  update_retag previous local || warn "could not put the :previous images back as :local" "docker tag openassist:previous openassist:local (and the gateway and smokescreen images)"
  if [ -n "$digest" ]; then
    carried="$(docker compose run --rm --no-deps -T console python -m core.cli update restore --sha256 "$digest" | tail -n 1)" \
      || die "the database copy could not be put back, so the stack is left stopped" \
        "the copy is update/before-update.db in the state volume; docker compose logs shows why the restore refused"
    say OK "the database is back as it was before the update; ${carried:-0} approval(s) spent since were kept spent"
  fi
  # The failed version's logs, before the old version's `up` recreates its containers and drops them.
  bash deploy/keep-logs.sh "${COMPOSE_PROJECT_NAME:-openassist}" || true
  docker compose up -d --remove-orphans --wait --wait-timeout 600 \
    || die "rolled back, but the old version did not come up healthy either" "docker compose ps; then docker compose logs --tail 50 <the unhealthy one>"
  die "the update failed at: $step. Rolled back to ${UPDATE_FROM:0:12}: its commit, its images and its database" \
    "the failed version's logs are in ~/.openassist/logs/<project>/last (deploy/keep-logs.sh)"
}

update() {
  local now=0 arg new digest stranger
  for arg in "$@"; do
    case "$arg" in
      --now) now=1 ;;
      *) die "unknown argument to update: $arg" "./install.sh update, or ./install.sh update --now" ;;
    esac
  done
  echo "OpenAssist update"
  check_docker
  local repo
  repo="$(find_checkout)"
  cd "$repo"
  command -v git >/dev/null 2>&1 || die "git is not installed" "install git, then run this again"
  UPDATE_FROM="$(git rev-parse HEAD 2>/dev/null)" || die "this checkout is not a git repository, so there is no commit to update from" \
    "update by hand: replace the checkout, then ./install.sh"
  say OK "running ${UPDATE_FROM:0:12}"
  update_retag local previous || die "could not tag the running images :previous; nothing was changed" "./install.sh doctor checks Docker itself"
  say OK "the running images are kept as :previous"

  echo "  fetching and building the new version (the stack keeps serving)"
  git pull --ff-only || die "git pull --ff-only failed; nothing was changed" "commit or put aside local changes, then run this again"
  new="$(git rev-parse HEAD)"
  if [ "$new" = "$UPDATE_FROM" ]; then say OK "already at the newest commit"; return 0; fi
  if ! stranger="$(update_unknown_volume)"; then
    git reset -q --keep "$UPDATE_FROM"
    die "the new version names a volume this update cannot roll back: $stranger; nothing was changed" \
      "read the release notes, then update by hand: git pull, then ./install.sh"
  fi
  mint first >/dev/null || true
  if ! build_images; then
    git reset -q --keep "$UPDATE_FROM"
    update_retag previous local || true
    die "the build failed; the checkout and the images are back at ${UPDATE_FROM:0:12}, which never stopped" "read the lines above"
  fi
  say OK "built ${new:0:12}"

  if [ "$now" -eq 1 ]; then say OK "--now: not waiting for running turns"; else update_wait_for_idle; fi
  echo "  stopping: the agent first (it lets running turns finish, up to a minute, and stops the rest with a sentence)"
  docker compose stop agent || true
  docker compose stop || true
  echo "  copying the database (SQLite's backup, mode 0600, inside its own volume)"
  digest="$(docker compose run --rm --no-deps -T console python -m core.cli update copy | tail -n 1)" || update_back "copying the database"
  printf '%s' "$digest" | grep -Eq '^[0-9a-f]{64}$' || update_back "copying the database"
  echo "  starting ${new:0:12} (it migrates the database; waits for every service to report healthy)"
  bash deploy/keep-logs.sh "${COMPOSE_PROJECT_NAME:-openassist}" || true
  docker compose up -d --remove-orphans --wait --wait-timeout 600 || update_back "starting the new version" "$digest"
  say OK "updated ${UPDATE_FROM:0:12} -> ${new:0:12}; ./install.sh doctor checks it"
}

main() {
  if [ "${1:-}" = update ]; then
    shift
    update "$@"
    return
  fi
  if [ "${1:-}" = doctor ]; then
    shift
    local repo
    repo="$(find_checkout)"
    cd "$repo"
    command -v python3 >/dev/null 2>&1 || die "python3 is needed for the doctor" "install python3"
    exec python3 deploy/doctor.py "$@"
  fi
  case "${1:-}" in
    "") ;;
    -h|--help) sed -n '2,17p' "${BASH_SOURCE[0]:-/dev/null}" 2>/dev/null || true; exit 0 ;;
    *) die "unknown argument: $1" "./install.sh, ./install.sh doctor or ./install.sh update" ;;
  esac

  echo "OpenAssist install"
  echo "  checking this machine"
  check_docker
  check_memory
  check_disk
  check_uv

  local repo
  repo="$(find_checkout)"
  cd "$repo"
  say OK "checkout: $repo"
  check_port

  echo "  minting the services' bearers (kept if they exist)"
  settle_home "$repo"
  local minted=1
  mint first || minted=0

  echo "  building the images from source (the first build takes a few minutes)"
  local t0=$SECONDS
  local quiet=""
  [ "$minted" -eq 1 ] || quiet="OPENASSIST_EXEC_PUBLIC_KEY="
  build_images $quiet || die "the build failed" "read the lines above; ./install.sh doctor checks Docker itself"
  say OK "built in $((SECONDS - t0)) s"

  # Without uv on this machine the first mint could not derive the exec public key; the image can now.
  if [ "$minted" -eq 0 ]; then
    mint || die "could not derive OPENASSIST_EXEC_PUBLIC_KEY" "install uv (https://docs.astral.sh/uv/) and run this again"
  fi
  settle_host_ip "$repo"
  settle_bridge_ip "$repo"
  settle_docker_gid "$repo"

  echo "  starting (waits for every service to report healthy)"
  bash deploy/keep-logs.sh "${COMPOSE_PROJECT_NAME:-openassist}"
  # --remove-orphans: an upgrade takes away the containers of services this compose file no longer has (a removed service's container crash-looped
  # on after one). It removes containers of this project only, never a volume or an image (tests/deploy/test_remove_orphans.py).
  docker compose up -d --remove-orphans --wait --wait-timeout 600 \
    || die "the stack did not come up healthy" "docker compose ps; then docker compose logs --tail 50 <the unhealthy one>"

  echo "  checking the result"
  if command -v python3 >/dev/null 2>&1; then
    python3 deploy/doctor.py || true
  else
    warn "python3 is missing, so the doctor did not run" "install python3, then: ./install.sh doctor"
  fi

  cat <<EOF

OpenAssist is running at http://127.0.0.1:$PORT

  1. Open that address. The first screen makes your account (username and password) and signs you in;
     only the first account can be made that way.
  2. Settings (the last item on the left) > add a model: paste a provider key, or pick Ollama on
     this machine (no key).

  Check it any time:  ./install.sh doctor
  Stop it:            docker compose down      (never add -v: it deletes the vault and its only key)
EOF
}

# Sourced (tests/deploy/test_install_script.py), it only defines the steps; run or piped into bash, it installs.
if [ -z "${BASH_SOURCE[0]:-}" ] || [ "${BASH_SOURCE[0]}" = "$0" ]; then
  main "$@"
fi
