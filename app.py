import hmac
import io
import json
import logging
import os
import threading
import time
import uuid
from urllib.parse import quote, urlencode, urlparse

import requests
from flask import Flask, Response, abort, jsonify, render_template, request

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("matrix-bridge")
app = Flask(__name__, static_folder="static", template_folder="templates")
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024

USER = os.getenv("APP_USER", "")
PASSWORD = os.getenv("APP_PASSWORD", "")
HOMESERVER = os.getenv("BEEPER_HOMESERVER", "https://matrix.beeper.com").rstrip("/")
ACCESS_TOKEN = os.getenv("BEEPER_ACCESS_TOKEN", "")
MATRIX_USER_ID = os.getenv("MATRIX_USER_ID", "")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")
NETWORK_FILTER = os.getenv("BEEPER_NETWORK_FILTER", "facebook").lower()


def authorized():
    auth = request.authorization
    return bool(auth and USER and PASSWORD and
                hmac.compare_digest(auth.username or "", USER) and
                hmac.compare_digest(auth.password or "", PASSWORD))


@app.before_request
def require_login():
    if request.path == "/health":
        return None
    if not authorized():
        return Response("Authentication required", 401,
                        {"WWW-Authenticate": 'Basic realm="Messenger Bridge"'})


@app.get("/_auth")
def nginx_auth_compat():
    return ("", 204) if authorized() else ("", 401)


@app.get("/health")
def health():
    return jsonify(status="ok")


@app.get("/")
def home():
    return render_template("index.html")


class MatrixError(Exception):
    def __init__(self, status, code="M_UNKNOWN", message="Matrix request failed"):
        self.status = status
        self.code = code
        self.message = message


def matrix_request(method, path, params=None, body=None, raw=None, content_type=None, timeout=15):
    if not ACCESS_TOKEN:
        raise MatrixError(503, "MISSING_CONFIG", "BEEPER_ACCESS_TOKEN is not set")
    headers = {"Authorization": "Bearer " + ACCESS_TOKEN}
    if content_type:
        headers["Content-Type"] = content_type
    url = HOMESERVER + path
    try:
        response = requests.request(method, url, params=params, json=body, data=raw,
                                    headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise MatrixError(502, "M_HOMESERVER_UNAVAILABLE", type(exc).__name__)
    try:
        data = response.json() if response.content else {}
    except ValueError:
        data = {}
    if not response.ok:
        raise MatrixError(response.status_code, data.get("errcode", "M_UNKNOWN"),
                          data.get("error", "Matrix request failed"))
    return data


STATE = {"since": None, "rooms": {}, "members": {}, "user_id": MATRIX_USER_ID, "last_sync": 0}
STATE_LOCK = threading.RLock()


def room_name(state_events, fallback):
    for event in state_events:
        content = event.get("content") or {}
        if event.get("type") == "m.room.name" and content.get("name"):
            return str(content["name"])
    return fallback


def room_avatar(state_events):
    for event in state_events:
        content = event.get("content") or {}
        if event.get("type") == "m.room.avatar" and content.get("url"):
            return content["url"]
    return ""


def bridge_metadata(state_events):
    parts = []
    for event in state_events:
        event_type = str(event.get("type", "")).lower()
        if "bridge" in event_type:
            parts.append(json.dumps(event.get("content", {}), ensure_ascii=False).lower())
    return " ".join(parts)


def is_target_network(room):
    meta = room.get("bridge", "")
    if NETWORK_FILTER in meta:
        return True
    if NETWORK_FILTER == "facebook" and "messenger" in meta:
        return True
    return False


def format_message(event):
    content = event.get("content") or {}
    event_type = event.get("type", "")
    msgtype = content.get("msgtype", "")
    body = str(content.get("body", ""))
    item = {
        "id": event.get("event_id", ""),
        "sender": str(event.get("sender", "")),
        "sender_name": STATE["members"].get(event.get("sender", ""), str(event.get("sender", ""))),
        "body": body,
        "timestamp": event.get("origin_server_ts", 0),
        "mine": event.get("sender") == STATE.get("user_id"),
        "image_url": "",
        "msgtype": msgtype,
    }
    if event_type == "m.room.encrypted":
        item["body"] = "Encrypted Matrix message (decryption is not configured)"
    elif msgtype == "m.image" and content.get("url", "").startswith("mxc://"):
        item["image_url"] = "/proxy_image?" + urlencode({"url": content["url"]})
        item["body"] = body or "Image"
    return item


def sync_once(notify=False):
    with STATE_LOCK:
        params = {"timeout": 0, "filter": json.dumps({"room": {"timeline": {"limit": 20}}})}
        if STATE["since"]:
            params["since"] = STATE["since"]
        data = matrix_request("GET", "/_matrix/client/v3/sync", params=params, timeout=20)
        first_sync = STATE["since"] is None
        STATE["since"] = data.get("next_batch", STATE["since"])
        events_to_notify = []
        joined = (data.get("rooms") or {}).get("join") or {}
        for room_id, room_data in joined.items():
            state_events = ((room_data.get("state") or {}).get("events") or [])
            for state_event in state_events:
                if state_event.get("type") == "m.room.member":
                    member_id = state_event.get("state_key", "")
                    member_name = (state_event.get("content") or {}).get("displayname", "")
                    if member_id and member_name:
                        STATE["members"][member_id] = member_name
            cached = STATE["rooms"].setdefault(room_id, {"id": room_id, "name": room_id,
                                                           "avatar": "", "bridge": "", "latest": "",
                                                           "unread": 0, "prev_batch": ""})
            cached["name"] = room_name(state_events, cached["name"])
            cached["avatar"] = room_avatar(state_events) or cached["avatar"]
            cached["bridge"] = bridge_metadata(state_events) or cached["bridge"]
            timeline = room_data.get("timeline") or {}
            cached["prev_batch"] = timeline.get("prev_batch", cached.get("prev_batch", ""))
            unread = room_data.get("unread_notifications") or {}
            cached["unread"] = int(unread.get("notification_count", 0) or 0)
            for event in timeline.get("events") or []:
                if event.get("type") == "m.room.message":
                    cached["latest"] = (event.get("content") or {}).get("body", "")
                if (notify and not first_sync and event.get("type") == "m.room.message"
                        and event.get("sender") != STATE.get("user_id")):
                    events_to_notify.append((cached["name"], format_message(event)))
        for room_id in ((data.get("rooms") or {}).get("leave") or {}):
            STATE["rooms"].pop(room_id, None)
        STATE["last_sync"] = time.time()
        return events_to_notify


def image_proxy_url(mxc):
    return "/proxy_image?" + urlencode({"url": mxc})


@app.get("/api/chats")
def api_chats():
    try:
        sync_once()
        with STATE_LOCK:
            rooms = [dict(r) for r in STATE["rooms"].values() if is_target_network(r)]
        rooms.sort(key=lambda r: r.get("unread", 0), reverse=True)
        for room in rooms:
            room["avatar_url"] = image_proxy_url(room["avatar"]) if room.get("avatar", "").startswith("mxc://") else ""
        return jsonify(rooms)
    except MatrixError as exc:
        log.warning("Matrix chats request failed: %s %s", exc.status, exc.code)
        return jsonify(error=exc.message, code=exc.code), exc.status


@app.get("/api/messages")
def api_messages():
    room_id = request.args.get("chat_id", "")
    if not room_id or len(room_id) > 255 or not room_id.startswith("!"):
        abort(400)
    try:
        sync_once()
        with STATE_LOCK:
            room = STATE["rooms"].get(room_id, {})
            from_token = room.get("prev_batch", "")
        if not from_token:
            return jsonify([])
        path = "/_matrix/client/v3/rooms/" + quote(room_id, safe="") + "/messages"
        data = matrix_request("GET", path, params={"from": from_token, "dir": "b", "limit": 50})
        events = data.get("chunk") or []
        return jsonify([format_message(event) for event in reversed(events)
                        if event.get("type") in ("m.room.message", "m.room.encrypted")])
    except MatrixError as exc:
        log.warning("Matrix history request failed: %s %s", exc.status, exc.code)
        return jsonify(error=exc.message, code=exc.code), exc.status


@app.post("/api/send")
def api_send():
    data = request.get_json(silent=True) or {}
    room_id = str(data.get("chat_id", ""))
    text = str(data.get("text", ""))
    if not room_id.startswith("!") or not text or len(text) > 4000:
        abort(400)
    txn = uuid.uuid4().hex
    path = "/_matrix/client/v3/rooms/" + quote(room_id, safe="") + "/send/m.room.message/" + txn
    try:
        result = matrix_request("PUT", path, body={"msgtype": "m.text", "body": text})
        return jsonify(sent=True, event_id=result.get("event_id", ""))
    except MatrixError as exc:
        log.warning("Matrix send failed: %s %s", exc.status, exc.code)
        return jsonify(error=exc.message, code=exc.code), exc.status


@app.post("/api/send_image")
def api_send_image():
    room_id = request.form.get("chat_id", "")
    image = request.files.get("image")
    if not ACCESS_TOKEN:
        return jsonify(error="BEEPER_ACCESS_TOKEN is not set", code="MISSING_CONFIG"), 503
    if not room_id.startswith("!") or not image:
        abort(400)
    blob = image.read(8 * 1024 * 1024 + 1)
    if not blob or len(blob) > 8 * 1024 * 1024:
        abort(413)
    content_type = image.mimetype or "application/octet-stream"
    filename = os.path.basename(image.filename or "image")[:160]
    try:
        upload = requests.post(HOMESERVER + "/_matrix/media/v3/upload",
                               params={"filename": filename}, data=blob,
                               headers={"Authorization": "Bearer " + ACCESS_TOKEN,
                                        "Content-Type": content_type}, timeout=30)
        if not upload.ok:
            return jsonify(error="Matrix media upload failed", code=upload.status_code), upload.status_code
        mxc = upload.json().get("content_uri", "")
        if not mxc.startswith("mxc://"):
            return jsonify(error="Homeserver returned an invalid media URI"), 502
        body = {"msgtype": "m.image", "body": filename, "url": mxc,
                "info": {"mimetype": content_type, "size": len(blob)}}
        path = "/_matrix/client/v3/rooms/" + quote(room_id, safe="") + "/send/m.room.message/" + uuid.uuid4().hex
        result = matrix_request("PUT", path, body=body)
        return jsonify(sent=True, event_id=result.get("event_id", ""), url=mxc)
    except requests.RequestException as exc:
        log.warning("Matrix image upload failed: %s", type(exc).__name__)
        return jsonify(error="Matrix media upload unavailable"), 502
    except MatrixError as exc:
        log.warning("Matrix image event failed: %s %s", exc.status, exc.code)
        return jsonify(error=exc.message, code=exc.code), exc.status


def parse_mxc(value):
    parsed = urlparse(value)
    if parsed.scheme != "mxc" or not parsed.netloc or not parsed.path.strip("/"):
        abort(400)
    server = parsed.netloc.lower()
    configured_host = (urlparse(HOMESERVER).hostname or "").lower()
    if not (server == configured_host or server.endswith(".beeper.com")):
        abort(400)
    media_id = parsed.path.strip("/").split("/", 1)[0]
    return server, media_id


@app.get("/proxy_image")
def proxy_image():
    mxc = request.args.get("url", "")
    server, media_id = parse_mxc(mxc)
    paths = ["/_matrix/client/v1/media/download/", "/_matrix/media/v3/download/"]
    response = None
    for prefix in paths:
        url = HOMESERVER + prefix + quote(server, safe="") + "/" + quote(media_id, safe="")
        try:
            response = requests.get(url, headers={"Authorization": "Bearer " + ACCESS_TOKEN},
                                    stream=True, timeout=20)
        except requests.RequestException:
            abort(502)
        if response.status_code != 404:
            break
        response.close()
    if response is None or not response.ok:
        abort(404)
    raw = response.raw.read(8 * 1024 * 1024 + 1)
    response.close()
    if len(raw) > 8 * 1024 * 1024:
        abort(413)
    try:
        from PIL import Image, ImageOps
        Image.MAX_IMAGE_PIXELS = 12000000
        image = Image.open(io.BytesIO(raw)).convert("RGB")
        image.thumbnail((640, 640), Image.Resampling.LANCZOS)
        out = io.BytesIO()
        image.save(out, "JPEG", quality=78, optimize=True)
    except Exception:
        abort(415)
    return Response(out.getvalue(), mimetype="image/jpeg",
                    headers={"Cache-Control": "private, max-age=300"})


def telegram_send(room, item):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return
    preview = (item.get("body") or "[image]")[:1200]
    text = "Messenger · " + room + "\n" + item.get("sender_name", item.get("sender", "")) + ": " + preview
    if PUBLIC_BASE_URL:
        text += "\n" + PUBLIC_BASE_URL
    try:
        requests.post("https://api.telegram.org/bot" + TELEGRAM_TOKEN + "/sendMessage",
                      json={"chat_id": TELEGRAM_CHAT_ID, "text": text[:3800],
                            "disable_web_page_preview": True}, timeout=10)
    except requests.RequestException as exc:
        log.warning("Telegram delivery failed: %s", type(exc).__name__)


def whoami():
    if not STATE["user_id"]:
        try:
            result = matrix_request("GET", "/_matrix/client/v3/account/whoami")
            STATE["user_id"] = result.get("user_id", "")
        except MatrixError as exc:
            log.warning("Matrix whoami unavailable: %s", exc.code)


def notifier():
    whoami()
    try:
        sync_once(notify=False)  # establish a cursor without notifying old messages
    except MatrixError as exc:
        log.warning("Matrix notifier not ready: %s", exc.code)
    while True:
        try:
            for room_name_value, item in sync_once(notify=True):
                telegram_send(room_name_value, item)
        except MatrixError as exc:
            log.warning("Matrix sync failed: %s", exc.code)
        time.sleep(5)


if ACCESS_TOKEN and TELEGRAM_TOKEN and TELEGRAM_CHAT_ID:
    threading.Thread(target=notifier, daemon=True, name="matrix-telegram-poller").start()
