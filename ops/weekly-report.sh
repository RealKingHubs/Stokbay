#!/bin/sh
# Run from cron as the Stocbay service user, not root.
set -eu
umask 077
APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CONFIG=${STOCBAY_REPORT_ENV:-${STOCKROOM_REPORT_ENV:-/etc/stocbay/report.env}}
if [ ! -r "$CONFIG" ]; then
  printf '%s\n' 'Weekly report: configuration file is unreadable.' >&2
  exit 1
fi
# Root/operator-owned shell assignments only; never source tenant input.
set -a
. "$CONFIG"
set +a
exec "${STOCBAY_PYTHON:-${STOCKROOM_PYTHON:-python3}}" "$APP_DIR/reports.py" "$@"
