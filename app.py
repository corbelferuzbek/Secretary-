#!/usr/bin/env python3
"""Aizere — shaxsiy AI Telegram kotib. 1-4 daraja bitta faylda.
Render: gunicorn app:app --workers 1 --threads 4 --timeout 120
Kerak: telethon. Qolgani stdlib."""
from __future__ import annotations
import asyncio, base64, hashlib, io, json, logging, os, re, sqlite3, threading, time
import urllib.request, urllib.error, zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.etree import ElementTree as ET

TZ = timezone(timedelta(hours=5))  # Asia/Tashkent
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("aizere")

# ---------- secret himoya ----------
_SECRET = [re.compile(p, re.I) for p in [
    r"gsk_[A-Za-z0-9]{20,}", r"tvly-[A-Za-z0-9_\-]{10,}", r"sk-[A-Za-z0-9_\-]{20,}",
    r"\b\d{6,12}:[A-Za-z0-9_\-]{30,}\b", r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    r"\b(password|parol|api[_ -]?key|api[_ -]?hash|secret|token|session|otp|cvv)\b\s*[:=\-]\s*\S+"]]
def contains_secret(t): return bool(t) and any(p.search(t) for p in _SECRET)
def redact(t):
    for p in _SECRET: t = p.sub("[REDACTED]", t or "")
    return t
def trunc(t, n=4000): t=(t or "").strip(); return t if len(t)<=n else t[:n]+"…"

# ---------- config ----------
def load_env():
    p=Path(".env"); vals={}
    if p.is_file():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k,v=line.split("=",1); vals[k.strip()]=v.strip().strip("\"'")
    vals.update(os.environ); return vals
E=load_env()
def g(k,d=""):
    v=(E.get(k) or d).strip().strip("\"'").strip()
    return v or d
API_ID=int(g("TELEGRAM_API_ID","0") or 0); API_HASH=g("TELEGRAM_API_HASH"); SESSION=g("TELEGRAM_SESSION")
OWNER=int(g("OWNER_TELEGRAM_ID","0") or 0); OWNER_NAME=g("OWNER_NAME","Feruzbek Ro'ziboyev")
GROQ_KEY=g("GROQ_API_KEY"); MODEL=g("GROQ_MODEL","openai/gpt-oss-120b")
GEMINI_KEY=g("GEMINI_API_KEY")
VISION_MODEL=g("VISION_MODEL","gemini-3.5-flash-lite")
VISION_FALLBACK=g("VISION_FALLBACK","gemini-3.1-flash-lite")
GROQ_VISION_MODEL=g("GROQ_VISION_MODEL","meta-llama/llama-4-scout-17b-16e-instruct")
if GROQ_KEY.startswith(("AIza","AQ.")) and GEMINI_KEY.startswith("gsk_"):
    GROQ_KEY,GEMINI_KEY=GEMINI_KEY,GROQ_KEY
    log.warning("GROQ_API_KEY va GEMINI_API_KEY joyi almashgan edi, kodda tuzatildi")
WHISPER_MODEL=g("WHISPER_MODEL","whisper-large-v3-turbo")
TAVILY=g("TAVILY_API_KEY"); BOT_TOKEN=g("BOT_TOKEN"); API_TOKEN=g("API_TOKEN")
DB_PATH=g("AIZERE_DB_PATH","data/aizere.db"); COOLDOWN=int(g("COOLDOWN_SECONDS","60"))
MAX_HOUR=int(g("MAX_REPLIES_PER_HOUR","10")); MAX_FILE_MB=int(g("MAX_FILE_MB","10"))
DIGEST_HOUR=int(g("DAILY_DIGEST_HOUR","21"))

# ---------- baza ----------
Path(DB_PATH).parent.mkdir(parents=True,exist_ok=True)
db=sqlite3.connect(DB_PATH,check_same_thread=False,isolation_level=None); db.row_factory=sqlite3.Row
_lock=threading.RLock()
def q(sql,p=()):
    with _lock: return db.execute(sql,tuple(p)).fetchall()
def one(sql,p=()):
    r=q(sql,p); return r[0] if r else None
def ex(sql,p=()):
    with _lock: return db.execute(sql,tuple(p))
db.executescript("""
CREATE TABLE IF NOT EXISTS state(k TEXT PRIMARY KEY,v TEXT);
CREATE TABLE IF NOT EXISTS policy(chat_id INTEGER PRIMARY KEY,allowed INTEGER);
CREATE TABLE IF NOT EXISTS msgs(id INTEGER PRIMARY KEY,chat_id INTEGER,role TEXT,content TEXT,ts REAL);
CREATE TABLE IF NOT EXISTS prompts(scope TEXT,version INTEGER,content TEXT,status TEXT,PRIMARY KEY(scope,version));
CREATE TABLE IF NOT EXISTS pending(id INTEGER PRIMARY KEY,chat_id INTEGER,orig TEXT,draft TEXT,reason TEXT,status TEXT DEFAULT 'pending',ts REAL);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY,title TEXT,detail TEXT,status TEXT DEFAULT 'pending',due REAL,result TEXT,ts REAL);
CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY,content TEXT,ts REAL);
CREATE TABLE IF NOT EXISTS reminders(id INTEGER PRIMARY KEY,text TEXT,due REAL,done INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS clients(chat_id INTEGER PRIMARY KEY,name TEXT,username TEXT,first_at REAL,last_at REAL,topics TEXT DEFAULT '',notes TEXT DEFAULT '',cnt INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,title TEXT,at REAL,reminded INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS rate(chat_id INTEGER,ts REAL);
CREATE TABLE IF NOT EXISTS seen(chat_id INTEGER,msg_id INTEGER,PRIMARY KEY(chat_id,msg_id));
CREATE TABLE IF NOT EXISTS search_cache(query TEXT PRIMARY KEY,result TEXT,ts REAL);
""")
def state(k,d=None):
    r=one("SELECT v FROM state WHERE k=?",(k,)); return r["v"] if r else d
def set_state(k,v): ex("INSERT INTO state VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",(k,str(v)))
def paused(): return state("paused","1")!="0" or state("emergency","0")=="1"
def allowed(cid):
    r=one("SELECT allowed FROM policy WHERE chat_id=?",(cid,)); return bool(r and r["allowed"]) and cid!=OWNER

DEFAULT_PROMPTS={
"global":f"Sen Aizeresan, {OWNER_NAME}ning shaxsiy AI yordamchisisan, inson emassan, akkaunt egasi ekanligingni da'vo qilma. Har doim siz deb murojaat qil, sensirama. Suhbatdosh ohangiga moslash, tabiiy, qisqa, professional yoz, robot iboralar ishlatma. Foydalanuvchi tilida javob ber: o'zbek, rus, ingliz. Parol, token, session, API kalit so'rama va yozma. Egasi haqida so'rashsa {OWNER_NAME} de, u Tony Starkka o'xshaydi deb yengil hazil qilishing mumkin.",
"secretary":"Sen egasi nomidan mijozlarga yordamchi sifatida javob berasan. Narx, to'lov, chegirma, deadline, uchrashuv sanasi haqida va'da berma, egasi tasdiqlashini ayt. Mijoz talabini aniqla. Kerak bo'lsa alohida qatorda belgilar qo'y: [[APPROVAL]] ishonchsiz bo'lsang, [[IMPORTANT]] muhim bo'lsa, [[TASK: vazifa]] ish chiqsa.",
"chat":"Egasi bilan suhbat: aniq, foydali, qisqa javob ber. Kod va ingliz tilida yordam ber.",
"tasks":"Vazifani Analyze, Execute, Verify bosqichlarida matn bilan bajar. Buyruq bajarma."}
for sc,content in DEFAULT_PROMPTS.items():
    if not one("SELECT 1 FROM prompts WHERE scope=?",(sc,)):
        ex("INSERT INTO prompts VALUES(?,1,?,'active')",(sc,content))
def get_prompt(sc):
    r=one("SELECT content FROM prompts WHERE scope=? AND status='active'",(sc,)); return r["content"] if r else DEFAULT_PROMPTS[sc]

# ---------- AI (Groq) ----------
class AIError(Exception):
    def __init__(s,kind): s.kind=kind
def _post(url,headers,payload,timeout=60):
    headers=dict(headers); headers.setdefault("User-Agent","Aizere/1.0")
    req=urllib.request.Request(url,data=json.dumps(payload).encode(),headers=headers,method="POST")
    try:
        with urllib.request.urlopen(req,timeout=timeout) as r: return r.status,json.loads(r.read())
    except urllib.error.HTTPError as e:
        try: return e.code,json.loads(e.read())
        except Exception: return e.code,{}
    except Exception: raise AIError("transient")
async def ai_complete(messages,model=None,max_tokens=700):
    if not GROQ_KEY: raise AIError("not_configured")
    payload={"model":model or MODEL,"messages":messages,"max_tokens":max_tokens,"temperature":0.4}
    for attempt in range(3):
        st,body=await asyncio.to_thread(_post,"https://api.groq.com/openai/v1/chat/completions",
            {"Authorization":f"Bearer {GROQ_KEY}","Content-Type":"application/json"},payload)
        if st==200:
            try: return body["choices"][0]["message"]["content"].strip()
            except Exception: raise AIError("bad_response")
        if st==429: raise AIError("quota")
        if st in (401,403):
            err=(body.get("error") or {}) if isinstance(body,dict) else {}
            log.error("groq auth %s code=%s model=%s",st,err.get("code"),payload.get("model"))
            raise AIError(f"auth{st}")
        if attempt<2: await asyncio.sleep(1.5*(attempt+1))
    raise AIError("transient")
VISION_PROMPT=("Faqat ko'rganingni ayt: buyum, rang, holat, nuqson, rasmdagi yozuv. "
    "Aniq ko'rmagan narsangni taxmin qilma, 'aniq ko'rinmayapti' deb yoz. "
    "Narx, va'da, maslahat berma. Qisqa va fakt bilan yoz.")
async def _gemini_vision(model,image_bytes,caption):
    if not GEMINI_KEY: raise AIError("not_configured")
    b64=base64.b64encode(image_bytes).decode()
    prompt=VISION_PROMPT+(f"\nMijoz izohi: {caption}" if caption else "")
    payload={"contents":[{"parts":[{"text":prompt},
        {"inline_data":{"mime_type":"image/jpeg","data":b64}}]}],
        "generationConfig":{"maxOutputTokens":500,"temperature":0.1}}
    url=f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    st,body=await asyncio.to_thread(_post,url,{"x-goog-api-key":GEMINI_KEY,"Content-Type":"application/json"},payload)
    if st==429: raise AIError("quota")
    if st in (400,401,403,404): raise AIError("auth")
    if st!=200: raise AIError("transient")
    try:
        parts=body["candidates"][0]["content"]["parts"]
        text="".join(x.get("text","") for x in parts).strip()
    except Exception: raise AIError("bad_response")
    if not text: raise AIError("bad_response")
    return text
async def _groq_vision(image_bytes,caption):
    b64=base64.b64encode(image_bytes).decode()
    msgs=[{"role":"system","content":VISION_PROMPT},
          {"role":"user","content":[{"type":"text","text":caption or "Bu rasmda nima bor?"},
           {"type":"image_url","image_url":{"url":f"data:image/jpeg;base64,{b64}"}}]}]
    return await ai_complete(msgs,model=GROQ_VISION_MODEL,max_tokens=600)
async def ai_vision(image_bytes,caption):
    last=None
    for model in (VISION_MODEL,VISION_FALLBACK):
        if not model: continue
        try: return await _gemini_vision(model,image_bytes,caption)
        except AIError as e:
            last=e; log.warning("vision %s: %s",model,e.kind)
    try: return await _groq_vision(image_bytes,caption)
    except AIError as e:
        log.warning("vision groq: %s",e.kind); raise last or e
async def ai_transcribe(audio_bytes,filename="voice.ogg"):
    # Groq Whisper, multipart qo'lda yig'iladi
    boundary="----aizere"+hashlib.md5(str(time.time()).encode()).hexdigest()
    parts=[]
    for name,val in [("model",WHISPER_MODEL),("response_format","json")]:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{val}\r\n".encode())
    parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\nContent-Type: audio/ogg\r\n\r\n".encode()+audio_bytes+b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    def send():
        req=urllib.request.Request("https://api.groq.com/openai/v1/audio/transcriptions",
            data=b"".join(parts),method="POST",
            headers={"Authorization":f"Bearer {GROQ_KEY}","User-Agent":"Aizere/1.0","Content-Type":f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req,timeout=90) as r: return json.loads(r.read())
    data=await asyncio.to_thread(send); return (data.get("text") or "").strip()
async def web_search(query):
    if not TAVILY: return "Qidiruv o'chiq (TAVILY_API_KEY yo'q)."
    r=one("SELECT result,ts FROM search_cache WHERE query=?",(query.lower(),))
    if r and time.time()-r["ts"]<3600: return r["result"]
    st,body=await asyncio.to_thread(_post,"https://api.tavily.com/search",
        {"Authorization":f"Bearer {TAVILY}","Content-Type":"application/json"},
        {"query":query[:300],"max_results":4})
    res=body.get("results") or []
    out="\n\n".join(f"{i}. {x.get('title','')}\n{(x.get('content') or '')[:300]}\n{x.get('url','')}" for i,x in enumerate(res,1)) or "Topilmadi."
    ex("INSERT INTO search_cache VALUES(?,?,?) ON CONFLICT(query) DO UPDATE SET result=excluded.result,ts=excluded.ts",
       (query.lower(),out,time.time())); return out

# ---------- fayl o'qish (2-daraja) ----------
BLOCKED_EXT={".env",".key",".pem",".session",".exe",".bat",".sh",".dll",".so"}
def extract_text(name,data):
    ext=Path(name).suffix.lower()
    if ext in BLOCKED_EXT or name.lower()==".env": raise ValueError("maxfiy/xavfli fayl")
    if ext in (".txt",".md",".csv",".json",".py",".js",".html",".css",".log"):
        return data.decode("utf-8","ignore")[:8000]
    if ext==".docx":
        z=zipfile.ZipFile(io.BytesIO(data)); xml=z.read("word/document.xml")
        return " ".join(t.text or "" for t in ET.fromstring(xml).iter() if t.tag.endswith("}t"))[:8000]
    if ext==".xlsx":
        z=zipfile.ZipFile(io.BytesIO(data)); out=[]
        if "xl/sharedStrings.xml" in z.namelist():
            out=[t.text or "" for t in ET.fromstring(z.read("xl/sharedStrings.xml")).iter() if t.tag.endswith("}t")]
        return " | ".join(out)[:8000]
    if ext==".pdf":
        txt=data.decode("latin-1","ignore")
        parts=re.findall(r"\(([^()]{2,})\)\s*Tj",txt)
        return (" ".join(parts)[:8000] or "PDF matni ajratilmadi (skaner bo'lishi mumkin).")
    if ext==".zip":
        z=zipfile.ZipFile(io.BytesIO(data)); names=z.namelist()
        if len(names)>100: raise ValueError("zipda fayl juda ko'p")
        total=sum(i.file_size for i in z.infolist())
        if total>50*1024*1024: raise ValueError("zip ochilganda juda katta")
        lines=[f"ZIP ichida {len(names)} fayl:"]+names[:50]
        for n in names[:10]:
            if ".." in n or n.startswith("/"): lines.append(f"⚠️ xavfli yo'l: {n}"); continue
            if Path(n).suffix.lower() in (".txt",".md",".csv",".json",".py"):
                lines.append(f"\n--- {n} ---\n"+z.read(n)[:4000].decode("utf-8","ignore"))
            elif Path(n).suffix.lower() in BLOCKED_EXT:
                lines.append(f"⚠️ ochilmadi: {n}")
        return "\n".join(lines)[:9000]
    raise ValueError("noma'lum fayl turi")

# ---------- yordamchilar ----------
SENSITIVE=re.compile(r"narx|цена|price|\$|so'?m|to'?lov|оплат|payment|karta|card|chegirma|скидк|shartnoma|договор|contract|deadline|muddat|uchrashuv|встреч|meeting|ertaga|tomorrow|завтра|va'?da|promise|parol|password|passport|otp|cvv",re.I)
def parse_when(text):
    low=text.lower(); now=datetime.now(TZ)
    m=re.search(r"(\d+)\s*(daqiqa|minut|soat|kun|hafta)\w*\s*(dan keyin|keyin)",low)
    if m:
        n,u=int(m.group(1)),m.group(2)
        return now+{"daqiqa":timedelta(minutes=n),"minut":timedelta(minutes=n),"soat":timedelta(hours=n),
                    "kun":timedelta(days=n),"hafta":timedelta(weeks=n)}[u]
    if "ertaga" in low:
        due=(now+timedelta(days=1)).replace(hour=9,minute=0,second=0,microsecond=0)
        hm=re.search(r"(\d{1,2})[:.](\d{2})|(\d{1,2})\s*da\b",low)
        if hm: due=due.replace(hour=int(hm.group(1) or hm.group(3)),minute=int(hm.group(2) or 0))
        return due
    hm=re.search(r"(\d{1,2})[:.](\d{2})",low)
    if hm and "bugun" in low:
        due=now.replace(hour=int(hm.group(1)),minute=int(hm.group(2)),second=0,microsecond=0)
        return due if due>now else due+timedelta(days=1)
    return None
def touch_client(cid,name="",username=""):
    now=time.time()
    ex("""INSERT INTO clients VALUES(?,?,?,?,?,'','',1) ON CONFLICT(chat_id) DO UPDATE SET
        name=COALESCE(NULLIF(excluded.name,''),clients.name),
        username=COALESCE(NULLIF(excluded.username,''),clients.username),
        last_at=excluded.last_at,cnt=clients.cnt+1""",(cid,name,username,now,now))
def client_card(cid):
    r=one("SELECT * FROM clients WHERE chat_id=?",(cid,))
    if not r: return ""
    return (f"Mijoz: {r['name'] or cid} (@{r['username'] or '-'}), xabarlar {r['cnt']}, "
            f"oxirgi {datetime.fromtimestamp(r['last_at'],TZ).strftime('%d.%m %H:%M')}"
            +(f", mavzular: {r['topics']}" if r["topics"] else ""))
def add_msg(cid,role,content): ex("INSERT INTO msgs(chat_id,role,content,ts) VALUES(?,?,?,?)",(cid,role,redact(content),time.time()))
def history(cid,n=12):
    rows=q("SELECT role,content FROM msgs WHERE chat_id=? ORDER BY id DESC LIMIT ?",(cid,n))
    return [{"role":"assistant" if r["role"] in ("assistant","owner") else "user","content":r["content"]} for r in reversed(rows)]
def rate_ok(cid):
    now=time.time(); last=one("SELECT MAX(ts) m FROM rate WHERE chat_id=?",(cid,))["m"]
    if last and now-last<COOLDOWN: return False,int(COOLDOWN-(now-last))+1
    cnt=one("SELECT COUNT(*) c FROM rate WHERE chat_id=? AND ts>?",(cid,now-3600))["c"]
    if cnt>=MAX_HOUR: return False,600
    return True,0

# ---------- secretary ----------
app_ref=None
async def notify_owner(text,pending_id=None):
    if app_ref: await app_ref.notify(text,pending_id)
async def secretary_reply(cid,text,name=""):
    if paused() or not allowed(cid): return None
    ok,wait=rate_ok(cid)
    if not ok: return ("deferred",wait)
    mems=q("SELECT content FROM memories ORDER BY id DESC LIMIT 8")
    system=get_prompt("global")+"\n\n"+get_prompt("secretary")
    if mems: system+="\n\nXotira:\n"+"\n".join("- "+m["content"] for m in mems)
    msgs=[{"role":"system","content":system}]+history(cid)
    # o'zgaruvchan ma'lumot eng oxirida (caching uchun)
    card=client_card(cid)
    if card: msgs.append({"role":"system","content":card})
    try: raw=await ai_complete(msgs)
    except AIError as e:
        if e.kind in ("quota","not_configured") or e.kind.startswith("auth"):
            set_state("paused","1"); await notify_owner(f"⛔ Aizere to'xtatildi (AI: {e.kind}). /azresume bilan yoqing.")
        return ("deferred",30)
    approval="[[APPROVAL]]" in raw.upper(); important="[[IMPORTANT]]" in raw.upper()
    for t in re.findall(r"\[\[\s*TASK\s*:\s*(.{1,300}?)\s*\]\]",raw,re.I|re.S):
        if not contains_secret(t): ex("INSERT INTO tasks(title,detail,ts) VALUES(?,?,?)",(t.strip(),f"chat {cid}",time.time()))
    reply=redact(re.sub(r"\[\[.*?\]\]","",raw,flags=re.S).strip())
    if not reply: return None
    mode=state("approval_mode","smart")
    reason=None
    if contains_secret(raw): reason="maxfiy ma'lumot"
    elif mode=="strict" and SENSITIVE.search(text+" "+reply): reason="sezgir mavzu"
    elif mode=="smart" and (SENSITIVE.search(reply) or approval): reason="javobda sezgir mavzu"
    elif mode=="manual": reason="manual rejim"
    if reason:
        pid=ex("INSERT INTO pending(chat_id,orig,draft,reason,ts) VALUES(?,?,?,?,?)",
               (cid,trunc(text,1000),reply,reason,time.time())).lastrowid
        await notify_owner(f"📝 Tasdiq #{pid} ({reason})\n{name or cid}\nXabar: {trunc(text,400)}\n\nJavob:\n{trunc(reply,700)}",pid)
        return None
    ex("INSERT INTO rate VALUES(?,?)",(cid,time.time()))
    first=one("SELECT COUNT(*) c FROM msgs WHERE chat_id=? AND role='assistant'",(cid,))["c"]==0
    out=("🤖 Aizere (AI yordamchi)\n"+reply) if first else reply
    add_msg(cid,"assistant",out)
    if important or SENSITIVE.search(text):
        await notify_owner(f"⭐ {name or cid}:\n{trunc(text,400)}\nJavob: {trunc(reply,300)}")
    return out

# ---------- komandalar ----------
HELP="""Aizere buyruqlari:
/azstatus /azpause /azresume /azstop
/azallow ID /azdeny ID /azlist
/azpending /azapprove ID /azreject ID /azqueue [approve all|reject all]
/azapproval auto|smart|strict|manual
/azmemory [add TEXT|del ID]
/aztasks [add TITLE|done ID|cancel ID|run ID]
/azremind [list|del ID|ertaga 10 da ...]
/azclients /azclient ID /azdigest
/azcalendar /azevent add ertaga 15:00 uchrashuv | del ID
/azprompt [SCOPE|propose SCOPE TEXT|approve SCOPE V|rollback SCOPE]
/azsearch QUERY /azsummary CHAT_ID"""
async def run_task(tid):
    t=one("SELECT * FROM tasks WHERE id=?",(tid,))
    if not t: return "Topilmadi."
    ex("UPDATE tasks SET status='running' WHERE id=?",(tid,)); notes=[]
    try:
        for stage in ("ANALYZE","EXECUTE","VERIFY"):
            out=await ai_complete([{"role":"system","content":get_prompt("tasks")},
                {"role":"user","content":f"Vazifa: {t['title']}\n{chr(10).join(notes)}\nBosqich: {stage}"}],max_tokens=600)
            notes.append(f"[{stage}] {out[:1200]}")
        ex("UPDATE tasks SET status='done',result=? WHERE id=?",(notes[-1],tid)); return trunc(notes[-1],1500)
    except AIError as e:
        ex("UPDATE tasks SET status='failed' WHERE id=?",(tid,)); return f"AI xatosi: {e.kind}"
def digest():
    start=datetime.now(TZ).replace(hour=0,minute=0,second=0,microsecond=0).timestamp()
    rows=q("SELECT chat_id,COUNT(*) c FROM msgs WHERE role='user' AND ts>=? AND chat_id!=? GROUP BY chat_id",(start,OWNER))
    if not rows: return None
    lines=["📊 Kunlik xulosa"]
    for r in rows:
        c=one("SELECT name FROM clients WHERE chat_id=?",(r["chat_id"],))
        lines.append(f"• {(c['name'] if c and c['name'] else r['chat_id'])}: {r['c']} xabar")
    pend=one("SELECT COUNT(*) c FROM pending WHERE status='pending'")["c"]
    tasks=q("SELECT title FROM tasks WHERE status IN ('pending','running') LIMIT 5")
    if pend: lines.append(f"📝 Tasdiq kutmoqda: {pend}")
    if tasks: lines.append("✅ Vazifalar: "+"; ".join(t["title"] for t in tasks))
    return "\n".join(lines)

async def handle_command(text,send):
    t=text.strip(); low=t.lower()
    if not low.startswith("/az"):
        if "eslat" in low and parse_when(t):
            due=parse_when(t); clean=re.sub(r"(?i)\beslat\w*\b","",t).strip(" ,.")
            rid=ex("INSERT INTO reminders(text,due) VALUES(?,?)",(clean[:500],due.timestamp())).lastrowid
            return f"⏰ Eslatma #{rid}: {due.strftime('%d.%m %H:%M')} — {clean}"
        add_msg(OWNER,"user",t)
        try:
            out=redact(await ai_complete([{"role":"system","content":get_prompt("global")+"\n\n"+get_prompt("chat")}]+history(OWNER),max_tokens=900))
        except AIError as e: return f"AI xatosi: {e.kind}"
        add_msg(OWNER,"assistant",out); return out
    cmd,_,rest=t.partition(" "); cmd=cmd.lower().split("@")[0][3:]; rest=rest.strip()
    try:
        if cmd=="keycheck":
            def desc(k,prefix):
                if not k: return "yo'q"
                fmt="to'g'ri format" if k.startswith(prefix) else "FORMAT XATO"
                return f"{fmt}, uzunlik {len(k)}"
            lines=[f"Groq kalit: {desc(GROQ_KEY,('gsk_',))}",
                   f"Gemini kalit: {desc(GEMINI_KEY,('AIza','AQ.'))}",
                   f"Model: {MODEL}",f"Vision: {VISION_MODEL}"]
            try:
                await ai_complete([{"role":"user","content":"1 deb yoz"}],max_tokens=5)
                lines.append("Groq test: ✅ ishlayapti")
            except AIError as e:
                lines.append(f"Groq test: ❌ {e.kind}")
            return "\n".join(lines)
        if cmd=="help": return HELP
        if cmd=="status":
            return (f"{'⏸ PAUSED' if paused() else '▶️ ACTIVE'} | tasdiq: {state('approval_mode','smart')}\n"
                    f"Allowlist: {one('SELECT COUNT(*) c FROM policy WHERE allowed=1')['c']} | "
                    f"Kutilmoqda: {one(chr(34)+'SELECT COUNT(*) c FROM pending WHERE status='+chr(39)+'pending'+chr(39)+chr(34))['c'] if False else one('SELECT COUNT(*) c FROM pending WHERE status=?',('pending',))['c']}\n"
                    f"Model: {MODEL} | Vision: {VISION_MODEL} -> {VISION_FALLBACK} -> Groq")
        if cmd=="pause": set_state("paused","1"); return "⏸ To'xtatildi."
        if cmd=="resume": set_state("emergency","0"); set_state("paused","0"); return "▶️ Yoqildi (faqat allowlist)."
        if cmd=="stop": set_state("emergency","1"); set_state("paused","1"); return "🛑 Favqulodda to'xtatildi. /azresume bilan qayta yoqiladi."
        if cmd in ("allow","deny"):
            cid=int(rest); ex("INSERT INTO policy VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET allowed=excluded.allowed",(cid,1 if cmd=="allow" else 0))
            return f"{'✅' if cmd=='allow' else '🚫'} {cid}"
        if cmd=="list":
            return "\n".join(f"{r['chat_id']}: {'allow' if r['allowed'] else 'deny'}" for r in q("SELECT * FROM policy")) or "Bo'sh."
        if cmd=="approval":
            if rest in ("auto","smart","strict","manual"): set_state("approval_mode",rest); return f"Tasdiq rejimi: {rest}"
            return f"Hozir: {state('approval_mode','smart')}. auto|smart|strict|manual"
        if cmd=="pending":
            rows=q("SELECT * FROM pending WHERE status='pending'")
            return "\n\n".join(f"#{r['id']} {r['chat_id']} ({r['reason']})\n{r['orig'][:200]}\n→ {r['draft'][:300]}" for r in rows) or "Yo'q."
        if cmd in ("approve","reject"):
            pid=int(rest); r=one("SELECT * FROM pending WHERE id=? AND status='pending'",(pid,))
            if not r: return "Topilmadi yoki hal qilingan."
            if cmd=="reject": ex("UPDATE pending SET status='rejected' WHERE id=?",(pid,)); return f"❌ #{pid}"
            if not allowed(r["chat_id"]): ex("UPDATE pending SET status='blocked' WHERE id=?",(pid,)); return "Bloklandi: allowlistda emas."
            await send(r["chat_id"],r["draft"]); ex("UPDATE pending SET status='sent' WHERE id=?",(pid,))
            add_msg(r["chat_id"],"assistant",r["draft"]); return f"✅ #{pid} yuborildi."
        if cmd=="queue":
            rows=q("SELECT * FROM pending WHERE status='pending'")
            if rest=="approve all":
                n=0
                for r in rows:
                    if allowed(r["chat_id"]):
                        await send(r["chat_id"],r["draft"]); ex("UPDATE pending SET status='sent' WHERE id=?",(r["id"],)); n+=1
                return f"✅ {n} ta yuborildi."
            if rest=="reject all":
                ex("UPDATE pending SET status='rejected' WHERE status='pending'"); return f"❌ {len(rows)} ta rad etildi."
            return f"Navbatda {len(rows)} ta. /azpending, /azqueue approve all"
        if cmd=="memory":
            if rest.startswith("add "):
                c=rest[4:].strip()
                if contains_secret(c): return "Maxfiy ma'lumot yozilmaydi."
                return f"Saqlandi #{ex('INSERT INTO memories(content,ts) VALUES(?,?)',(c,time.time())).lastrowid}"
            if rest.startswith("del "): ex("DELETE FROM memories WHERE id=?",(int(rest[4:]),)); return "O'chirildi."
            return "\n".join(f"#{r['id']}: {r['content']}" for r in q("SELECT * FROM memories ORDER BY id DESC LIMIT 20")) or "Bo'sh."
        if cmd=="tasks":
            if rest.startswith("add "): return f"Vazifa #{ex('INSERT INTO tasks(title,ts) VALUES(?,?)',(rest[4:],time.time())).lastrowid}"
            if rest.startswith("done "): ex("UPDATE tasks SET status='done' WHERE id=?",(int(rest[5:]),)); return "Bajarildi."
            if rest.startswith("cancel "): ex("UPDATE tasks SET status='cancelled' WHERE id=?",(int(rest[7:]),)); return "Bekor qilindi."
            if rest.startswith("run "): return await run_task(int(rest[4:]))
            return "\n".join(f"#{r['id']} [{r['status']}] {r['title']}" for r in q("SELECT * FROM tasks ORDER BY id DESC LIMIT 20")) or "Yo'q."
        if cmd=="remind":
            if rest in ("","list"):
                return "\n".join(f"#{r['id']} {datetime.fromtimestamp(r['due'],TZ).strftime('%d.%m %H:%M')} — {r['text']}"
                    for r in q("SELECT * FROM reminders WHERE done=0 ORDER BY due")) or "Yo'q."
            if rest.startswith("del "): ex("DELETE FROM reminders WHERE id=?",(int(rest[4:]),)); return "O'chirildi."
            due=parse_when(rest)
            if not due: return "Vaqtni tushunmadim. Misol: /azremind ertaga 10 da mijozga yoz"
            rid=ex("INSERT INTO reminders(text,due) VALUES(?,?)",(rest[:500],due.timestamp())).lastrowid
            return f"⏰ #{rid}: {due.strftime('%d.%m %H:%M')}"
        if cmd=="clients":
            return "\n".join(client_card(r["chat_id"]) for r in q("SELECT chat_id FROM clients ORDER BY last_at DESC LIMIT 20")) or "Yo'q."
        if cmd=="client": return client_card(int(rest)) or "Topilmadi."
        if cmd=="digest": return digest() or "Bugun hech kim yozmadi."
        if cmd=="calendar":
            return "\n".join(f"#{r['id']} {datetime.fromtimestamp(r['at'],TZ).strftime('%d.%m %H:%M')} — {r['title']}"
                for r in q("SELECT * FROM events WHERE at>=? ORDER BY at",(time.time()-3600,))) or "Uchrashuv yo'q."
        if cmd=="event":
            if rest.startswith("del "): ex("DELETE FROM events WHERE id=?",(int(rest[4:]),)); return "O'chirildi."
            body=rest[4:].strip() if rest.startswith("add ") else rest
            due=parse_when(body)
            if not due: return "Vaqtni tushunmadim. Misol: /azevent add ertaga 15:00 uchrashuv"
            clash=one("SELECT title FROM events WHERE ABS(at-?)<3600",(due.timestamp(),))
            eid=ex("INSERT INTO events(title,at) VALUES(?,?)",(body[:300],due.timestamp())).lastrowid
            return f"📅 #{eid}: {due.strftime('%d.%m %H:%M')}" + (f"\n⚠️ Yaqin vaqtda boshqa uchrashuv bor: {clash['title']}" if clash else "")
        if cmd=="prompt":
            parts=rest.split(None,2)
            if not parts or parts[0] in DEFAULT_PROMPTS:
                sc=parts[0] if parts else "global"; return f"[{sc}]\n{get_prompt(sc)}"
            if parts[0]=="propose" and len(parts)==3:
                sc,content=parts[1],parts[2]
                if contains_secret(content): return "Promptda secret bo'lmasin."
                v=(one("SELECT COALESCE(MAX(version),0) m FROM prompts WHERE scope=?",(sc,))["m"])+1
                ex("INSERT INTO prompts VALUES(?,?,?,'proposed')",(sc,v,content)); return f"Taklif v{v}. /azprompt approve {sc} {v}"
            if parts[0]=="approve":
                sc,v=parts[1],int(parts[2])
                ex("UPDATE prompts SET status='superseded' WHERE scope=? AND status='active'",(sc,))
                ex("UPDATE prompts SET status='active' WHERE scope=? AND version=?",(sc,v)); return "Faollashtirildi."
            if parts[0]=="rollback":
                sc=parts[1]; r=one("SELECT MAX(version) m FROM prompts WHERE scope=? AND status='superseded'",(sc,))
                if not r or not r["m"]: return "Oldingi versiya yo'q."
                ex("UPDATE prompts SET status='superseded' WHERE scope=? AND status='active'",(sc,))
                ex("UPDATE prompts SET status='active' WHERE scope=? AND version=?",(sc,r["m"])); return f"Qaytarildi v{r['m']}"
            return "Format: /azprompt [SCOPE|propose SCOPE TEXT|approve SCOPE V|rollback SCOPE]"
        if cmd=="search": return await web_search(rest) if rest else "Format: /azsearch QUERY"
        if cmd=="summary":
            cid=int(rest); hist=history(cid,40)
            if not hist: return "Xabar yo'q."
            convo="\n".join(f"{h['role']}: {h['content']}" for h in hist)
            return redact(await ai_complete([{"role":"user","content":"Qisqa xulosa qil: talablar, savollar, bajariladigan ishlar.\n"+convo}],max_tokens=500))
        return "Noma'lum buyruq. /azhelp"
    except ValueError as e: return f"Xato: {e}"
    except Exception as e: log.error("command %s",type(e).__name__); return f"Xato: {type(e).__name__}"

# ---------- scheduler: eslatma, kalendar, xulosa, proaktiv ----------
async def scheduler():
    while True:
        try:
            for r in q("SELECT * FROM reminders WHERE done=0 AND due<=?",(time.time(),)):
                ex("UPDATE reminders SET done=1 WHERE id=?",(r["id"],))
                await notify_owner(f"⏰ Eslatma #{r['id']}: {r['text']}")
            for r in q("SELECT * FROM events WHERE reminded=0 AND at-3600<=? AND at>=?",(time.time(),time.time()-600)):
                ex("UPDATE events SET reminded=1 WHERE id=?",(r["id"],))
                await notify_owner(f"📅 1 soatdan keyin: {r['title']} ({datetime.fromtimestamp(r['at'],TZ).strftime('%H:%M')})")
            now=datetime.now(TZ); today=now.strftime("%Y-%m-%d")
            if now.hour==DIGEST_HOUR and now.minute<2 and state("digest_sent")!=today:
                d=digest()
                if d: await notify_owner(d)
                set_state("digest_sent",today)
            # proaktiv: 3 kun javobsiz mijoz, kuniga ko'pi 2 xabar
            if now.hour==10 and now.minute<2 and state("proactive_sent")!=today:
                old=q("""SELECT chat_id,MAX(ts) m FROM msgs WHERE role='user' GROUP BY chat_id
                         HAVING m<? AND chat_id!=?""",(time.time()-3*86400,OWNER))[:2]
                for r in old:
                    last=one("SELECT MAX(ts) m FROM msgs WHERE chat_id=? AND role='assistant'",(r["chat_id"],))["m"]
                    if not last or last<r["m"]:
                        await notify_owner(f"👀 {client_card(r['chat_id']) or r['chat_id']} — 3 kundan beri javob kutayapti.")
                set_state("proactive_sent",today)
        except Exception as e: log.error("scheduler %s",type(e).__name__)
        await asyncio.sleep(30)

# ---------- Telegram ----------
class App:
    def __init__(self,client): self.client=client; self.panel=None; self.retries={}
    async def send(self,cid,text): await self.client.send_message(cid,text[:4000])
    async def notify(self,text,pending_id=None):
        if self.panel and await self.panel_notify(text,pending_id): return
        try: await self.client.send_message("me",text[:4000])
        except Exception: pass
    async def panel_notify(self,text,pending_id):
        if not self.panel or state("panel_chat")!="1": return False
        from telethon import Button
        btn=[[Button.inline(f"✅ #{pending_id}",f"ap:{pending_id}".encode()),
              Button.inline(f"❌ #{pending_id}",f"rj:{pending_id}".encode())]] if pending_id else None
        try: await self.panel.send_message(OWNER,text[:4000],buttons=btn); return True
        except Exception: return False
    async def deliver(self,cid,out,name=""):
        if isinstance(out,tuple) and out[0]=="deferred":
            if self.retries.get(cid,0)<5:
                self.retries[cid]=self.retries.get(cid,0)+1
                asyncio.create_task(self.retry(cid,out[1],name))
            return
        if out:
            self.retries.pop(cid,None); await self.send(cid,out)
    async def retry(self,cid,delay,name):
        await asyncio.sleep(delay+1)
        # oxirgi javobsiz xabarni qayta ishlaymiz
        r=one("SELECT content FROM msgs WHERE chat_id=? AND role='user' ORDER BY id DESC",(cid,))
        if r: await self.deliver(cid,await secretary_reply(cid,r["content"],name),name)
    async def handle(self,event):
        try:
            if not event.is_private: return
            text=(event.raw_text or "").strip()
            if event.out:
                if event.chat_id==OWNER and text:
                    await self.client.send_message("me",(await handle_command(text,self.send))[:4000])
                return
            sender=await event.get_sender()
            if not sender or getattr(sender,"bot",False) or sender.id==OWNER: return
            cid=event.chat_id; name=" ".join(filter(None,[getattr(sender,"first_name",None),getattr(sender,"last_name",None)]))
            touch_client(cid,name,getattr(sender,"username","") or "")
            if not allowed(cid) or paused(): return
            if ex("INSERT OR IGNORE INTO seen VALUES(?,?)",(cid,event.id)).rowcount==0: return
            # ovoz (4-daraja)
            if event.voice or event.audio:
                data=await event.download_media(file=bytes)
                text=await ai_transcribe(data)
                if not text: return
                text="[ovoz] "+text
            # rasm (2-daraja)
            elif event.photo:
                data=await event.download_media(file=bytes)
                try: desc=redact(await ai_vision(data,text))
                except AIError as e:
                    await notify_owner(f"⚠️ {name} ({cid}) rasm yubordi, vision ishlamadi ({e.kind}). O'zingiz ko'ring.")
                    await self.send(cid,"Rasmni hozir ko'ra olmadim, egasiga xabar berdim. Yozib yuborsangiz ham bo'ladi.")
                    return
                add_msg(cid,"user",f"[rasm] {text} | Tasvir: {desc}")
                await self.deliver(cid,await secretary_reply(cid,f"Mijoz rasm yubordi. Tasvir: {desc}. Izohi: {text}",name),name); return
            # fayl (2-daraja)
            elif event.document:
                fname=event.file.name or "fayl"
                if (event.file.size or 0)>MAX_FILE_MB*1024*1024:
                    await self.send(cid,f"Uzr, fayl {MAX_FILE_MB} MB dan katta ekan, qabul qila olmayman."); return
                data=await event.download_media(file=bytes)
                try: content=extract_text(fname,data)
                except ValueError:
                    await notify_owner(f"⚠️ {name} ({cid}) maxfiy/xavfli fayl yubordi: {fname}. Ochilmadi.")
                    await self.send(cid,"Bu faylni ocholmayman, egasiga xabar berdim."); return
                add_msg(cid,"user",f"[fayl {fname}] {trunc(content,1000)}")
                await self.deliver(cid,await secretary_reply(cid,f"Mijoz {fname} fayl yubordi. Mazmuni:\n{content}\nIzohi: {text}",name),name); return
            if not text: return
            add_msg(cid,"user",text)
            await self.deliver(cid,await secretary_reply(cid,text,name),name)
        except Exception as e: log.error("handle %s",type(e).__name__)
    # ---------- tugmali panel ----------
    def _btn(self,rows):
        from telethon import Button
        return [[Button.inline(t,d.encode()) for t,d in row] for row in rows]
    def _back(self,rows,to="menu"):
        return rows+[[("⬅️ Orqaga",f"s:{to}"),("🏠 Menyu","s:menu")]]
    async def screen(self,name,arg=""):
        H=handle_command; S=self.send
        if name=="menu":
            txt="🎛 Aizere paneli\n\n"+await H("/azstatus",S)
            rows=[[("▶️ Yoqish","c:resume"),("⏸ Pauza","c:pause")],
                  [("📝 Tasdiq navbati","s:pending"),("👥 Mijozlar","s:clients")],
                  [("✅ Vazifalar","s:tasks"),("⏰ Eslatmalar","s:remind")],
                  [("📅 Kalendar","s:calendar"),("🧠 Xotira","s:memory")],
                  [("📊 Kunlik xulosa","c:digest"),("🔍 Qidiruv","w:search")],
                  [("⚙️ Sozlamalar","s:settings"),("🛑 Favqulodda stop","s:stop")]]
            return txt,rows
        if name=="settings":
            rows=[[("🔐 Ruxsatlar (allowlist)","s:policy")],
                  [("📝 Tasdiq rejimi","s:approval")],
                  [("✍️ Promptlar","s:prompts")],
                  [("🔑 Kalit tekshiruvi","c:keycheck"),("📊 Holat","c:status")]]
            return "⚙️ Sozlamalar",self._back(rows)
        if name=="stop":
            return "🛑 Favqulodda to'xtatilsinmi? Aizere hech kimga javob bermaydi.",[
                [("🛑 Ha, to'xtat","c:stop")],[("⬅️ Yo'q, qaytish","s:menu")]]
        if name=="approval":
            cur=state("approval_mode","smart")
            rows=[[(("✅ " if cur==m else "")+m,f"c:approval {m}")] for m in ("auto","smart","strict","manual")]
            return f"📝 Tasdiq rejimi (hozir: {cur})",self._back(rows,"settings")
        if name=="pending":
            rows_db=q("SELECT * FROM pending WHERE status='pending' ORDER BY id LIMIT 10")
            txt=await H("/azpending",S); rows=[]
            for r in rows_db:
                rows.append([(f"✅ #{r['id']} yubor",f"ap:{r['id']}"),(f"❌ #{r['id']} rad et",f"rj:{r['id']}")])
            if len(rows_db)>1:
                rows.append([("✅ Hammasini yubor","c:queue approve all"),("❌ Hammasini rad et","c:queue reject all")])
            return "📝 Tasdiq navbati\n\n"+txt,self._back(rows)
        if name=="clients":
            rows_db=q("SELECT * FROM clients ORDER BY last_at DESC LIMIT 15"); rows=[]
            for r in rows_db:
                rows.append([((r["name"] or str(r["chat_id"]))[:30],f"s:client:{r['chat_id']}")])
            return "👥 Mijozlar" if rows else "👥 Hali mijoz yo'q.",self._back(rows)
        if name=="client":
            cid=int(arg); txt=client_card(cid) or "Topilmadi."
            rows=[[("✅ Ruxsat ber",f"c:allow {cid}"),("🚫 Blokla",f"c:deny {cid}")],
                  [("📄 Suhbat xulosasi",f"c:summary {cid}")]]
            return txt,self._back(rows,"clients")
        if name=="policy":
            rows_db=q("SELECT * FROM policy ORDER BY chat_id LIMIT 20"); rows=[]
            for r in rows_db:
                rows.append([(f"{'✅' if r['allowed'] else '🚫'} {r['chat_id']}",f"s:client:{r['chat_id']}")])
            rows.append([("➕ ID bilan ruxsat","w:allow"),("➖ ID bilan blok","w:deny")])
            return "🔐 Ruxsatlar. O'zgartirish uchun ID ni bosing.",self._back(rows,"settings")
        if name=="tasks":
            rows_db=q("SELECT * FROM tasks ORDER BY id DESC LIMIT 8"); rows=[[("➕ Yangi vazifa","w:task")]]
            for r in rows_db:
                if r["status"] in ("pending","failed","needs_review"):
                    rows.append([(f"▶️ #{r['id']} bajar",f"c:tasks run {r['id']}"),
                                 (f"✅ #{r['id']}",f"c:tasks done {r['id']}"),
                                 (f"❌ #{r['id']}",f"c:tasks cancel {r['id']}")])
            return "✅ Vazifalar\n\n"+await H("/aztasks",S),self._back(rows)
        if name=="remind":
            rows_db=q("SELECT * FROM reminders WHERE done=0 ORDER BY due LIMIT 10")
            rows=[[("➕ Yangi eslatma","w:remind")]]
            for r in rows_db: rows.append([(f"🗑 #{r['id']} o'chir",f"c:remind del {r['id']}")])
            return "⏰ Eslatmalar\n\n"+await H("/azremind",S),self._back(rows)
        if name=="calendar":
            rows_db=q("SELECT * FROM events WHERE at>=? ORDER BY at LIMIT 10",(time.time()-3600,))
            rows=[[("➕ Yangi uchrashuv","w:event")]]
            for r in rows_db: rows.append([(f"🗑 #{r['id']} o'chir",f"c:event del {r['id']}")])
            return "📅 Kalendar\n\n"+await H("/azcalendar",S),self._back(rows)
        if name=="memory":
            rows_db=q("SELECT * FROM memories ORDER BY id DESC LIMIT 10")
            rows=[[("➕ Xotiraga yoz","w:memory")]]
            for r in rows_db: rows.append([(f"🗑 #{r['id']} o'chir",f"c:memory del {r['id']}")])
            return "🧠 Xotira\n\n"+await H("/azmemory",S),self._back(rows)
        if name=="prompts":
            rows=[[(sc,f"s:prompt:{sc}")] for sc in DEFAULT_PROMPTS]
            return "✍️ Promptlar",self._back(rows,"settings")
        if name=="prompt":
            sc=arg
            rows=[[("✏️ Yangi variant taklif qil",f"w:prompt:{sc}")],
                  [("↩️ Oldingi versiyaga qayt",f"c:prompt rollback {sc}")]]
            return await H(f"/azprompt {sc}",S),self._back(rows,"prompts")
        return await self.screen("menu")
    WAIT_PROMPTS={
        "task":"✍️ Vazifani yozing:",
        "memory":"✍️ Xotiraga nima yozay?",
        "remind":"✍️ Eslatmani vaqt bilan yozing. Misol: ertaga 10 da mijozga yoz",
        "event":"✍️ Uchrashuvni vaqt bilan yozing. Misol: ertaga 15:00 uchrashuv",
        "search":"🔍 Nimani qidiray?",
        "allow":"✍️ Ruxsat beriladigan Telegram ID ni yozing:",
        "deny":"✍️ Bloklanadigan Telegram ID ni yozing:",
    }
    def wait_command(self,wait,text):
        if wait=="task": return f"/aztasks add {text}"
        if wait=="memory": return f"/azmemory add {text}"
        if wait=="remind": return f"/azremind {text}"
        if wait=="event": return f"/azevent add {text}"
        if wait=="search": return f"/azsearch {text}"
        if wait in ("allow","deny"): return f"/az{wait} {text.strip()}"
        if wait.startswith("prompt:"): return f"/azprompt propose {wait[7:]} {text}"
        return text
    async def panel_msg(self,event):
        if not event.is_private or event.sender_id!=OWNER: return
        text=(event.raw_text or "").strip()
        if text.split("@")[0] in ("/start","/panel","/menu"):
            set_state("panel_chat","1"); set_state("panel_wait","")
            txt,rows=await self.screen("menu")
            await event.respond(txt[:4000],buttons=self._btn(rows)); return
        wait=state("panel_wait")
        if wait and text and not text.startswith("/az"):
            set_state("panel_wait","")
            out=await handle_command(self.wait_command(wait,text),self.send)
            txt,rows=await self.screen("menu")
            await event.respond((out+"\n\n"+txt)[:4000],buttons=self._btn(rows)); return
        if text:
            out=await handle_command(text,self.send)
            txt,rows=await self.screen("menu")
            await event.respond((out+"\n\n"+txt)[:4000],buttons=self._btn(rows))
    async def panel_cb(self,event):
        if event.sender_id!=OWNER: return
        data=event.data.decode(); await event.answer()
        kind,_,arg=data.partition(":")
        try:
            if kind=="s":
                name,_,sub=arg.partition(":")
                txt,rows=await self.screen(name,sub)
                await event.edit(txt[:4000],buttons=self._btn(rows))
            elif kind=="w":
                set_state("panel_wait",arg)
                prompt=self.WAIT_PROMPTS.get(arg,f"✍️ {arg} prompti uchun yangi matnni yozing:")
                await event.edit(prompt,buttons=self._btn([[("⬅️ Bekor qilish","s:menu")]]))
            elif kind=="c":
                out=await handle_command("/az"+arg,self.send)
                txt,rows=await self.screen("menu")
                await event.edit((out+"\n\n"+txt)[:4000],buttons=self._btn(rows))
            elif kind in ("ap","rj"):
                out=await handle_command(f"/az{'approve' if kind=='ap' else 'reject'} {arg}",self.send)
                txt,rows=await self.screen("pending")
                await event.edit((out+"\n\n"+txt)[:4000],buttons=self._btn(rows))
        except Exception as e: log.error("panel_cb %s",type(e).__name__)

async def main_async():
    global app_ref
    from telethon import TelegramClient,events
    from telethon.sessions import StringSession
    client=TelegramClient(StringSession(SESSION),API_ID,API_HASH)
    await client.connect()
    if not await client.is_user_authorized(): raise SystemExit("Session yaroqsiz")
    me=await client.get_me()
    if int(me.id)!=OWNER: raise SystemExit("Session egasi OWNER_TELEGRAM_ID bilan mos emas")
    ex("UPDATE tasks SET status='needs_review' WHERE status='running'")
    app=App(client); app_ref=app
    client.add_event_handler(app.handle,events.NewMessage())
    if BOT_TOKEN:
        try:
            bot=TelegramClient(StringSession(),API_ID,API_HASH)
            await bot.start(bot_token=BOT_TOKEN); app.panel=bot
            bot.add_event_handler(app.panel_msg,events.NewMessage(incoming=True))
            bot.add_event_handler(app.panel_cb,events.CallbackQuery())
            log.info("Panel bot yoqildi")
        except Exception as e: log.error("panel %s",type(e).__name__)
    asyncio.create_task(scheduler())
    log.info("Aizere ishga tushdi. Holat: %s","PAUSED" if paused() else "ACTIVE")
    await client.run_until_disconnected()

# ---------- REST API (4-daraja, mobil ilova uchun) ----------
_started=False; _slock=threading.Lock()
def _start():
    global _started
    with _slock:
        if _started: return
        _started=True
    if not all([API_ID,API_HASH,SESSION,OWNER,GROQ_KEY]):
        print("Konfiguratsiya yetishmayapti (.env)",flush=True); return
    asyncio.run(main_async())
def app(environ,start_response):
    if not _started: threading.Thread(target=_start,daemon=True).start()
    path=environ.get("PATH_INFO","/")
    def reply(code,obj):
        body=json.dumps(obj,ensure_ascii=False).encode()
        start_response(code,[("Content-Type","application/json; charset=utf-8")]); return [body]
    if path.startswith("/api/"):
        if not API_TOKEN: return reply("403 Forbidden",{"error":"API o'chiq"})
        if environ.get("HTTP_AUTHORIZATION")!=f"Bearer {API_TOKEN}":
            return reply("401 Unauthorized",{"error":"token xato"})
        if path=="/api/status":
            return reply("200 OK",{"paused":paused(),"model":MODEL,
                "pending":one("SELECT COUNT(*) c FROM pending WHERE status='pending'")["c"]})
        if path=="/api/tasks":
            return reply("200 OK",{"tasks":[dict(r) for r in q("SELECT id,title,status FROM tasks ORDER BY id DESC LIMIT 50")]})
        if path=="/api/chat" and environ.get("REQUEST_METHOD")=="POST":
            try:
                n=int(environ.get("CONTENT_LENGTH") or 0)
                data=json.loads(environ["wsgi.input"].read(n) or b"{}")
                out=asyncio.run(ai_complete([{"role":"system","content":get_prompt("global")},
                    {"role":"user","content":str(data.get("text",""))[:4000]}],max_tokens=700))
                return reply("200 OK",{"reply":redact(out)})
            except Exception as e: return reply("500 Internal Server Error",{"error":type(e).__name__})
        return reply("404 Not Found",{"error":"yo'q"})
    start_response("200 OK",[("Content-Type","text/plain")]); return [b"Aizere ishlayapti"]

if __name__=="__main__":
    _start()
