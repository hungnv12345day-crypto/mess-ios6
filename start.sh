#!/bin/bash
set -euo pipefail
: "${APP_USER:?Set APP_USER}"
: "${APP_PASSWORD:?Set a strong APP_PASSWORD}"
: "${VNC_PASSWORD:?Set a separate VNC_PASSWORD}"
export DISPLAY=:99
Xvfb :99 -screen 0 800x600x16 -nolisten tcp >/tmp/xvfb.log 2>&1 &
x11vnc -display :99 -forever -shared -rfbport 5900 -passwd "$VNC_PASSWORD" -localhost >/tmp/x11vnc.log 2>&1 &
websockify --web=/usr/share/novnc 127.0.0.1:6080 127.0.0.1:5900 >/tmp/websockify.log 2>&1 &
chromium --no-sandbox --disable-dev-shm-usage --disable-gpu --renderer-process-limit=1 --blink-settings=imagesEnabled=false --js-flags="--max-old-space-size=160" --disable-background-networking --disable-extensions --no-first-run --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222 --user-data-dir=/app/data/chrome_profile https://messenger.com >/tmp/chromium.log 2>&1 &
gunicorn --bind 127.0.0.1:5000 --workers 1 --threads 4 --timeout 60 app:app >/tmp/gunicorn.log 2>&1 &
exec nginx -g 'daemon off;'
