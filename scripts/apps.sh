#!/bin/sh
set -eu
umask 077
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
die() { echo "$*" >&2; exit 1; }
action=${1:-help}
[ "$action" != help ] || { echo 'Usage: sh scripts/apps.sh init|start|status|logs|setup-values|migrate|upgrade|stop|compose <instance> [args]'; exit 0; }
instance=${2:-}
case $instance in ''|*[!a-z0-9-]*) die 'Invalid instance key.' ;; esac
if [ "$action" = upgrade ]; then
    shift 2
    exec python3 "$root/scripts/powerx-installed-upgrade.py" --instance "$instance" "$@"
fi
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
    migrate)
        shift 2
        if [ "$#" -eq 0 ]; then
            compose run --rm --no-deps init migrate
        else
            case $1 in
                --action=status|--action=plan|-action=status|-action=plan) ;;
                --action=apply|-action=apply) die 'Use apps.sh upgrade INSTANCE apply for an installed upgrade.' ;;
                --action|-action)
                    case ${2:-} in status|plan) ;; *) die 'Use apps.sh upgrade INSTANCE apply for an installed upgrade.' ;; esac ;;
                *) die 'Expected --action=status or --action=plan as the first migration argument.' ;;
            esac
            # Invoke Core directly so the image entrypoint cannot drop the action flags.
            for arg in "$@"; do
                case $arg in apply|--action=apply|-action=apply) die 'Use apps.sh upgrade INSTANCE apply for an installed upgrade.' ;; esac
            done
            compose run --rm --no-deps --pull never --entrypoint /app/database init migrate --config=/etc/powerx/config.yaml "$@"
        fi
        ;;
    status) compose ps ;;
    logs) compose logs --tail 100 backend web-admin ;;
    stop) compose stop backend web-admin postgres redis ;;
    compose) shift 2; compose "$@" ;;
    *) die 'Unknown application action.' ;;
esac
