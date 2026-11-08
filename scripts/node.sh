#!/usr/bin/env sh
# Run a Node/npm command for the frontend inside a container, as the current user.
# Lets contributors work on the frontend without installing Node locally.
#   scripts/node.sh npm install
#   scripts/node.sh npm run build
set -eu
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
IMAGE="${NODE_IMAGE:-node:22-bookworm-slim}"
TTY_FLAGS=""
if [ -t 0 ] && [ -t 1 ]; then TTY_FLAGS="-it"; fi
exec docker run --rm $TTY_FLAGS \
  --user "$(id -u):$(id -g)" \
  -e HOME=/tmp -e npm_config_cache=/tmp/.npm -e npm_config_update_notifier=false -e CI="${CI:-}" \
  -v "$ROOT/frontend:/app" -w /app \
  ${NODE_PORTS:-} \
  "$IMAGE" "$@"
