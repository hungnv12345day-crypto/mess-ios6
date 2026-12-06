#!/bin/sh
set -eu
PORT="${PORT:-8000}"
exec gunicorn app:app --bind "0.0.0.0:${PORT}" --workers 1 --threads 4 --timeout 45 --access-logfile - --error-logfile -
