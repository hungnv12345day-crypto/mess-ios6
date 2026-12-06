import asyncio, hmac, io, logging, os, threading, time
from urllib.parse import urlparse
import requests
from flask import Flask, Response, abort, jsonify, render_template, request
from PIL import Image
from playwright.async_api import async_playwright
logging.basicConfig(level=logging.INFO); log=logging.getLogger("bridge")
app=Flask(__name__,static_folder="static",template_folder="templates"); app.config["MAX_CONTENT_LENGTH"]=8*1024*1024
USER=os.getenv("APP_USER",""); PASSWORD=os.getenv("APP_PASSWORD",""); BOT=os.getenv("TELEGRAM_BOT_TOKEN",""); CHAT=os.getenv("TELEGRAM_CHAT_ID",""); BASE=os.getenv("PUBLIC_BASE_URL","").rstrip("/")
def auth_ok():
 a=request.authorization
 return bool(a and hmac.compare_digest(a.username or "",USER) and hmac.compare_digest(a.password or "",PASSWORD))
@app.before_request
def protect():
 if request.path=="/health": return None
 if not auth_ok(): return Response("Authentication required",401,{"WWW-Authenticate":'Basic realm="Messenger Bridge"'})
@app.get("/_auth")
def nginx_auth(): return ("",204) if auth_ok() else ("",401)
@app.get("/health")
def health(): return jsonify(status="ok")
@app.get("/")
def home(): return render_template("index.html")
loop=asyncio.new_event_loop(); ready=threading.Event(); state={"pw":None,"browser":None,"page":None}
def run_loop(): asyncio.set_event_loop(loop); ready.set(); loop.run_forever()
threading.Thread(target=run_loop,daemon=True).start(); ready.wait(5)
async def page():
 if state["pw"] is None: state["pw"]=await async_playwright().start()
 if state["browser"] is None or not state["browser"].is_connected():
  state["browser"]=await state["pw"].chromium.connect_over_cdp("http://127.0.0.1:9222")
  ctx=state["browser"].contexts[0]; pages=ctx.pages; state["page"]=pages[0] if pages else await ctx.new_page()
 p=state["page"]
 if p.url=="about:blank": await p.goto("https://messenger.com",wait_until="domcontentloaded",timeout=60000)
 return p
def call(coro,timeout=35): return asyncio.run_coroutine_threadsafe(coro,loop).result(timeout)
async def get_chats():
 p=await page()
 return await p.evaluate("""()=>{let n=Array.from(document.querySelectorAll('[role=grid] [role=row],[role=list] [role=listitem]'));return n.map((e,i)=>({id:e.getAttribute('aria-label')||String(i),name:(e.innerText||e.getAttribute('aria-label')||'').trim().replace(/\s+/g,' ').slice(0,160),unread:/unread|chưa đọc/i.test((e.getAttribute('aria-label')||'')+' '+(e.innerText||''))})).filter(x=>x.name)}""")
async def get_messages(cid):
 p=await page(); r=p.get_by_role("row",name=cid,exact=False).first
 if await r.count(): await r.click(timeout=5000); await p.wait_for_timeout(250)
 return await p.evaluate("""()=>Array.from(document.querySelectorAll('[role=main] [dir=auto]')).map(e=>(e.innerText||'').trim()).filter(Boolean).slice(-100)""")
async def send(cid,text=None,path=None):
 p=await page(); r=p.get_by_role("row",name=cid,exact=False).first
 if await r.count(): await r.click(timeout=5000)
 box=p.locator('[role=main] [contenteditable=true]').last; await box.wait_for(timeout=10000)
 if path:
  f=p.locator('input[type=file]'); await f.last.set_input_files(path); await p.wait_for_timeout(500)
  b=p.get_by_role("button",name="Send").last
  if await b.count(): await b.click()
 else: await box.fill(text); await box.press("Enter")
 return {"sent":True}
@app.get("/api/chats")
def chats():
 try:return jsonify(call(get_chats()))
 except Exception as e: log.warning("chat read failed: %s",type(e).__name__); return jsonify(error="Log in through /vnc/ and retry."),503
@app.get("/api/messages")
def messages():
 cid=request.args.get("chat_id","")
 if not cid or len(cid)>200:abort(400)
 try:return jsonify(call(get_messages(cid)))
 except Exception as e:log.warning("message read failed: %s",type(e).__name__);return jsonify(error="Could not read conversation."),503
@app.post("/api/send")
def send_text():
 d=request.get_json(silent=True) or {}; cid=str(d.get("chat_id","")); txt=str(d.get("text",""))
 if not cid or not txt or len(txt)>4000:abort(400)
 try:return jsonify(call(send(cid,text=txt)))
 except Exception as e:log.warning("send failed: %s",type(e).__name__);return jsonify(error="Could not send."),503
@app.post("/api/send_image")
def send_image():
 cid=request.form.get("chat_id",""); image=request.files.get("image")
 if not cid or not image:abort(400)
 path="/tmp/bridge-upload"; image.save(path)
 try:return jsonify(call(send(cid,path=path)))
 except Exception as e:log.warning("image send failed: %s",type(e).__name__);return jsonify(error="Could not send image."),503
 finally:
  try:os.remove(path)
  except OSError:pass
@app.get("/proxy_image")
def proxy_image():
 url=request.args.get("url",""); u=urlparse(url); host=(u.hostname or "").lower()
 if u.scheme!="https" or not (host.endswith(".fbcdn.net") or host.endswith(".fbsbx.com") or host=="facebook.com" or host.endswith(".facebook.com")):abort(400)
 try:
  p=call(page()); result=call(p.request.get(url,timeout=15000))
  if not result.ok:abort(404)
  im=Image.open(io.BytesIO(call(result.body()))).convert("RGB"); im.thumbnail((640,640),Image.Resampling.LANCZOS); out=io.BytesIO(); im.save(out,"JPEG",quality=78,optimize=True)
  return Response(out.getvalue(),mimetype="image/jpeg",headers={"Cache-Control":"private,max-age=300"})
 except Exception:abort(404)
def telegram(text):
 if BOT and CHAT:
  try:requests.post("https://api.telegram.org/bot"+BOT+"/sendMessage",json={"chat_id":CHAT,"text":text[:3500],"disable_web_page_preview":True},timeout=10)
  except requests.RequestException as e:log.warning("Telegram failed: %s",type(e).__name__)
def notifier():
 seen=set()
 while True:
  try:
   for c in call(get_chats(),20):
    k=c["id"]+"|"+c["name"]
    if c["unread"] and k not in seen: telegram("Messenger unread: "+c["name"]+("\n"+BASE if BASE else "")); seen.add(k)
    if not c["unread"]:seen.discard(k)
  except Exception:pass
  time.sleep(5)
if BOT and CHAT:threading.Thread(target=notifier,daemon=True).start()
