#!/bin/sh
# Run from cron as the Stockroom service user, not root.
set -eu
umask 077
APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CONFIG=${STOCKROOM_REPORT_ENV:-/etc/stockroom/report.env}
if [ ! -r "$CONFIG" ]; then
  printf '%s\n' 'Weekly report: configuration file is unreadable.' >&2
  exit 1
fi
# Root/operator-owned shell assignments only; never source tenant input.
set -a
. "$CONFIG"
set +a
exec "${STOCKROOM_PYTHON:-python3}" "$APP_DIR/reports.py" "$@"
