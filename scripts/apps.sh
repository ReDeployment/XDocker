#!/bin/sh
set -eu
umask 077
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
cd "$root"
die() { echo "$*" >&2; exit 1; }
action=${1:-help}
instance=${2:-}
# A migrated standalone deployment must never fall through to legacy init/up.
case "$root" in
    */data/standalone/powerx)
        if [ "$action" = help ]; then
            echo 'Usage: sh scripts/apps.sh start|status|logs|stop default'
            echo '       sh scripts/apps.sh compose default config --quiet|--images|--format json'
            exit 0
        fi
        [ "$instance" = default ] || die 'This deployment requires instances/default.'
        exec python3 -IB "$root/scripts/powerx_standalone.py" "$@"
        ;;
esac
[ "$action" != help ] || { echo 'Usage: sh scripts/apps.sh init|start|status|logs|setup-values|migrate|stop|compose <instance> [args]'; exit 0; }
case $instance in ''|*[!a-z0-9-]*) die 'Invalid instance key.' ;; esac
directory="$root/instances/$instance"
if [ "$action" = init ]; then
    mkdir -p "$directory" "$root/data/instances/$instance"
    chmod 755 "$root/instances" "$directory"
    chmod 700 "$root/data/instances/$instance"
    if [ ! -f "$directory/.env" ]; then
        if [ -f "$directory/.env.example" ]; then cp "$directory/.env.example" "$directory/.env";
        else
            sed "s/COMPOSE_PROJECT_NAME=powerx-dev/COMPOSE_PROJECT_NAME=$instance/" apps/powerx/.env.example > "$directory/.env"
        fi
    fi
    if [ ! -f "$directory/instance.json" ]; then
        printf '{"app":"powerx","project":"%s","enabled":true}\n' "$instance" > "$directory/instance.json"
        chmod 644 "$directory/instance.json"
    fi
    echo "Edit instances/$instance/.env. This command does not initialize a database."
    exit 0
fi
[ -f "$directory/.env" ] && [ -f "$directory/instance.json" ] || die 'Run apps.sh init first.'
# Import only the two shared integer limits. Other root settings belong to hosting.
if [ -f "$root/.env" ]; then
    root_limit() {
        awk -v key="$1" '
            { sub(/^[[:space:]]*(export[[:space:]]+)?/, "") }
            index($0, key "=") == 1 {
                value = substr($0, length(key) + 2)
                sub(/[[:space:]]*#.*$/, "", value)
                gsub(/^[[:space:]\"\047]+|[[:space:]\"\047]+$/, "", value)
            }
            END { print value }
        ' "$root/.env"
    }
    export XDOCKER_LOG_MAX_SIZE="${XDOCKER_LOG_MAX_SIZE:-$(root_limit XDOCKER_LOG_MAX_SIZE)}"
    export XDOCKER_LOG_MAX_FILE="${XDOCKER_LOG_MAX_FILE:-$(root_limit XDOCKER_LOG_MAX_FILE)}"
fi
set -a
. "$directory/.env"
set +a
[ "${COMPOSE_PROJECT_NAME:-}" = "$instance" ] || die 'COMPOSE_PROJECT_NAME must match the instance directory.'
for image in "${POWERX_BACKEND_IMAGE:-}" "${POWERX_WEB_IMAGE:-}"; do
    case $image in ''|*REPLACE_WITH*) die 'Select published application images first.' ;; esac
done
export POWERX_DATA_DIR="$root/data/instances/$instance"
compose() { docker compose -p "$instance" --project-directory "$directory" --env-file "$directory/.env" -f "$root/apps/powerx/compose.yml" "$@"; }
case $action in
    start)
        compose run --rm --no-deps init init
        compose up -d --wait --wait-timeout 180 postgres redis
        compose up -d --wait --wait-timeout 300 backend web-admin
        ;;
    credentials) compose run --rm --no-deps init credentials ;;
    setup-values) compose run --rm --no-deps init setup-values ;;
    migrate) compose run --rm --no-deps init migrate ;;
    status) compose ps ;;
    logs) compose logs --tail 100 backend web-admin ;;
    stop) compose stop backend web-admin postgres redis ;;
    compose) shift 2; compose "$@" ;;
    *) die 'Unknown application action.' ;;
esac
