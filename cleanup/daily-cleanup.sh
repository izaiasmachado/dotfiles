#!/usr/bin/env bash
# Daily disk cleanup, run by launchd (see cleanup/daily-cleanup.plist and
# `make cleanup`). Only removes things that rebuild themselves:
#   - Docker build cache older than 3 days
#   - Docker images not used by any container, created more than 7 days ago
#   - Homebrew downloads and old versions older than 7 days
# Never touches Docker volumes or containers (they can hold databases).
# If OrbStack is not running, the Docker steps are skipped instead of
# starting it.
set -uo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

log() { printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"; }
free_space() { df -h /System/Volumes/Data | awk 'NR==2 {print $4 " free"}'; }

log "start ($(free_space))"

docker_running() {
  command -v docker >/dev/null || return 1
  if command -v orbctl >/dev/null; then
    orbctl status 2>/dev/null | grep -qi '^running' || return 1
  fi
  docker info >/dev/null 2>&1
}

if docker_running; then
  log "docker: pruning build cache older than 72h"
  docker builder prune -af --filter until=72h 2>&1 | tail -1
  log "docker: pruning unused images older than 168h"
  docker image prune -af --filter until=168h 2>&1 | tail -1
else
  log "docker: not running, skipped"
fi

if command -v brew >/dev/null; then
  log "brew: cleanup --prune=7"
  brew cleanup --prune=7 2>&1 | tail -1
fi

log "done ($(free_space))"
