#!/bin/zsh
# Daily FX job, as launchd runs it.
#
# The job needs Postgres and nothing else. When Postgres is down it asks the
# local runtime to bring up the project's `db` stack (just .pgdata) rather
# than starting Postgres behind the runtime's back, so the runtime window still
# shows what is running. Without the runtime it says so and exits; the job
# itself then posts a "database unavailable" notification.
#
# Arguments are passed through to `python -m app.fx.daily` (e.g. --only-alerts).
set -u

SCRIPT_DIR=${0:A:h}
SERVICE_DIR=${SCRIPT_DIR:h}
REPO_ROOT=${SERVICE_DIR:h:h}
PYTHON="$REPO_ROOT/python-venv/bin/python"

# launchd starts with a bare PATH.
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

echo "== $(date '+%Y-%m-%d %H:%M:%S %Z') fx-daily"

if ! pg_isready -q -h localhost -p 5432; then
  if command -v runtime >/dev/null 2>&1; then
    echo "Postgres is down; starting the db stack"
    runtime stack run db --project StockViewer || echo "runtime could not start the db stack"
  else
    echo "Postgres is down and the runtime CLI is not installed"
  fi
fi

cd "$SERVICE_DIR" || exit 1
exec "$PYTHON" -m app.fx.daily "$@"
