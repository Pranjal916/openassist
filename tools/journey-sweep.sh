#!/usr/bin/env bash
# journey-sweep.sh — remove what a `make journey` run leaves in the Docker engine it ran against, so the next one starts on nothing
# of a lost run's. The journey tears down its own stack and rooms in a `finally`; this is the backstop for a run that was killed,
# timed out or lost its engine. journey-full.yml runs it before the journey and again when the job ends, however it ends.
# It touches the journey's compose project `openassist-journey` (its containers, networks and volumes: `-p openassist-journey` makes
# them `openassist-journey-…` and `openassist-journey_…`) and the rooms listed in JOURNEY_ROOMS_FILE (below), and nothing else. A room is not project-scoped: its name,
# `oa-room-<id>`, carries no project, and its owner label is the id of a broker's journal, which the journey's `down -v` has already
# removed, so on an engine that other brokers share the sweep cannot tell this journey's rooms from theirs and leaves them to the
# journey's own teardown. JOURNEY_SWEEP_ALL_ROOMS=1 says this engine is the journey's alone (an engine no check shares: one journey at a time under
# its lock, no other broker) and adds `oa-room-<id>` and `oa-room-<id>-proxy`, with their networks and anonymous volumes.
# The owner's stack is project `openassist`, whose names match neither. The `roomgate` volume stays: it is a
# cache the engine's rooms share, filled again by whichever broker needs it. Dangling images go and the build cache is cut to
# JOURNEY_BUILD_CACHE_GB (default 20), so a long-lived runner's disk does not fill with layers; a warm cache is what makes the next
# journey fast. Prints `journey-sweep: found <m>, LEFT=<n>` last (m is what it met, so a journey that cleaned up after itself shows 0)
# and exits 0 when n is 0, 1 when something stayed, 2 when the engine cannot be reached (nothing was removed, and that is not
# "nothing left").
set -uo pipefail
PROJECT=openassist-journey   # deploy/journey.py's PROJECT; tests/repo/test_journey_full_workflow.py holds the two together
mine='^openassist-journey[-_]'
# JOURNEY_ROOMS_FILE (journey-full.yml sets it; deploy/journey.py's new_room_id appends each id before the engine is asked) names the
# rooms this journey started, so on an engine the checks share a cut run's rooms still go: exactly `oa-room-<id>`, its `-proxy` and
# its network, for each line that is a 16-hex id. Any other line is ignored.
listed=$( { grep -E '^[0-9a-f]{16}$' "${JOURNEY_ROOMS_FILE:-/dev/null}" 2>/dev/null || :; } | sort -u | paste -sd'|' -)
[ -z "$listed" ] || mine="^(openassist-journey[-_]|oa-room-($listed)(-proxy)?$)"
[ "${JOURNEY_SWEEP_ALL_ROOMS:-}" = 1 ] && mine='^(openassist-journey[-_]|oa-room-)'
docker info >/dev/null 2>&1 || { echo "journey-sweep: cannot reach the Docker engine" >&2; exit 2; }
names() {  # the engine's names of kind $1 (ps -a, network, volume) that are this run's family
  case $1 in ps) docker ps -a --format '{{.Names}}' ;; *) docker "$1" ls --format '{{.Name}}' ;; esac | grep -E "$mine" || :
}
labelled() {  # ids of kind $1 that carry the project's compose label
  case $1 in ps) docker ps -aq --filter "label=com.docker.compose.project=$PROJECT" ;;
    *) docker "$1" ls -q --filter "label=com.docker.compose.project=$PROJECT" ;; esac
}
sweep_kind() {  # $1 ps|network|volume, $2.. the remove command
  local kind=$1; shift
  { names "$kind"; labelled "$kind"; } | sort -u | grep . | xargs -r "$@" >/dev/null 2>&1 || :
}
count() {  # how many objects of this run's family the engine holds now, kinds added up
  local kind total=0
  for kind in ps network volume; do total=$(( total + $({ names "$kind"; labelled "$kind"; } | sort -u | grep -c . || :) )); done
  echo "$total"
}
found=$(count)
sweep_kind ps docker rm -f -v
sweep_kind network docker network rm
sweep_kind volume docker volume rm
docker image prune -f >/dev/null 2>&1 || :
docker builder prune -f --keep-storage "${JOURNEY_BUILD_CACHE_GB:-20}GB" >/dev/null 2>&1 || :
left=$(count)
echo "journey-sweep: found $found, LEFT=$left"
[ "$left" -eq 0 ]
