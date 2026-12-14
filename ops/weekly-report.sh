#!/bin/sh
# Run from cron as the Stocbay service user, not root.
set -eu
umask 077
APP_DIR=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
# reports.py loads the same protected project .env as the web app.
exec python3 "$APP_DIR/reports.py" "$@"
