# Messenger iOS 6 bridge via Beeper Matrix (lightweight, experimental)

This container contains only Python 3.10 slim, Flask, Requests, Pillow, and Gunicorn. Chromium, Xvfb, VNC, noVNC, websockify, and Playwright are removed. It uses one Gunicorn worker and reads Matrix/Telegram credentials from environment variables. It keeps the existing 320px iOS 6-style web UI and 114x114 icon / 640x960 splash.

## Beeper connection

The Matrix homeserver default is `https://matrix.beeper.com`; `https://beeper.com` is the marketing site, not the Matrix Client-Server API base. The official Beeper Desktop API is a separate local API that runs on the PC (default localhost:23373) and is not remotely reachable by a Render service unless you deliberately expose it. See [Beeper Desktop API limits](https://help.beeper.com/en_US/desktop/beeper-desktop-api-build-with-your-messages-locally) and [Matrix Client-Server API](https://spec.matrix.org/latest/client-server-api/).

Set `BEEPER_ACCESS_TOKEN` as a Render Secret; do not commit it, put it in `.env`, or paste it into chat. A Beeper Desktop API token is not necessarily a Matrix homeserver token. The access token must be accepted by `matrix.beeper.com` for the Matrix endpoints used here. The app will return `M_UNKNOWN_TOKEN` / `MISSING_CONFIG` errors if it is not. The local `%APPDATA%\BeeperTexts` profile contains account databases; this project does not read or export their credentials.

Set `MATRIX_USER_ID` if you want outbound-vs-inbound detection to be exact. The app can also obtain it from Matrix `/account/whoami`. `BEEPER_NETWORK_FILTER` defaults to `facebook`; rooms lacking bridge metadata are kept visible to avoid hiding valid chats.

## APIs

- `GET /api/chats`: joined rooms with Matrix name/avatar, latest visible event, unread count, and bridge-network filter.
- `GET /api/messages?chat_id=!room:server`: recent timeline history.
- `POST /api/send`: sends `m.room.message` with `m.text`.
- `POST /api/send_image`: uploads Matrix media then sends an `m.image` event.
- `GET /proxy_image?url=mxc://server/media_id`: authenticated Matrix media download, Pillow conversion to JPEG capped at 640px.
- Optional Telegram polling checks Matrix sync every five seconds and sends inbound plaintext event previews plus `PUBLIC_BASE_URL`.

Room event metadata and Matrix media APIs may vary. End-to-end encrypted `m.room.encrypted` events are not decrypted by this small Flask client; it has no Matrix device-key store or Olm/Megolm crypto stack.

## Render Free limits

Render Free sleeps after 15 minutes without inbound traffic, wakes with a cold start (about a minute), and may restart the instance. Its filesystem is ephemeral. The background Telegram poller therefore stops while the service is asleep; Free cannot guarantee continuous 5-second notifications or instant responses. See [Render Free service limitations](https://render.com/docs/free).

The service is kept intentionally small, but a fixed `<40 MB` RSS ceiling cannot be guaranteed across Python, Gunicorn, Requests, Flask, Pillow, and image-decoding workloads. The Render Free 512 MB service allocation is a separate limit.

## Configure in Render

Use the Render Blueprint or Docker deploy. Add `APP_USER`, `APP_PASSWORD`, `BEEPER_ACCESS_TOKEN`, `MATRIX_USER_ID`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and `PUBLIC_BASE_URL` in Render's Environment dashboard as secrets. Never commit `.env`. `BEEPER_HOMESERVER` defaults to `https://matrix.beeper.com`; `PORT` is provided by Render (fallback 8000).
