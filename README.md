# Messenger iOS 6 UI bridge (experimental)

A single-user, password-protected Flask UI and local Chromium session. Login is performed manually through `/vnc/`; the UI targets a 320px iPhone 4S viewport.

## Koyeb Free limits
Koyeb Free is not a 24/7 plan: it scales to zero after one hour without inbound traffic, has no persistent volume, and has 512 MB RAM/0.1 vCPU. Chromium + Xvfb + noVNC may exceed that memory. Browser profile data is ephemeral, so Facebook login may be lost on reschedule. See [Koyeb instance limits](https://www.koyeb.com/docs/reference/instances).

This uses Messenger's web UI, not an official Messenger API; DOM automation can break or trigger Facebook checks. Use only for your own account. No plain-HTTP `bore.pub` tunnel or self-ping keep-awake loop is configured: both would expose the session or bypass platform idle behavior. Use Koyeb's HTTPS endpoint.

## Secrets
Set Koyeb secrets/environment variables; never commit them: `APP_USER`, `APP_PASSWORD` (unique, random, 24+ chars), `VNC_PASSWORD` (separate), optional `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, and `PUBLIC_BASE_URL` (HTTPS). Rotate tokens pasted into chat before use.

Build the Docker image and expose 8000. Open `/vnc/`, sign in manually, then use `/`. Routes: `GET /api/chats`, `GET /api/messages?chat_id=...`, `POST /api/send`, `POST /api/send_image`, `GET /proxy_image?url=...`. All but `/health` require Basic Auth. Image proxy only permits Facebook/CDN HTTPS hosts and converts to JPEG up to 640px.
