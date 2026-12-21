#!/usr/bin/env python3
"""AZCC — Aizere Control Center. Shaxsiy AI Telegram kotib + boshqaruv markazi, bitta faylda.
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
TAVILY=g("TAVILY_API_KEY"); BOT_TOKEN=g("BOT_TOKEN"); API_TOKEN=g("API_TOKEN").strip()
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
        ex("INSERT INTO prompts(scope,version,content,status) VALUES(?,1,?,'active')",(sc,content))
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
    ex("""INSERT INTO clients(chat_id,name,username,first_at,last_at,topics,notes,cnt) VALUES(?,?,?,?,?,'','',1) ON CONFLICT(chat_id) DO UPDATE SET
        name=COALESCE(NULLIF(excluded.name,''),clients.name),
        username=COALESCE(NULLIF(excluded.username,''),clients.username),
        last_at=excluded.last_at,cnt=clients.cnt+1""",(cid,name,username,now,now))
def client_card(cid):
    r=one("SELECT * FROM clients WHERE chat_id=?",(cid,))
    if not r: return ""
    return (f"Mijoz: {r['name'] or cid} (@{r['username'] or '-'}), xabarlar {r['cnt']}, "
            f"oxirgi {datetime.fromtimestamp(r['last_at'],TZ).strftime('%d.%m %H:%M')}"
            +(f", mavzular: {r['topics']}" if r["topics"] else ""))
def add_msg(cid,role,content):
    try: return log_msg(cid,role,content)
    except Exception: return ex("INSERT INTO msgs(chat_id,role,content,ts) VALUES(?,?,?,?)",(cid,role,redact(content),time.time()))
def history(cid,n=12,conv_id=0):
    if conv_id:
        rows=q("SELECT role,content FROM msgs WHERE conv_id=? ORDER BY id DESC LIMIT ?",(conv_id,n))
    else:
        try: rows=q("SELECT role,content FROM msgs WHERE chat_id=? AND project_id=? ORDER BY id DESC LIMIT ?",(cid,active_pid(),n))
        except Exception: rows=q("SELECT role,content FROM msgs WHERE chat_id=? ORDER BY id DESC LIMIT ?",(cid,n))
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
    mems=q("SELECT content FROM memories WHERE scope='common' OR project_id=? ORDER BY pinned DESC,id DESC LIMIT 8",(active_pid(),))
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
        if not contains_secret(t): ex("INSERT INTO tasks(title,detail,ts,scope,project_id) VALUES(?,?,?,'project',?)",(t.strip(),f"chat {cid}",time.time(),active_pid()))
    reply=redact(re.sub(r"\[\[.*?\]\]","",raw,flags=re.S).strip())
    if not reply: return None
    mode=state("approval_mode","smart")
    reason=None
    if contains_secret(raw): reason="maxfiy ma'lumot"
    elif mode=="strict" and SENSITIVE.search(text+" "+reply): reason="sezgir mavzu"
    elif mode=="smart" and (SENSITIVE.search(reply) or approval): reason="javobda sezgir mavzu"
    elif mode=="manual": reason="manual rejim"
    if reason:
        pid=ex("INSERT INTO pending(chat_id,orig,draft,reason,ts,project_id) VALUES(?,?,?,?,?,?)",
               (cid,trunc(text,1000),reply,reason,time.time(),active_pid())).lastrowid
        journal("pending",f"{name or cid} tasdiq kutayapti: {trunc(text,150)}",cid)
        await notify_owner(f"📝 Tasdiq #{pid} ({reason})\n{name or client_name(cid)}\nXabar: {trunc(text,400)}\n\nJavob:\n{trunc(reply,700)}",pid)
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

async def handle_command(text,send,conv_id=0,source="telegram"):
    t=text.strip(); low=t.lower()
    if not low.startswith("/az"):
        if "hisobotni beraver" in low or low.strip() in ("hisobotni ber","hisobot beraver"):
            r=deliver_report()
            return r["content"] if r else "Tayyor hisobot yo'q. 21:30 da tayyor bo'ladi."
        if "eslat" in low and parse_when(t):
            due=parse_when(t); clean=re.sub(r"(?i)\beslat\w*\b","",t).strip(" ,.")
            scope="common" if "umumiy" in low else "project"
            rid=ex("INSERT INTO reminders(text,due,scope,project_id) VALUES(?,?,?,?)",(clean[:500],due.timestamp(),scope,active_pid())).lastrowid
            return f"⏰ Eslatma #{rid} ({scope}): {due.strftime('%d.%m %H:%M')} — {clean}"
        if not conv_id: conv_id=get_conv("telegram_owner" if source=="telegram" else "owner_topic",OWNER,"Telegram" if source=="telegram" else "Asosiy")
        log_msg(OWNER,"user",t,source=source,conv_id=conv_id)
        try:
            ctx=retrieval_context(t)
            out=redact(await ai_complete([{"role":"system","content":get_prompt("global")+"\n\n"+get_prompt("chat")+
                "\n\nSen AZCC orqali hamma suhbat va jurnalni ko'rasan. Quyidagi yozuvlarga tayanib javob ber, yozuvda bo'lmasa topilmadi de, o'ylab topma.\n\n"+ctx}]
                +history(OWNER,conv_id=conv_id),max_tokens=900))
        except AIError as e: return f"AI xatosi: {e.kind}"
        log_msg(OWNER,"assistant",out,source=source,conv_id=conv_id)
        asyncio.create_task(auto_memory(t,"common","suhbat"))
        return out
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
        if cmd=="report":
            if rest=="build":
                r=await build_report(); return f"📊 {r['date']} sana uchun hisobot tayyor."
            r=deliver_report(); return r["content"] if r else "Tayyor hisobot yo'q."
        if cmd=="archive":
            try: return "🗄 Yuborildi: "+await send_archive(rest or "daily")
            except Exception as e: return f"Arxiv xatosi: {e}"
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
            if parts[0]=="set" and len(parts)==3:
                sc,content=parts[1],parts[2]
                if contains_secret(content): return "Promptda secret bo'lmasin."
                v=(one("SELECT COALESCE(MAX(version),0) m FROM prompts WHERE scope=?",(sc,))["m"])+1
                ex("UPDATE prompts SET status='superseded' WHERE scope=? AND status='active'",(sc,))
                ex("INSERT INTO prompts(scope,version,content,status) VALUES(?,?,?,'active')",(sc,v,content))
                return f"✅ {sc} prompti darrov kuchga kirdi v{v}"
            if parts[0]=="propose" and len(parts)==3:
                sc,content=parts[1],parts[2]
                if contains_secret(content): return "Promptda secret bo'lmasin."
                v=(one("SELECT COALESCE(MAX(version),0) m FROM prompts WHERE scope=?",(sc,))["m"])+1
                ex("INSERT INTO prompts(scope,version,content,status) VALUES(?,?,?,'proposed')",(sc,v,content)); return f"Taklif v{v}. /azprompt approve {sc} {v}"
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
            for r in q("SELECT * FROM reminders WHERE done=0 AND due<=? AND (scope='common' OR project_id=?)",(time.time(),active_pid())):
                if r["repeat"]:
                    delta={"daily":86400,"weekly":604800,"monthly":2592000}.get(r["repeat"],0)
                    ex("UPDATE reminders SET due=due+? WHERE id=?",(delta,r["id"])) if delta else ex("UPDATE reminders SET done=1 WHERE id=?",(r["id"],))
                else: ex("UPDATE reminders SET done=1 WHERE id=?",(r["id"],))
                await notify_owner(f"⏰ Eslatma #{r['id']} ({r['scope']}): {r['text']}")
            for r in q("SELECT * FROM events WHERE reminded=0 AND at-3600<=? AND at>=? AND (scope='common' OR project_id=?)",(time.time(),time.time()-600,active_pid())):
                ex("UPDATE events SET reminded=1 WHERE id=?",(r["id"],))
                await notify_owner(f"📅 1 soatdan keyin: {r['title']} ({datetime.fromtimestamp(r['at'],TZ).strftime('%H:%M')})")
            now=datetime.now(TZ); today=now.strftime("%Y-%m-%d")
            if now.hour==21 and now.minute>=30 and state("report_ready_sent")!=today:
                set_state("report_ready_sent",today)
                r=await build_report(today)
                if app_ref and app_ref.panel and state("panel_chat")=="1":
                    from telethon import Button
                    await app_ref.panel.send_message(OWNER,
                        f"📊 {now.strftime('%d.%m.%Y')} sana uchun hisobot tayyor.",
                        buttons=[[Button.inline("Hisobotni beraver",f"report:{today}".encode())]])
                else:
                    await notify_owner(f"📊 {now.strftime('%d.%m.%Y')} sana uchun hisobot tayyor.")
                try: await send_archive("daily")
                except Exception as e: await notify_owner(f"⚠️ Kunlik arxiv ketmadi: {e}")
                import calendar as _cal
                if now.day==_cal.monthrange(now.year,now.month)[1]:
                    try: await send_archive("monthly")
                    except Exception as e: await notify_owner(f"⚠️ Oylik arxiv ketmadi: {e}")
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
                elif text and event.chat_id and event.chat_id!=OWNER:
                    log_msg(event.chat_id,"owner",text,source="telegram",sender=OWNER_NAME)
                return
            sender=await event.get_sender()
            if not sender or getattr(sender,"bot",False) or sender.id==OWNER: return
            cid=event.chat_id; name=" ".join(filter(None,[getattr(sender,"first_name",None),getattr(sender,"last_name",None)]))
            touch_client(cid,name,getattr(sender,"username","") or "")
            if not allowed(cid) or paused():
                if text and ex("INSERT OR IGNORE INTO seen VALUES(?,?)",(cid,event.id)).rowcount:
                    log_msg(cid,"user",text,source="telegram",sender=name,status="unanswered")
                    journal("incoming",f"{name or cid} yozdi: {trunc(text,200)}",cid)
                    if not allowed(cid):
                        await notify_owner(f"👤 Yangi mijoz {name} (@{getattr(sender,'username','') or '-'}):\n{trunc(text,300)}\nRuxsat: /azallow {cid}")
                return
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
            log_msg(cid,"user",text,source="telegram",sender=name)
            journal("incoming",f"{name or cid} yozdi: {trunc(text,200)}",cid)
            asyncio.create_task(auto_memory(text,"project","mijoz suhbat"))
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
            return "🎛 AZCC — Aizere Control Center\n\n"+await H("/azstatus",S),[
              [("▶️ Yoqish","c:resume"),("⏸ Pauza","c:pause")],
              [("📝 Tasdiq navbati","s:pending"),("👥 Mijozlar","s:clients")],
              [("✅ Vazifalar","s:tasks"),("⏰ Eslatmalar","s:remind")],
              [("📅 Kalendar","s:calendar"),("🧠 Xotira","s:memory")],
              [("📊 Kunlik xulosa","c:digest"),("🔍 Qidiruv","w:search")],
              [("⚙️ Sozlamalar","s:settings"),("🛑 Favqulodda stop","s:stop")]]
        if name=="settings":
            return "⚙️ Sozlamalar",self._back([
              [("🔐 Ruxsatlar (allowlist)","s:policy")],[("📝 Tasdiq rejimi","s:approval")],
              [("✍️ Promptlar","s:prompts")],
              [("🔑 Kalit tekshiruvi","c:keycheck"),("📊 Holat","c:status")]])
        if name=="stop":
            return "🛑 Favqulodda to'xtatilsinmi?",[[("🛑 Ha, to'xtat","c:stop")],[("⬅️ Yo'q","s:menu")]]
        if name=="approval":
            cur=state("approval_mode","smart")
            return f"📝 Tasdiq rejimi (hozir: {cur})",self._back(
              [[(("✅ " if cur==m else "")+m,f"c:approval {m}")] for m in ("auto","smart","strict","manual")],"settings")
        if name=="pending":
            rows_db=q("SELECT * FROM pending WHERE status='pending' ORDER BY id LIMIT 10"); rows=[]
            for r in rows_db:
                rows.append([(f"✅ #{r['id']} yubor",f"ap:{r['id']}"),(f"❌ #{r['id']} rad et",f"rj:{r['id']}")])
            if len(rows_db)>1:
                rows.append([("✅ Hammasini yubor","c:queue approve all"),("❌ Hammasini rad et","c:queue reject all")])
            return "📝 Tasdiq navbati\n\n"+await H("/azpending",S),self._back(rows)
        if name=="clients":
            rows=[[((r["name"] or str(r["chat_id"]))[:30],f"s:client:{r['chat_id']}")]
                  for r in q("SELECT * FROM clients ORDER BY last_at DESC LIMIT 15")]
            return ("👥 Mijozlar" if rows else "👥 Hali mijoz yo'q."),self._back(rows)
        if name=="client":
            cid=int(arg)
            return client_card(cid) or "Topilmadi.",self._back([
              [("✅ Ruxsat ber",f"c:allow {cid}"),("🚫 Blokla",f"c:deny {cid}")],
              [("📄 Suhbat xulosasi",f"c:summary {cid}")]],"clients")
        if name=="policy":
            rows=[[(f"{'✅' if r['allowed'] else '🚫'} {r['chat_id']}",f"s:client:{r['chat_id']}")]
                  for r in q("SELECT * FROM policy ORDER BY chat_id LIMIT 20")]
            rows.append([("➕ ID bilan ruxsat","w:allow"),("➖ ID bilan blok","w:deny")])
            return "🔐 Ruxsatlar. O'zgartirish uchun ID ni bosing.",self._back(rows,"settings")
        if name=="tasks":
            rows=[[("➕ Yangi vazifa","w:task")]]
            for r in q("SELECT * FROM tasks ORDER BY id DESC LIMIT 8"):
                if r["status"] in ("pending","failed","needs_review"):
                    rows.append([(f"▶️ #{r['id']} bajar",f"c:tasks run {r['id']}"),
                                 (f"✅ #{r['id']}",f"c:tasks done {r['id']}"),
                                 (f"❌ #{r['id']}",f"c:tasks cancel {r['id']}")])
            return "✅ Vazifalar\n\n"+await H("/aztasks",S),self._back(rows)
        if name=="remind":
            rows=[[("➕ Yangi eslatma","w:remind")]]+[
              [(f"🗑 #{r['id']} o'chir",f"c:remind del {r['id']}")]
              for r in q("SELECT * FROM reminders WHERE done=0 ORDER BY due LIMIT 10")]
            return "⏰ Eslatmalar\n\n"+await H("/azremind",S),self._back(rows)
        if name=="calendar":
            rows=[[("➕ Yangi uchrashuv","w:event")]]+[
              [(f"🗑 #{r['id']} o'chir",f"c:event del {r['id']}")]
              for r in q("SELECT * FROM events WHERE at>=? ORDER BY at LIMIT 10",(time.time()-3600,))]
            return "📅 Kalendar\n\n"+await H("/azcalendar",S),self._back(rows)
        if name=="memory":
            rows=[[("➕ Xotiraga yoz","w:memory")]]+[
              [(f"🗑 #{r['id']} o'chir",f"c:memory del {r['id']}")]
              for r in q("SELECT * FROM memories ORDER BY id DESC LIMIT 10")]
            return "🧠 Xotira\n\n"+await H("/azmemory",S),self._back(rows)
        if name=="prompts":
            return "✍️ Promptlar",self._back([[(sc,f"s:prompt:{sc}")] for sc in DEFAULT_PROMPTS],"settings")
        if name=="prompt":
            return await H(f"/azprompt {arg}",S),self._back([
              [("✏️ Yangi variant taklif qil",f"w:prompt:{arg}")],
              [("↩️ Oldingi versiyaga qayt",f"c:prompt rollback {arg}")]],"prompts")
        return await self.screen("menu")
    WAIT_PROMPTS={"task":"✍️ Vazifani yozing:","memory":"✍️ Xotiraga nima yozay?",
        "remind":"✍️ Eslatmani vaqt bilan yozing. Misol: ertaga 10 da mijozga yoz",
        "event":"✍️ Uchrashuvni vaqt bilan yozing. Misol: ertaga 15:00 uchrashuv",
        "search":"🔍 Nimani qidiray?","allow":"✍️ Ruxsat beriladigan Telegram ID ni yozing:",
        "deny":"✍️ Bloklanadigan Telegram ID ni yozing:"}
    def wait_command(self,wait,text):
        m={"task":f"/aztasks add {text}","memory":f"/azmemory add {text}",
           "remind":f"/azremind {text}","event":f"/azevent add {text}",
           "search":f"/azsearch {text}"}
        if wait in m: return m[wait]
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
        elif text:
            out=await handle_command(text,self.send)
        else: return
        txt,rows=await self.screen("menu")
        await event.respond((out+"\n\n"+txt)[:4000],buttons=self._btn(rows))
    async def panel_cb(self,event):
        if event.sender_id!=OWNER: return
        data=event.data.decode(); await event.answer()
        kind,_,arg=data.partition(":")
        try:
            if kind=="s":
                name,_,sub=arg.partition(":"); txt,rows=await self.screen(name,sub)
                await event.edit(txt[:4000],buttons=self._btn(rows))
            elif kind=="w":
                set_state("panel_wait",arg)
                await event.edit(self.WAIT_PROMPTS.get(arg,f"✍️ {arg} prompti uchun yangi matnni yozing:"),
                                 buttons=self._btn([[("⬅️ Bekor qilish","s:menu")]]))
            elif kind=="c":
                out=await handle_command("/az"+arg,self.send); txt,rows=await self.screen("menu")
                await event.edit((out+"\n\n"+txt)[:4000],buttons=self._btn(rows))
            elif kind=="report":
                r=deliver_report(arg)
                await event.respond((r["content"] if r else "Tayyor hisobot yo'q.")[:4000])
            elif kind in ("ap","rj"):
                out=await handle_command(f"/az{'approve' if kind=='ap' else 'reject'} {arg}",self.send)
                txt,rows=await self.screen("pending")
                await event.edit((out+"\n\n"+txt)[:4000],buttons=self._btn(rows))
        except Exception as e: log.error("panel_cb %s",type(e).__name__)

async def main_async():
    global app_ref, LOOP
    LOOP=asyncio.get_running_loop()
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

# ---------- AZCC: Aizere Control Center qatlami ----------
ARCHIVE_PASSWORD=g("ARCHIVE_PASSWORD")
def _cols(t): return [r[1] for r in q(f"PRAGMA table_info({t})")]
def _addcol(t,c,decl):
    if c not in _cols(t): ex(f"ALTER TABLE {t} ADD COLUMN {c} {decl}")
def init_azcc():
    for t,c,d in [("tasks","scope","TEXT DEFAULT 'project'"),("tasks","project_id","INTEGER DEFAULT 1"),
        ("reminders","scope","TEXT DEFAULT 'project'"),("reminders","project_id","INTEGER DEFAULT 1"),
        ("reminders","repeat","TEXT DEFAULT ''"),("events","scope","TEXT DEFAULT 'project'"),
        ("events","project_id","INTEGER DEFAULT 1"),("memories","scope","TEXT DEFAULT 'common'"),
        ("memories","project_id","INTEGER DEFAULT 1"),("memories","source","TEXT DEFAULT 'manual'"),
        ("memories","pinned","INTEGER DEFAULT 0"),("msgs","project_id","INTEGER DEFAULT 1"),
        ("msgs","conv_id","INTEGER DEFAULT 0"),("msgs","source","TEXT DEFAULT 'telegram'"),
        ("msgs","sender","TEXT DEFAULT ''"),("msgs","status","TEXT DEFAULT 'sent'"),
        ("pending","project_id","INTEGER DEFAULT 1"),("pending","edited","TEXT DEFAULT ''"),
        ("prompts","project_id","INTEGER DEFAULT 0"),("clients","summary","TEXT DEFAULT ''")]:
        _addcol(t,c,d)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS projects(id INTEGER PRIMARY KEY,name TEXT,created REAL,last_used REAL);
    CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY,project_id INTEGER DEFAULT 1,
        kind TEXT,chat_id INTEGER DEFAULT 0,title TEXT,created REAL,updated REAL);
    CREATE TABLE IF NOT EXISTS journal(id INTEGER PRIMARY KEY,project_id INTEGER DEFAULT 1,
        type TEXT,chat_id INTEGER DEFAULT 0,text TEXT,ts REAL);
    CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY,date TEXT,project_id INTEGER DEFAULT 1,
        content TEXT,status TEXT DEFAULT 'ready',created REAL,delivered REAL);
    CREATE INDEX IF NOT EXISTS idx_msgs_chat ON msgs(chat_id,project_id,id);
    CREATE INDEX IF NOT EXISTS idx_msgs_conv ON msgs(conv_id,id);
    CREATE INDEX IF NOT EXISTS idx_journal_ts ON journal(ts);
    """)
    if not one("SELECT 1 FROM projects WHERE id=1"):
        ex("INSERT INTO projects VALUES(1,'Asosiy loyiha',?,?)",(time.time(),time.time()))
    if not state("active_project"): set_state("active_project","1")
    # hisobot prompti
    DEFAULT_PROMPTS.setdefault("report","Kunlik hisobot yoz: muhim voqealar, javob kutayotganlar, xavf va kechikishlar, ertangi ustuvorlar, qaror kerak joylar. Faqat berilgan jurnal faktlariga tayan, o'ylab topma. Qisqa, aniq, siz deb yoz.")
    if not one("SELECT 1 FROM prompts WHERE scope='report'"):
        ex("INSERT INTO prompts(scope,version,content,status,project_id) VALUES('report',1,?,'active',0)",(DEFAULT_PROMPTS["report"],))
def active_pid():
    try: return int(state("active_project","1"))
    except Exception: return 1
def journal(type_,text,cid=0,pid=None):
    ex("INSERT INTO journal(project_id,type,chat_id,text,ts) VALUES(?,?,?,?,?)",
       (pid or active_pid(),type_,cid,redact(trunc(text,1000)),time.time()))
def get_conv(kind,chat_id=0,title="",pid=None):
    pid=pid or active_pid()
    r=one("SELECT * FROM conversations WHERE kind=? AND chat_id=? AND project_id=? ORDER BY id LIMIT 1",(kind,chat_id,pid)) if kind!="owner_topic" else None
    if r: return r["id"]
    return ex("INSERT INTO conversations(project_id,kind,chat_id,title,created,updated) VALUES(?,?,?,?,?,?)",
              (pid,kind,chat_id,title or kind,time.time(),time.time())).lastrowid
def log_msg(cid,role,content,source="telegram",sender="",status="sent",conv_id=0):
    if not conv_id:
        if cid==OWNER: conv_id=get_conv("telegram_owner" if source=="telegram" else "owner_topic",OWNER,"Telegram" if source=="telegram" else "Asosiy")
        else: conv_id=get_conv("client",cid,sender)
    mid=ex("INSERT INTO msgs(chat_id,role,content,ts,project_id,conv_id,source,sender,status) VALUES(?,?,?,?,?,?,?,?,?)",
        (cid,role,redact(content),time.time(),active_pid(),conv_id,source,sender,status)).lastrowid
    ex("UPDATE conversations SET updated=? WHERE id=?",(time.time(),conv_id))
    return mid
def client_name(cid):
    r=one("SELECT name,username FROM clients WHERE chat_id=?",(cid,))
    if r and r["name"]: return r["name"]
    if r and r["username"]: return "@"+r["username"]
    return str(cid)
def find_clients(query):
    query=(query or "").strip().lower()
    rows=q("SELECT * FROM clients ORDER BY last_at DESC")
    if not query: return []
    scored=[]
    for r in rows:
        name=(r["name"] or "").lower(); user=(r["username"] or "").lower()
        score=0
        if str(r["chat_id"]) in query: score=100
        if user and user in query: score=90
        if name and name in query: score=80
        else:
            words=[w for w in re.split(r"\W+",name) if len(w)>2]
            score=max(score,sum(30 for w in words if w in query))
        if score: scored.append((score,r))
    return [r for _,r in sorted(scored,key=lambda x:-x[0])[:5]]
def client_history_text(cid,n=20,pid=None):
    rows=q("SELECT * FROM msgs WHERE chat_id=? AND project_id=? ORDER BY id DESC LIMIT ?",(cid,pid or active_pid(),n))
    lines=[]
    for r in reversed(rows):
        who={"user":client_name(cid),"assistant":"Aizere","owner":OWNER_NAME}.get(r["role"],r["role"])
        lines.append(f"[{datetime.fromtimestamp(r['ts'],TZ).strftime('%d.%m %H:%M')}] {who}: {r['content']}")
    pend=q("SELECT * FROM pending WHERE chat_id=? AND status='pending'",(cid,))
    for p in pend: lines.append(f"[tasdiq kutayapti, hali yuborilmadi] Aizere loyihasi: {p['edited'] or p['draft']}")
    return "\n".join(lines)
def recent_activity(hours=24):
    since=time.time()-hours*3600
    rows=q("SELECT * FROM journal WHERE ts>=? ORDER BY id DESC LIMIT 30",(since,))
    pend=one("SELECT COUNT(*) c FROM pending WHERE status='pending'")["c"]
    lines=[f"Tasdiq kutmoqda: {pend}"]
    for r in reversed(rows): lines.append(f"- {datetime.fromtimestamp(r['ts'],TZ).strftime('%H:%M')} {r['type']}: {r['text'][:200]}")
    return "\n".join(lines)
RECALL_WORDS=("nima yozdi","nima dedi","nima degan","yozgan","degandi","suhbat","tarix","eslaysan","eslab","kim yozdi","javob berding","nima javob")
def retrieval_context(text):
    parts=["So'nggi faollik:\n"+recent_activity()]
    clients=find_clients(text)
    low=text.lower()
    if clients and (any(w in low for w in RECALL_WORDS) or len(text)<80):
        for c in clients[:2]:
            hist=client_history_text(c["chat_id"])
            parts.append(f"Mijoz {c['name'] or c['chat_id']} (@{c['username'] or '-'}) yozishmasi:\n{hist or 'Yozishma topilmadi.'}")
    elif any(w in low for w in RECALL_WORDS):
        # kalit so'z qidiruv
        words=[w for w in re.split(r"\W+",low) if len(w)>3 and w not in ("nima","yozdi","dedi","qanday")]
        for w in words[:3]:
            rows=q("SELECT * FROM msgs WHERE content LIKE ? AND project_id=? ORDER BY id DESC LIMIT 8",("%"+w+"%",active_pid()))
            if rows:
                parts.append("Qidiruv natijasi '"+w+"':\n"+"\n".join(
                    f"[{datetime.fromtimestamp(r['ts'],TZ).strftime('%d.%m %H:%M')}] {client_name(r['chat_id']) if r['chat_id']!=OWNER else 'Siz/Aizere'} ({r['role']}): {r['content'][:300]}" for r in reversed(rows)))
                break
    return "\n\n".join(parts)
SENSITIVE_MEM=re.compile(r"(parol|password|token|api[_ ]?key|karta|card|cvv|otp|pin)\b",re.I)
def save_memory(content,scope="common",source="auto",cid=0):
    raw=content.strip()
    if contains_secret(raw) or SENSITIVE_MEM.search(raw): return None
    content=redact(raw)
    if not content or len(content)<4: return None
    pid=active_pid()
    dup=one("SELECT id FROM memories WHERE lower(content)=lower(?) AND scope=?",(content,scope))
    if dup: return dup["id"]
    # o'xshash eski yozuvni yangilash: birinchi 4 so'z bir xil bo'lsa
    key=" ".join(content.lower().split()[:4])
    for r in q("SELECT * FROM memories WHERE scope=? ORDER BY id DESC LIMIT 100",(scope,)):
        if " ".join(r["content"].lower().split()[:4])==key:
            ex("UPDATE memories SET content=?,source=?,ts=? WHERE id=?",(content,source,time.time(),r["id"])); return r["id"]
    return ex("INSERT INTO memories(content,ts,scope,project_id,source) VALUES(?,?,?,?,?)",
              (content,time.time(),scope,pid,source)).lastrowid
async def auto_memory(text,scope="common",source="suhbat"):
    if contains_secret(text): return []
    saved=[]
    m=re.search(r"(?i)eslab qol[:\s]+(.{4,300})",text)
    if m:
        i=save_memory(m.group(1),scope,source)
        if i: saved.append(i)
        return saved
    if len(text)<25: return []
    try:
        out=await ai_complete([{"role":"system","content":"Matndan uzoq muddat eslab qolishga arziydigan faktlarni ajrat: ism, odat, loyiha fakti, kelishuv. Maxfiy ma'lumot yozma. Har fakt alohida qatorda, fakt bo'lmasa YOQ deb yoz."},
            {"role":"user","content":text[:2000]}],max_tokens=200)
    except AIError: return []
    if out.strip().upper().startswith("YOQ"): return []
    for line in out.splitlines():
        line=line.strip(" -•")
        if len(line)>8:
            i=save_memory(line,scope,source)
            if i: saved.append(i)
    if saved: journal("memory",f"{len(saved)} ta yangi xotira yozildi")
    return saved
def rebuild_summary(cid):
    rows=q("SELECT role,content FROM msgs WHERE chat_id=? AND project_id=? ORDER BY id DESC LIMIT 30",(cid,active_pid()))
    if not rows:
        ex("UPDATE clients SET summary='',topics='' WHERE chat_id=?",(cid,)); return ""
    text="; ".join(r["content"][:120] for r in reversed(rows) if r["role"]=="user")[:600]
    ex("UPDATE clients SET summary=? WHERE chat_id=?",(text,cid)); return text
# ---------- hisobot ----------
def report_data(date_str):
    day=datetime.strptime(date_str,"%Y-%m-%d").replace(tzinfo=TZ)
    start=day.timestamp(); end=start+86400
    pid=active_pid()
    msgs=q("SELECT * FROM msgs WHERE ts>=? AND ts<? AND project_id=? ORDER BY id",(start,end,pid))
    lines=[f"Sana: {date_str}",f"Faol loyiha: {(one('SELECT name FROM projects WHERE id=?',(pid,)) or {'name':pid})['name']}"]
    by={}
    for r in msgs:
        if r["chat_id"]!=OWNER: by.setdefault(r["chat_id"],[]).append(r)
    for cid,rs in by.items():
        lines.append(f"\n{client_name(cid)}: {len(rs)} xabar")
        for r in rs[-6:]: lines.append(f"  {r['role']}: {r['content'][:250]}")
    pend=q("SELECT * FROM pending WHERE status='pending' AND project_id=?",(pid,))
    lines.append(f"\nTasdiq kutmoqda: {len(pend)}")
    for p in pend: lines.append(f"  {client_name(p['chat_id'])}: {p['orig'][:200]}")
    for label,sql in [("Vazifalar","SELECT * FROM tasks WHERE status IN ('pending','running','needs_review') AND (scope='common' OR project_id=?)"),
                      ("Eslatmalar","SELECT * FROM reminders WHERE done=0 AND (scope='common' OR project_id=?) ORDER BY due"),
                      ("Uchrashuvlar","SELECT * FROM events WHERE at>=? AND (scope='common' OR project_id=?) ORDER BY at")]:
        rows=q(sql,(start,pid)) if label=="Uchrashuvlar" else q(sql,(pid,))
        lines.append(f"\n{label}:")
        for r in rows[:15]:
            t=r["title"] if "title" in r.keys() else r["text"]
            lines.append(f"  [{r['scope']}] {t}")
    mems=q("SELECT * FROM memories WHERE ts>=? AND ts<?",(start,end))
    if mems: lines.append("\nBugun yozilgan xotiralar:\n"+"\n".join("- "+m["content"] for m in mems))
    jr=q("SELECT * FROM journal WHERE ts>=? AND ts<? ORDER BY id",(start,end))
    if jr: lines.append("\nJurnal:\n"+"\n".join(f"- {r['type']}: {r['text'][:200]}" for r in jr[-30:]))
    return "\n".join(lines)
async def build_report(date_str=None):
    date_str=date_str or datetime.now(TZ).strftime("%Y-%m-%d")
    existing=one("SELECT * FROM reports WHERE date=? ORDER BY id DESC",(date_str,))
    if existing and existing["status"]=="ready": return existing
    data=report_data(date_str)
    try:
        content=redact(await ai_complete([{"role":"system","content":get_prompt("global")+"\n"+get_prompt("report")},
            {"role":"user","content":data}],max_tokens=1200))
    except AIError:
        content="📊 "+date_str+" hisobot\n\n"+data
    rid=ex("INSERT INTO reports(date,project_id,content,status,created) VALUES(?,?,?,'ready',?)",
           (date_str,active_pid(),content,time.time())).lastrowid
    journal("report",f"{date_str} hisoboti tayyor")
    return one("SELECT * FROM reports WHERE id=?",(rid,))
def deliver_report(date_str=None):
    r=one("SELECT * FROM reports WHERE status='ready'"+(" AND date=?" if date_str else "")+" ORDER BY date DESC",
          (date_str,) if date_str else ())
    if not r: return None
    ex("UPDATE reports SET status='delivered',delivered=? WHERE id=?",(time.time(),r["id"]))
    return r
# ---------- arxiv ----------
def _history_export(since=0,pid=None):
    pid=pid or active_pid()
    rows=q("SELECT * FROM msgs WHERE ts>=? AND project_id=? ORDER BY id",(since,pid))
    out=[]
    for r in rows:
        who=client_name(r["chat_id"]) if r["chat_id"]!=OWNER else OWNER_NAME
        out.append(f"[{datetime.fromtimestamp(r['ts'],TZ).strftime('%Y-%m-%d %H:%M')}] {who} ({r['role']}, {r['source']}): {r['content']}")
    return "\n".join(out)
def _db_snapshot_bytes():
    import tempfile
    fd,path=tempfile.mkstemp(suffix=".db"); os.close(fd)
    try:
        dst=sqlite3.connect(path)
        with _lock: db.backup(dst)
        dst.close(); return Path(path).read_bytes()
    finally:
        try: os.unlink(path)
        except Exception: pass
def _encrypt_bytes(data,password):
    salt=os.urandom(16); key=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,200000,32)
    stream=b""; counter=0
    while len(stream)<len(data):
        stream+=hashlib.sha256(key+salt+counter.to_bytes(4,"big")).digest(); counter+=1
    cipher=bytes(a^b for a,b in zip(data,stream))
    mac=hashlib.new("sha256",key+cipher).digest()
    return b"AZCC1"+salt+mac+cipher
def _decrypt_bytes(blob,password):
    if not blob.startswith(b"AZCC1"): raise ValueError("format")
    salt,mac,cipher=blob[5:21],blob[21:53],blob[53:]
    key=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,200000,32)
    if hashlib.new("sha256",key+cipher).digest()!=mac: raise ValueError("parol xato")
    stream=b""; counter=0
    while len(stream)<len(cipher):
        stream+=hashlib.sha256(key+salt+counter.to_bytes(4,"big")).digest(); counter+=1
    return bytes(a^b for a,b in zip(cipher,stream))
def make_archive(kind="daily"):
    now=datetime.now(TZ)
    since={"daily":now.replace(hour=0,minute=0,second=0,microsecond=0).timestamp(),
           "weekly":time.time()-7*86400,
           "monthly":now.replace(day=1,hour=0,minute=0,second=0,microsecond=0).timestamp(),
           "all":0}.get(kind,0)
    label={"daily":now.strftime("%Y-%m-%d")+"_kunlik","weekly":now.strftime("%Y-%m-%d")+"_haftalik",
           "monthly":now.strftime("%Y-%m")+"_oylik","all":now.strftime("%Y-%m-%d")+"_barcha-xotiralar"}.get(kind,kind)
    files={}
    if kind=="all":
        for p in q("SELECT * FROM projects"):
            files[f"{p['name']}/tarix.txt"]=_history_export(0,p["id"]).encode()
    else:
        files["tarix.txt"]=_history_export(since).encode()
    files["aizere.db"]=_db_snapshot_bytes()
    files["manifest.json"]=json.dumps({"kind":kind,"created":now.isoformat(),"project":active_pid(),
        "app":"AZCC Aizere Control Center"},ensure_ascii=False,indent=2).encode()
    buf=io.BytesIO()
    password=ARCHIVE_PASSWORD
    try:
        import pyzipper
        with pyzipper.AESZipFile(buf,"w",compression=pyzipper.ZIP_DEFLATED,encryption=pyzipper.WZ_AES) as z:
            if password: z.setpassword(password.encode())
            for name,data in files.items(): z.writestr(name,data)
        return f"AZCC_{label}.zip",buf.getvalue()
    except ImportError:
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
            for name,data in files.items(): z.writestr(name,data)
        raw=buf.getvalue()
        if password: return f"AZCC_{label}.zip.enc",_encrypt_bytes(raw,password)
        return f"AZCC_{label}.zip",raw
async def send_archive(kind="daily"):
    name,data=make_archive(kind)
    if app_ref and app_ref.panel:
        await app_ref.panel.send_file(OWNER,file=io.BytesIO(data),caption=f"🗄 AZCC arxiv: {name}",
                                      attributes=None,force_document=True)
        journal("archive",f"{kind} arxiv botga yuborildi: {name}")
        set_state("last_archive",f"{kind} {datetime.now(TZ).strftime('%d.%m %H:%M')}")
        return name
    raise RuntimeError("panel bot yo'q")
def import_archive(data,password):
    if data.startswith(b"AZCC1"): data=_decrypt_bytes(data,password or ARCHIVE_PASSWORD)
    z=zipfile.ZipFile(io.BytesIO(data))
    names=z.namelist()
    # loyiha paketi JSON bo'lsa
    if "project.json" in names:
        pack=json.loads(z.read("project.json").decode())
        return import_project_pack(pack)
    raise ValueError("arxivda loyiha paketi topilmadi")
def export_project_pack(pid):
    pack={"project":dict(one("SELECT * FROM projects WHERE id=?",(pid,)) or {}),
          "msgs":[dict(r) for r in q("SELECT * FROM msgs WHERE project_id=?",(pid,))],
          "tasks":[dict(r) for r in q("SELECT * FROM tasks WHERE project_id=? AND scope='project'",(pid,))],
          "memories":[dict(r) for r in q("SELECT * FROM memories WHERE project_id=? AND scope='project'",(pid,))],
          "history":_history_export(0,pid)}
    buf=io.BytesIO()
    with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("project.json",json.dumps(pack,ensure_ascii=False))
        z.writestr("tarix.txt",pack["history"])
    raw=buf.getvalue()
    if ARCHIVE_PASSWORD: return _encrypt_bytes(raw,ARCHIVE_PASSWORD)
    return raw
def import_project_pack(pack):
    name=(pack.get("project") or {}).get("name") or "Import loyiha"
    pid=ex("INSERT INTO projects(name,created,last_used) VALUES(?,?,?)",(name+" (import)",time.time(),time.time())).lastrowid
    for r in pack.get("msgs",[]):
        ex("INSERT INTO msgs(chat_id,role,content,ts,project_id,source,sender,status) VALUES(?,?,?,?,?,?,?,?)",
           (r.get("chat_id",0),r.get("role","user"),r.get("content",""),r.get("ts",time.time()),pid,
            r.get("source","import"),r.get("sender",""),r.get("status","sent")))
    for r in pack.get("tasks",[]):
        ex("INSERT INTO tasks(title,detail,status,due,result,ts,scope,project_id) VALUES(?,?,?,?,?,?, 'project',?)",
           (r.get("title",""),r.get("detail",""),r.get("status","pending"),r.get("due"),r.get("result"),r.get("ts",time.time()),pid))
    for r in pack.get("memories",[]):
        ex("INSERT INTO memories(content,ts,scope,project_id,source) VALUES(?,?,'project',?,'import')",
           (r.get("content",""),r.get("ts",time.time()),pid))
    journal("project",f"Loyiha import qilindi: {name}",pid=pid)
    return pid
init_azcc()

def azcc_panel_data():
    pid=active_pid()
    def rows(sql,p=()): return [dict(r) for r in q(sql,p)]
    data={
      "app":"AZCC","paused":paused(),"approval":state("approval_mode","smart"),
      "model":MODEL,"vision":VISION_MODEL,"active_project":pid,
      "projects":rows("SELECT * FROM projects ORDER BY last_used DESC"),
      "pending":[{**dict(r),"name":client_name(r["chat_id"])} for r in q(
          "SELECT * FROM pending WHERE status='pending' AND project_id=? ORDER BY id",(pid,))],
      "clients":[{**dict(r),"allowed":allowed(r["chat_id"]),
                  "last_msg":(one("SELECT content FROM msgs WHERE chat_id=? AND project_id=? ORDER BY id DESC",(r["chat_id"],pid)) or {"content":""})["content"][:120]}
                 for r in q("SELECT * FROM clients ORDER BY last_at DESC LIMIT 50")],
      "policy":rows("SELECT * FROM policy ORDER BY chat_id"),
      "tasks":rows("SELECT * FROM tasks WHERE scope='common' OR project_id=? ORDER BY id DESC LIMIT 50",(pid,)),
      "reminders":rows("SELECT * FROM reminders WHERE done=0 AND (scope='common' OR project_id=?) ORDER BY due",(pid,)),
      "events":rows("SELECT * FROM events WHERE at>=? AND (scope='common' OR project_id=?) ORDER BY at",(time.time()-3600,pid)),
      "memories":rows("SELECT * FROM memories WHERE scope='common' OR project_id=? ORDER BY pinned DESC,id DESC LIMIT 80",(pid,)),
      "prompts":{sc:get_prompt(sc) for sc in DEFAULT_PROMPTS},
      "prompt_versions":rows("SELECT scope,version,status,project_id FROM prompts ORDER BY scope,version DESC"),
      "conversations":rows("""SELECT c.*,(SELECT content FROM msgs WHERE conv_id=c.id ORDER BY id DESC LIMIT 1) last_msg,
          (SELECT COUNT(*) FROM msgs WHERE conv_id=c.id) cnt FROM conversations c
          WHERE c.project_id=? ORDER BY c.updated DESC LIMIT 80""",(pid,)),
      "reports":rows("SELECT id,date,project_id,status,created FROM reports ORDER BY date DESC LIMIT 30"),
      "report_ready":[dict(r) for r in q("SELECT id,date FROM reports WHERE status='ready' ORDER BY date")],
      "journal":rows("SELECT * FROM journal ORDER BY id DESC LIMIT 50"),
      "stats":{"msgs":one("SELECT COUNT(*) c FROM msgs WHERE project_id=?",(pid,))["c"],
               "clients":one("SELECT COUNT(*) c FROM clients")["c"],
               "pending":one("SELECT COUNT(*) c FROM pending WHERE status='pending'")["c"],
               "db_kb":int(Path(DB_PATH).stat().st_size/1024) if Path(DB_PATH).exists() else 0,
               "last_archive":state("last_archive","")},
      "digest":digest() or "",
      "inactive_reminders":one("SELECT COUNT(*) c FROM reminders WHERE done=0 AND scope='project' AND project_id!=?",(pid,))["c"],
    }
    return data
async def azcc_action(d,send):
    act=d.get("action",""); pid=active_pid()
    def ts_of(v):
        if not v: return None
        try: return datetime.fromisoformat(v).replace(tzinfo=TZ).timestamp()
        except Exception: return None
    if act=="approve_edit":
        r=one("SELECT * FROM pending WHERE id=? AND status='pending'",(d["id"],))
        if not r: return {"error":"topilmadi"}
        text=(d.get("text") or r["edited"] or r["draft"]).strip()
        if not allowed(r["chat_id"]): return {"error":"ruxsat yo'q"}
        await send(r["chat_id"],text)
        ex("UPDATE pending SET status='sent',edited=? WHERE id=?",(text,r["id"]))
        log_msg(r["chat_id"],"assistant",text,source="azcc",sender="Aizere")
        journal("approve",f"{client_name(r['chat_id'])} ga javob yuborildi",r["chat_id"])
        return {"ok":True}
    if act=="direct_reply":
        cid=int(d["chat_id"]); text=d["text"].strip()
        await send(cid,text)
        log_msg(cid,"owner",text,source="azcc",sender=OWNER_NAME)
        ex("UPDATE pending SET status='superseded' WHERE chat_id=? AND status='pending'",(cid,))
        journal("direct",f"{client_name(cid)} ga o'zingiz yozdingiz",cid)
        return {"ok":True}
    if act=="reject":
        ex("UPDATE pending SET status='rejected' WHERE id=?",(d["id"],)); return {"ok":True}
    if act=="save_draft_edit":
        ex("UPDATE pending SET edited=? WHERE id=?",(d.get("text",""),d["id"])); return {"ok":True}
    if act in ("allow","deny"):
        cid=int(d["chat_id"])
        ex("INSERT INTO policy VALUES(?,?) ON CONFLICT(chat_id) DO UPDATE SET allowed=excluded.allowed",
           (cid,1 if act=="allow" else 0))
        journal("policy",f"{client_name(cid)} {'ruxsat oldi' if act=='allow' else 'bloklandi'}",cid)
        return {"ok":True}
    if act=="task_add":
        scope=d.get("scope","project")
        i=ex("INSERT INTO tasks(title,detail,status,due,ts,scope,project_id) VALUES(?,?,'pending',?,?,?,?)",
             (d["title"],d.get("detail",""),ts_of(d.get("due")),time.time(),scope,pid)).lastrowid
        return {"ok":True,"id":i}
    if act=="task_status":
        ex("UPDATE tasks SET status=? WHERE id=?",(d["status"],d["id"])); return {"ok":True}
    if act=="task_run": return {"ok":True,"reply":await run_task(int(d["id"]))}
    if act=="convert":
        table={"task":"tasks","reminder":"reminders","event":"events","memory":"memories"}[d["kind"]]
        ex(f"UPDATE {table} SET scope=?,project_id=? WHERE id=?",(d["scope"],pid,d["id"])); return {"ok":True}
    if act=="reminder_add":
        due=ts_of(d.get("due")) or (parse_when(d["text"]).timestamp() if parse_when(d["text"]) else None)
        if not due: return {"error":"vaqt yo'q"}
        i=ex("INSERT INTO reminders(text,due,scope,project_id,repeat) VALUES(?,?,?,?,?)",
             (d["text"],due,d.get("scope","project"),pid,d.get("repeat",""))).lastrowid
        return {"ok":True,"id":i}
    if act=="reminder_del": ex("DELETE FROM reminders WHERE id=?",(d["id"],)); return {"ok":True}
    if act=="event_add":
        at=ts_of(d.get("at")) or (parse_when(d["title"]).timestamp() if parse_when(d["title"]) else None)
        if not at: return {"error":"vaqt yo'q"}
        i=ex("INSERT INTO events(title,at,scope,project_id) VALUES(?,?,?,?)",
             (d["title"],at,d.get("scope","project"),pid)).lastrowid
        return {"ok":True,"id":i}
    if act=="event_del": ex("DELETE FROM events WHERE id=?",(d["id"],)); return {"ok":True}
    if act=="memory_add":
        i=save_memory(d["content"],d.get("scope","common"),"manual")
        return {"ok":bool(i),"id":i}
    if act=="memory_edit":
        if contains_secret(d["content"]): return {"error":"maxfiy"}
        ex("UPDATE memories SET content=? WHERE id=?",(redact(d["content"]),d["id"])); return {"ok":True}
    if act=="memory_del": ex("DELETE FROM memories WHERE id=?",(d["id"],)); return {"ok":True}
    if act=="memory_pin":
        ex("UPDATE memories SET pinned=1-pinned WHERE id=?",(d["id"],)); return {"ok":True}
    if act=="prompt_save":
        sc=d["scope"]; content=d["content"].strip()
        if not content: return {"error":"bo'sh prompt"}
        if contains_secret(content): return {"error":"secret bor"}
        ppid=pid if sc in ("secretary","tasks") else 0
        v=(one("SELECT COALESCE(MAX(version),0) m FROM prompts WHERE scope=?",(sc,))["m"])+1
        ex("UPDATE prompts SET status='superseded' WHERE scope=? AND status='active'",(sc,))
        ex("INSERT INTO prompts(scope,version,content,status,project_id) VALUES(?,?,?,'active',?)",(sc,v,content,ppid))
        journal("prompt",f"{sc} prompti yangilandi v{v}")
        return {"ok":True,"version":v}
    if act=="prompt_rollback":
        sc=d["scope"]
        r=one("SELECT MAX(version) m FROM prompts WHERE scope=? AND status='superseded'",(sc,))
        if not r or not r["m"]: return {"error":"oldingi versiya yo'q"}
        ex("UPDATE prompts SET status='superseded' WHERE scope=? AND status='active'",(sc,))
        ex("UPDATE prompts SET status='active' WHERE scope=? AND version=?",(sc,r["m"]))
        return {"ok":True,"version":r["m"]}
    if act=="prompt_test":
        sc=d.get("scope","secretary"); draft=d.get("content") or get_prompt(sc)
        sample=d.get("sample","Salom, narxi qancha?")
        async def one_test(prompt):
            return redact(await ai_complete([{"role":"system","content":get_prompt("global")+"\n"+prompt},
                {"role":"user","content":sample}],max_tokens=500))
        try:
            new=await one_test(draft); old=await one_test(get_prompt(sc))
        except AIError as e: return {"error":e.kind}
        return {"ok":True,"new":new,"old":old}
    if act=="conversation_create":
        i=ex("INSERT INTO conversations(project_id,kind,chat_id,title,created,updated) VALUES(?,'owner_topic',?,?,?,?)",
             (pid,OWNER,d.get("title") or "Yangi mavzu",time.time(),time.time())).lastrowid
        return {"ok":True,"id":i}
    if act=="conversation_messages":
        return {"ok":True,"messages":[dict(r) for r in q("SELECT * FROM msgs WHERE conv_id=? ORDER BY id LIMIT 300",(d["id"],))]}
    if act=="client_messages":
        return {"ok":True,"messages":[dict(r) for r in q(
            "SELECT * FROM msgs WHERE chat_id=? AND project_id=? ORDER BY id LIMIT 300",(int(d["chat_id"]),pid))]}
    if act=="history_search":
        term="%"+d.get("q","")+"%"
        return {"ok":True,"messages":[dict(r) for r in q(
            "SELECT * FROM msgs WHERE content LIKE ? AND project_id=? ORDER BY id DESC LIMIT 100",(term,pid))]}
    if act=="history_delete":
        ids=d.get("conv_ids") or []
        affected=set()
        for cid_ in ids:
            for r in q("SELECT DISTINCT chat_id FROM msgs WHERE conv_id=?",(cid_,)): affected.add(r["chat_id"])
            ex("DELETE FROM msgs WHERE conv_id=?",(cid_,))
            ex("DELETE FROM conversations WHERE id=?",(cid_,))
        for c in affected:
            if c!=OWNER: rebuild_summary(c)
        journal("delete",f"{len(ids)} suhbat butunlay o'chirildi")
        return {"ok":True}
    if act=="chat":
        conv_id=int(d.get("conv_id") or 0)
        if not conv_id:
            conv_id=ex("INSERT INTO conversations(project_id,kind,chat_id,title,created,updated) VALUES(?,'owner_topic',?,?,?,?)",
                       (pid,OWNER,d["text"][:40],time.time(),time.time())).lastrowid
        reply=await handle_command(d["text"],send,conv_id=conv_id,source="azcc")
        return {"ok":True,"reply":reply,"conv_id":conv_id}
    if act=="project_create":
        i=ex("INSERT INTO projects(name,created,last_used) VALUES(?,?,?)",(d["name"],time.time(),time.time())).lastrowid
        return {"ok":True,"id":i}
    if act=="project_switch":
        p=one("SELECT * FROM projects WHERE id=?",(d["id"],))
        if not p: return {"error":"topilmadi"}
        set_state("active_project",str(p["id"]))
        ex("UPDATE projects SET last_used=? WHERE id=?",(time.time(),p["id"]))
        journal("project",f"Faol loyiha: {p['name']}",pid=p["id"])
        return {"ok":True}
    if act=="project_rename":
        ex("UPDATE projects SET name=? WHERE id=?",(d["name"],d["id"])); return {"ok":True}
    if act=="project_delete":
        if int(d["id"])==pid: return {"error":"faol bazani o'chirib bo'lmaydi"}
        for t in ("msgs","tasks","reminders","events","memories","pending","conversations","journal"):
            ex(f"DELETE FROM {t} WHERE project_id=?",(d["id"],))
        ex("DELETE FROM projects WHERE id=?",(d["id"],)); return {"ok":True}
    if act=="archive_send":
        try: return {"ok":True,"file":await send_archive(d.get("kind","daily"))}
        except Exception as e: return {"error":str(e)}
    if act=="report_build":
        r=await build_report(d.get("date")); return {"ok":True,"date":r["date"]}
    if act=="report_deliver":
        r=deliver_report(d.get("date"))
        return {"ok":bool(r),"reply":r["content"] if r else "Tayyor hisobot yo'q."}
    if act=="report_get":
        r=one("SELECT * FROM reports WHERE id=?",(d["id"],))
        return {"ok":bool(r),"content":r["content"] if r else ""}
    if act=="settings":
        if d.get("approval") in ("auto","smart","strict","manual"): set_state("approval_mode",d["approval"])
        return {"ok":True}
    return {"error":"noma'lum action"}
def run_action_sync(d):
    if LOOP and app_ref:
        return asyncio.run_coroutine_threadsafe(azcc_action(d,app_ref.send),LOOP).result(timeout=180)
    async def _send(cid,text): raise RuntimeError("Telegram ulanmagan")
    return asyncio.run(azcc_action(d,_send))

# ---------- Web UI + REST API ----------
LOOP=None
def _fmt_ts(ts):
    try: return datetime.fromtimestamp(ts,TZ).strftime("%d.%m %H:%M")
    except Exception: return ""
def _old_panel_data():
    return {
      "paused":paused(),"approval":state("approval_mode","smart"),
      "model":MODEL,"vision":VISION_MODEL,
      "pending":[dict(r) for r in q("SELECT id,chat_id,orig,draft,reason FROM pending WHERE status='pending' ORDER BY id")],
      "clients":[{"chat_id":r["chat_id"],"name":r["name"],"username":r["username"],"cnt":r["cnt"],
                  "last":_fmt_ts(r["last_at"]),"card":client_card(r["chat_id"])}
                 for r in q("SELECT * FROM clients ORDER BY last_at DESC LIMIT 30")],
      "policy":[dict(r) for r in q("SELECT * FROM policy ORDER BY chat_id")],
      "tasks":[dict(r) for r in q("SELECT id,title,status,result FROM tasks ORDER BY id DESC LIMIT 30")],
      "reminders":[{"id":r["id"],"text":r["text"],"due":_fmt_ts(r["due"])}
                   for r in q("SELECT * FROM reminders WHERE done=0 ORDER BY due")],
      "events":[{"id":r["id"],"title":r["title"],"at":_fmt_ts(r["at"])}
                for r in q("SELECT * FROM events WHERE at>=? ORDER BY at",(time.time()-3600,))],
      "memories":[dict(r) for r in q("SELECT id,content FROM memories ORDER BY id DESC LIMIT 30")],
      "prompts":{sc:get_prompt(sc) for sc in DEFAULT_PROMPTS},
      "digest":digest() or "",
    }
def panel_data(): return azcc_panel_data()
def run_command_sync(cmd):
    if LOOP and app_ref:
        fut=asyncio.run_coroutine_threadsafe(handle_command(cmd,app_ref.send),LOOP)
        return fut.result(timeout=180)
    async def _send(cid,text): pass
    return asyncio.run(handle_command(cmd,_send))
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
    if path in ("/ui","/ui/"):
        body=WEB_UI.encode()
        start_response("200 OK",[("Content-Type","text/html; charset=utf-8"),
                                 ("Content-Length",str(len(body)))]); return [body]
    if path.startswith("/api/"):
        if not API_TOKEN: return reply("403 Forbidden",{"error":"API o'chiq. Render env ga API_TOKEN qo'ying."})
        if environ.get("HTTP_AUTHORIZATION")!=f"Bearer {API_TOKEN}" and (environ.get("HTTP_X_API_TOKEN") or "").strip()!=API_TOKEN:
            return reply("401 Unauthorized",{"error":"token xato"})
        try:
            if path=="/api/panel": return reply("200 OK",panel_data())
            if path=="/api/status":
                return reply("200 OK",{"paused":paused(),"model":MODEL,
                    "pending":one("SELECT COUNT(*) c FROM pending WHERE status='pending'")["c"]})
            if path=="/api/tasks":
                return reply("200 OK",{"tasks":[dict(r) for r in q("SELECT id,title,status FROM tasks ORDER BY id DESC LIMIT 50")]})
            if path=="/api/azcc/action" and environ.get("REQUEST_METHOD")=="POST":
                n=int(environ.get("CONTENT_LENGTH") or 0)
                data=json.loads(environ["wsgi.input"].read(n) or b"{}")
                return reply("200 OK",run_action_sync(data))
            if path in ("/api/command","/api/chat") and environ.get("REQUEST_METHOD")=="POST":
                n=int(environ.get("CONTENT_LENGTH") or 0)
                data=json.loads(environ["wsgi.input"].read(n) or b"{}")
                cmd=str(data.get("command") or data.get("text") or "")[:6000]
                if not cmd.strip(): return reply("400 Bad Request",{"error":"bo'sh"})
                return reply("200 OK",{"reply":run_command_sync(cmd)})
        except Exception as e:
            log.error("api %s",type(e).__name__)
            return reply("500 Internal Server Error",{"error":type(e).__name__})
        return reply("404 Not Found",{"error":"yo'q"})
    start_response("200 OK",[("Content-Type","text/plain")]); return [b"Aizere ishlayapti"]

WEB_UI=r"""<!doctype html><html lang="uz"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AZCC — Aizere Control Center</title>
<style>
:root{--bg:#07111f;--card:#0d1d33;--line:#1c3555;--txt:#e8f2ff;--mut:#8fb0d6;--cy:#22d3ee;--gr:#34d399;--rd:#f87171;--am:#fbbf24}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;background:var(--bg);color:var(--txt)}
header{display:flex;align-items:center;gap:12px;padding:14px 18px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--bg);z-index:5}
.logo{width:38px;height:38px;border-radius:50%;border:3px solid var(--cy);display:grid;place-items:center;color:var(--cy);font-weight:800;box-shadow:0 0 18px #22d3ee66}
h1{font-size:18px;margin:0}h1 small{display:block;color:var(--mut);font-weight:400;font-size:12px}
.pill{margin-left:auto;padding:6px 12px;border-radius:99px;border:1px solid var(--line);font-size:13px}
.on{color:var(--gr)}.off{color:var(--am)}
nav{display:flex;gap:6px;overflow-x:auto;padding:10px 14px;border-bottom:1px solid var(--line)}
nav button{background:none;border:1px solid transparent;color:var(--mut);padding:8px 12px;border-radius:10px;cursor:pointer;white-space:nowrap;font-size:14px}
nav button.act{color:var(--txt);border-color:var(--cy);background:#0e2a44}
main{padding:16px;max-width:1100px;margin:auto;padding-bottom:90px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px;margin-bottom:12px}
.big{font-size:30px;font-weight:800}.mut{color:var(--mut);font-size:13px}
button.b{background:#123a5f;color:var(--txt);border:1px solid var(--cy);padding:9px 14px;border-radius:10px;cursor:pointer;margin:3px}
button.g{background:#0b3d2e;border-color:var(--gr)}button.r{background:#3d0b14;border-color:var(--rd)}
input,textarea,select{width:100%;background:#081627;color:var(--txt);border:1px solid var(--line);border-radius:10px;padding:10px;margin:5px 0;font:inherit}
.row{display:flex;gap:8px;flex-wrap:wrap}.row>*{flex:1}
.badge{display:inline-block;padding:2px 8px;border-radius:99px;font-size:11px;border:1px solid var(--line);color:var(--mut)}
.badge.common{color:var(--cy);border-color:var(--cy)}.badge.project{color:var(--am);border-color:var(--am)}
.light{background:#f6f8fc;color:#12233d;border-radius:14px;padding:16px}
.light input,.light textarea,.light select{background:#fff;color:#12233d;border-color:#cbd8ea}
.light .card{background:#fff;border-color:#dbe5f2;color:#12233d}.light .mut{color:#5a718f}
.msg{max-width:85%;padding:10px 13px;border-radius:14px;margin:7px 0;white-space:pre-wrap;word-break:break-word}
.me{margin-left:auto;background:#155e86}.ai{background:#132c4a}.cl{background:#233148}
#toast{position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:#0e2a44;border:1px solid var(--cy);padding:11px 18px;border-radius:12px;display:none;z-index:9}
.tab{display:none}.tab.act{display:block}
@media(max-width:640px){main{padding:12px}.msg{max-width:94%}}
</style></head><body>
<header><div class="logo">A</div><h1>AZCC<small>Aizere Control Center</small></h1>
<span class="pill" id="status">...</span></header>
<nav id="nav"></nav>
<main id="main"></main><div id="toast"></div>
<script>
let D=null,tab="home",convId=0,chatMsgs=[];
const TABS=[["home","🏠 Bosh"],["chat","💬 Chat"],["pending","📝 Tasdiq"],["clients","👥 Mijozlar"],
["work","✅ Ishlar"],["history","🕘 Tarix"],["prompts","✍️ Promptlar"],["memory","🧠 Xotira"],
["baza","🗄 Baza"],["settings","⚙️ Sozlamalar"]];
const $=s=>document.querySelector(s),esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const fmt=ts=>ts?new Date(ts*1000).toLocaleString("uz",{day:"2-digit",month:"2-digit",hour:"2-digit",minute:"2-digit"}):"";
function toast(t){let e=$("#toast");e.textContent=t;e.style.display="block";setTimeout(()=>e.style.display="none",2600)}
async function api(path,body){let r;
 try{r=await fetch(path,{method:body?"POST":"GET",
 headers:{"Content-Type":"application/json","X-API-Token":(localStorage.azcc_token||"").trim()},
 body:body?JSON.stringify(body):undefined})}
 catch(e){return{error:"Serverga ulanib bo'lmadi. Internet yoki Render uyg'onishini tekshiring."}}
 if(r.status===401){let t=prompt("AZCC token (Render env dagi API_TOKEN):");
  if(t&&t.trim()){localStorage.azcc_token=t.trim();return api(path,body)}
  return{error:"Token kiritilmadi yoki xato."}}
 let d=await r.json().catch(()=>({error:"Server javobi tushunarsiz."}));
 if(!r.ok&&!d.error)d.error="Server xatosi: "+r.status;
 return d}
async function act(d){let r=await api("/api/azcc/action",d);if(r.error)toast("❌ "+r.error);else toast("✅ Tayyor");await load();return r}
async function cmd(c){let r=await api("/api/command",{command:c});toast((r.reply||"").slice(0,120));await load();return r}
async function load(){D=await api("/api/panel");
 if(!D||D.error||!D.pending){$("#status").innerHTML='<span class="off">❌ XATO</span>';
  $("#nav").innerHTML="";
  $("#main").innerHTML=`<div class="card"><b>⚠️ Ma'lumot kelmadi</b>
  <div class="mut">${esc((D&&D.error)||"Noma'lum xato")}</div><br>
  <button class="b g" onclick="load()">↻ Qayta urinish</button>
  <button class="b" onclick="localStorage.removeItem('azcc_token');location.reload()">🔑 Tokenni qayta kiritish</button></div>`;
  return}
 render()}
function nav(){$("#nav").innerHTML=TABS.map(([k,l])=>
 `<button class="${tab===k?"act":""}" onclick="tab='${k}';render()">${l}${k==="pending"&&D.pending.length?" ("+D.pending.length+")":""}</button>`).join("");
 $("#status").innerHTML=D.paused?'<span class="off">⏸ PAUSED</span>':'<span class="on">▶️ ACTIVE</span>'}
function scopeBadge(s){return `<span class="badge ${s}">${s==="common"?"Umumiy":"Loyiha"}</span>`}
function render(){if(!D)return;nav();let m=$("#main");
 if(tab==="home")m.innerHTML=home();else if(tab==="chat")m.innerHTML=chat();
 else if(tab==="pending")m.innerHTML=pending();else if(tab==="clients")m.innerHTML=clients();
 else if(tab==="work")m.innerHTML=work();else if(tab==="history")m.innerHTML=history();
 else if(tab==="prompts")m.innerHTML=prompts();else if(tab==="memory")m.innerHTML=memory();
 else if(tab==="baza")m.innerHTML=baza();else m.innerHTML=settings()}
function home(){let rep=D.report_ready.map(r=>`<div class="card">📊 <b>${esc(r.date)} sana uchun hisobot tayyor.</b>
 <button class="b g" onclick="deliverReport('${r.date}')">Hisobotni beraver</button></div>`).join("");
 return rep+`<div class="grid">
 <div class="card"><div class="big">${D.pending.length}</div><div class="mut">Tasdiq kutmoqda</div></div>
 <div class="card"><div class="big">${D.stats.clients}</div><div class="mut">Mijozlar</div></div>
 <div class="card"><div class="big">${D.tasks.filter(t=>t.status==="pending").length}</div><div class="mut">Ochiq vazifa</div></div>
 <div class="card"><div class="big">${D.stats.msgs}</div><div class="mut">Xabarlar (faol loyiha)</div></div></div>
 <div class="card"><b>Tez harakatlar</b><br>
 <button class="b" onclick="cmd('/azresume')">▶️ Yoqish</button>
 <button class="b" onclick="cmd('/azpause')">⏸ Pauza</button>
 <button class="b" onclick="tab='chat';render()">💬 Chat</button>
 <button class="b" onclick="tab='clients';render()">➕ ID bilan ruxsat</button>
 <button class="b" onclick="act({action:'archive_send',kind:'daily'})">🗄 Kunlik arxiv botga</button></div>
 ${D.inactive_reminders?`<div class="card">⚠️ Faol bo'lmagan bazada ${D.inactive_reminders} ta eslatma bor.</div>`:""}
 <div class="card"><b>Faol loyiha:</b> ${esc((D.projects.find(p=>p.id===D.active_project)||{}).name||"")}
 <div class="mut">Oxirgi arxiv: ${esc(D.stats.last_archive||"yo'q")} · Baza: ${D.stats.db_kb} KB</div></div>
 <div class="card"><b>So'nggi voqealar</b>${D.journal.slice(0,12).map(j=>
  `<div class="mut">${fmt(j.ts)} · ${esc(j.type)}: ${esc(j.text)}</div>`).join("")||'<div class="mut">Hali yo\'q</div>'}</div>`}
async function deliverReport(date){let r=await act({action:"report_deliver",date});
 if(r.reply)alert(r.reply)}
function chat(){let convs=D.conversations.map(c=>`<div class="card" onclick="openConv(${c.id})" style="cursor:pointer">
 <span class="badge">${esc(c.kind)}</span> <b>${esc(c.title||"Suhbat")}</b>
 <div class="mut">${esc((c.last_msg||"").slice(0,90))} · ${c.cnt} xabar</div></div>`).join("");
 return `<div class="row"><input id="newTopic" placeholder="Yangi mavzu nomi">
 <button class="b" onclick="act({action:'conversation_create',title:document.getElementById('newTopic').value})">➕ Mavzu</button></div>
 <div id="chatBox">${chatMsgs.map(x=>`<div class="msg ${x.role==="user"?"me":"ai"}">${esc(x.content)}</div>`).join("")}</div>
 <textarea id="chatIn" rows="3" placeholder="Aizere ga yozing... Masalan: Vince do'koni nima yozdi?"></textarea>
 <button class="b g" onclick="sendChat()">Yuborish</button>
 <h3>Suhbatlar</h3>${convs||'<div class="mut">Hali suhbat yo\'q</div>'}`}
async function openConv(id){convId=id;let r=await api("/api/azcc/action",{action:"conversation_messages",id});
 chatMsgs=r.messages||[];tab="chat";render();window.scrollTo(0,0)}
async function sendChat(){let t=$("#chatIn").value.trim();if(!t)return;
 chatMsgs.push({role:"user",content:t});render();
 let r=await api("/api/azcc/action",{action:"chat",text:t,conv_id:convId});
 convId=r.conv_id||convId;chatMsgs.push({role:"assistant",content:r.reply||r.error||""});await load()}
function pending(){if(!D.pending.length)return '<div class="card">📝 Tasdiq navbati bo\'sh.</div>';
 return D.pending.map(p=>`<div class="card"><b>${esc(p.name)}</b> <span class="badge">${esc(p.reason)}</span>
 <div class="msg cl">${esc(p.orig)}</div>
 <label class="mut">Aizere javobi (tahrirlanadi)</label>
 <textarea id="draft${p.id}" rows="4">${esc(p.edited||p.draft)}</textarea>
 <button class="b g" onclick="act({action:'approve_edit',id:${p.id},text:document.getElementById('draft${p.id}').value})">✅ Yuborish</button>
 <button class="b" onclick="act({action:'save_draft_edit',id:${p.id},text:document.getElementById('draft${p.id}').value})">💾 Saqlab qo'yish</button>
 <button class="b r" onclick="act({action:'reject',id:${p.id}})">❌ Rad etish</button>
 <label class="mut">O'zim yozaman</label>
 <textarea id="own${p.id}" rows="2" placeholder="O'zingizning xabaringiz"></textarea>
 <button class="b" onclick="act({action:'direct_reply',chat_id:${p.chat_id},text:document.getElementById('own${p.id}').value})">✍️ O'zim yuboraman</button>
 </div>`).join("")}
function clients(){return `<div class="card"><b>ID bilan ruxsat</b><div class="row">
 <input id="allowId" placeholder="Telegram ID" inputmode="numeric">
 <button class="b g" onclick="act({action:'allow',chat_id:document.getElementById('allowId').value})">✅ Ruxsat</button>
 <button class="b r" onclick="act({action:'deny',chat_id:document.getElementById('allowId').value})">🚫 Blok</button></div></div>`+
 D.clients.map(c=>`<div class="card"><b>${esc(c.name||c.username||"Noma'lum")}</b>
 ${c.username?`<span class="mut">@${esc(c.username)}</span>`:""}
 <span class="badge">${c.allowed?"✅ ruxsat bor":"🚫 ruxsat yo'q"}</span>
 <div class="mut">${esc(c.last_msg||"")} · ${c.cnt} xabar · ID: ${c.chat_id}</div>
 ${c.summary?`<div class="mut">Xulosa: ${esc(c.summary.slice(0,200))}</div>`:""}
 <button class="b g" onclick="act({action:'allow',chat_id:${c.chat_id}})">Ruxsat</button>
 <button class="b r" onclick="act({action:'deny',chat_id:${c.chat_id}})">Blok</button>
 <button class="b" onclick="clientHist(${c.chat_id})">Tarix</button></div>`).join("")}
async function clientHist(cid){let r=await api("/api/azcc/action",{action:"client_messages",chat_id:cid});
 chatMsgs=r.messages||[];convId=0;tab="chat";render()}
function work(){let scopeSel=id=>`<select id="${id}"><option value="project">Loyiha</option><option value="common">Umumiy</option></select>`;
 return `<div class="card"><b>➕ Vazifa</b><div class="row"><input id="taskT" placeholder="Vazifa">
 ${scopeSel("taskS")}<input id="taskDue" type="datetime-local"></div>
 <button class="b g" onclick="act({action:'task_add',title:taskT.value,scope:taskS.value,due:taskDue.value})">Qo'shish</button></div>
 ${D.tasks.map(t=>`<div class="card">${scopeBadge(t.scope)} <b>${esc(t.title)}</b>
 <span class="badge">${esc(t.status)}</span>${t.due?`<span class="mut">${fmt(t.due)}</span>`:""}
 ${t.result?`<div class="mut">${esc(t.result.slice(0,300))}</div>`:""}<br>
 <button class="b" onclick="act({action:'task_run',id:${t.id}})">▶️ Bajar</button>
 <button class="b g" onclick="act({action:'task_status',id:${t.id},status:'done'})">✅</button>
 <button class="b r" onclick="act({action:'task_status',id:${t.id},status:'cancelled'})">❌</button>
 <button class="b" onclick="act({action:'convert',kind:'task',id:${t.id},scope:'${t.scope==="common"?"project":"common"}'})">Turini o'zgartir</button></div>`).join("")}
 <div class="card"><b>⏰ Eslatma</b><div class="row"><input id="remT" placeholder="Eslatma matni">
 ${scopeSel("remS")}<input id="remDue" type="datetime-local">
 <select id="remRep"><option value="">Takrorsiz</option><option value="daily">Har kuni</option>
 <option value="weekly">Har hafta</option><option value="monthly">Har oy</option></select></div>
 <button class="b g" onclick="act({action:'reminder_add',text:remT.value,scope:remS.value,due:remDue.value,repeat:remRep.value})">Qo'shish</button></div>
 ${D.reminders.map(r=>`<div class="card">${scopeBadge(r.scope)} ${esc(r.text)}
 <span class="mut">${fmt(r.due)}${r.repeat?" · "+esc(r.repeat):""}</span>
 <button class="b r" onclick="act({action:'reminder_del',id:${r.id}})">🗑</button>
 <button class="b" onclick="act({action:'convert',kind:'reminder',id:${r.id},scope:'${r.scope==="common"?"project":"common"}'})">Turini o'zgartir</button></div>`).join("")}
 <div class="card"><b>📅 Uchrashuv</b><div class="row"><input id="evT" placeholder="Uchrashuv">
 ${scopeSel("evS")}<input id="evAt" type="datetime-local"></div>
 <button class="b g" onclick="act({action:'event_add',title:evT.value,scope:evS.value,at:evAt.value})">Qo'shish</button></div>
 ${D.events.map(e=>`<div class="card">${scopeBadge(e.scope)} ${esc(e.title)}
 <span class="mut">${fmt(e.at)}</span>
 <button class="b r" onclick="act({action:'event_del',id:${e.id}})">🗑</button>
 <button class="b" onclick="act({action:'convert',kind:'event',id:${e.id},scope:'${e.scope==="common"?"project":"common"}'})">Turini o'zgartir</button></div>`).join("")}`}
function history(){return `<div class="light"><div class="row"><input id="hq" placeholder="Tarixdan qidirish">
 <button class="b" onclick="histSearch()">🔍 Qidir</button></div><div id="hres"></div>
 <h3>Suhbatlar</h3>${D.conversations.map(c=>`<div class="card">
 <label><input type="checkbox" class="hdel" value="${c.id}" style="width:auto">
 <b>${esc(c.title||c.kind)}</b></label> <span class="badge">${esc(c.kind)}</span>
 <div class="mut">${esc((c.last_msg||"").slice(0,120))} · ${c.cnt} xabar · ${fmt(c.updated)}</div>
 <button class="b" onclick="openConv(${c.id})">Ochish</button></div>`).join("")}
 <button class="b r" onclick="histDelete()">🗑 Tanlanganlarni butunlay o'chirish</button>
 <h3>Hisobotlar</h3>${D.reports.map(r=>`<div class="card"><b>${esc(r.date)}</b>
 <span class="badge">${esc(r.status)}</span>
 <button class="b" onclick="showReport(${r.id})">O'qish</button></div>`).join("")||'<div class="mut">Hali yo\'q</div>'}
 <div class="mut">Baza: ${D.stats.db_kb} KB · Xabarlar: ${D.stats.msgs}</div></div>`}
async function histSearch(){let r=await api("/api/azcc/action",{action:"history_search",q:$("#hq").value});
 $("#hres").innerHTML=(r.messages||[]).map(x=>`<div class="card"><span class="mut">${fmt(x.ts)} ${esc(x.role)}</span>
 <div>${esc(x.content)}</div></div>`).join("")||'<div class="mut">Topilmadi</div>'}
async function histDelete(){let ids=[...document.querySelectorAll(".hdel:checked")].map(x=>+x.value);
 if(!ids.length)return toast("Tanlang");if(!confirm(ids.length+" suhbat butunlay o'chiriladi. Aniqmi?"))return;
 act({action:"history_delete",conv_ids:ids})}
async function showReport(id){let r=await api("/api/azcc/action",{action:"report_get",id});alert(r.content||"")}
function prompts(){return `<div class="light">${Object.keys(D.prompts).map(sc=>`
 <div class="card"><b>${esc(sc)}</b> <span class="badge">${["secretary","tasks"].includes(sc)?"Loyiha":"Umumiy"}</span>
 <textarea id="pr_${sc}" rows="6">${esc(D.prompts[sc])}</textarea>
 <button class="b g" onclick="act({action:'prompt_save',scope:'${sc}',content:document.getElementById('pr_${sc}').value})">💾 Saqlash (darrov kuchga kiradi)</button>
 <button class="b" onclick="act({action:'prompt_rollback',scope:'${sc}'})">↩️ Oldingi versiya</button>
 <div class="row"><input id="sample_${sc}" placeholder="Sinov xabari: Salom, narxi qancha?">
 <button class="b" onclick="promptTest('${sc}')">🧪 Sinab ko'rish</button></div>
 <div id="test_${sc}"></div></div>`).join("")}</div>`}
async function promptTest(sc){let e=document.getElementById("test_"+sc);e.innerHTML="Sinov ketayapti...";
 let r=await api("/api/azcc/action",{action:"prompt_test",scope:sc,
 content:document.getElementById("pr_"+sc).value,sample:document.getElementById("sample_"+sc).value||"Salom, narxi qancha?"});
 e.innerHTML=r.error?("❌ "+esc(r.error)):
 `<div class="card"><b>Yangi prompt javobi:</b><div>${esc(r.new)}</div></div>
  <div class="card"><b>Hozirgi prompt javobi:</b><div>${esc(r.old)}</div></div>`}
function memory(){return `<div class="card"><b>➕ Xotira</b><div class="row">
 <input id="memT" placeholder="Eslab qolinadigan fakt">
 <select id="memS"><option value="common">Umumiy</option><option value="project">Loyiha</option></select></div>
 <button class="b g" onclick="act({action:'memory_add',content:memT.value,scope:memS.value})">Qo'shish</button>
 <div class="mut">Aizere suhbatlardan ham o'zi yozib boradi, manbasi ko'rinadi.</div></div>`+
 D.memories.map(m=>`<div class="card">${m.pinned?"📌 ":""}${scopeBadge(m.scope)} ${esc(m.content)}
 <div class="mut">Manba: ${esc(m.source||"manual")} · ${fmt(m.ts)}</div>
 <button class="b" onclick="act({action:'memory_pin',id:${m.id}})">📌</button>
 <button class="b" onclick="act({action:'convert',kind:'memory',id:${m.id},scope:'${m.scope==="common"?"project":"common"}'})">Turini o'zgartir</button>
 <button class="b r" onclick="act({action:'memory_del',id:${m.id}})">🗑</button></div>`).join("")}
function baza(){return `<div class="card"><b>Faol baza:</b>
 ${esc((D.projects.find(p=>p.id===D.active_project)||{}).name||"")}
 <div class="mut">${D.stats.db_kb} KB · ${D.stats.msgs} xabar · Oxirgi arxiv: ${esc(D.stats.last_archive||"yo'q")}</div></div>
 <div class="card"><b>➕ Yangi loyiha bazasi</b><div class="row"><input id="projN" placeholder="Loyiha nomi">
 <button class="b g" onclick="act({action:'project_create',name:projN.value})">Yaratish</button></div></div>
 ${D.projects.map(p=>`<div class="card"><b>${esc(p.name)}</b>
 ${p.id===D.active_project?'<span class="badge common">FAOL</span>':""}
 <div class="mut">Oxirgi ishlatilgan: ${fmt(p.last_used)}</div>
 ${p.id!==D.active_project?`<button class="b g" onclick="act({action:'project_switch',id:${p.id}})">Faollashtirish</button>
 <button class="b r" onclick="if(confirm('Butunlay o\'chiriladi. Aniqmi?'))act({action:'project_delete',id:${p.id}})">O'chirish</button>`:""}
 </div>`).join("")}
 <div class="card"><b>🗄 Arxivlar (parolli zip, botga ketadi)</b><br>
 ${[["daily","Kunlik"],["weekly","Haftalik"],["monthly","Oylik"],["all","Barcha xotiralar"]].map(([k,l])=>
 `<button class="b" onclick="act({action:'archive_send',kind:'${k}'})">${l} yig'ib botga yuborish</button>`).join("")}
 <div class="mut">Kunlik arxiv har kuni 21:30 da avtomatik ketadi. Oyning oxirgi kuni kunlik va oylik ikkalasi keladi.</div></div>
 <div class="card"><b>Umumiy yadro</b><div class="mut">Ruxsatlar: ${D.policy.filter(p=>p.allowed).length} ·
 Umumiy eslatmalar: ${D.reminders.filter(r=>r.scope==="common").length} ·
 Baza almashsa ham saqlanadi.</div></div>`}
function settings(){return `<div class="card"><b>Holat</b><br>
 <button class="b g" onclick="cmd('/azresume')">▶️ Yoqish</button>
 <button class="b" onclick="cmd('/azpause')">⏸ Pauza</button>
 <button class="b r" onclick="if(confirm('Favqulodda stop. Aniqmi?'))cmd('/azstop')">🛑 Favqulodda stop</button></div>
 <div class="card"><b>Tasdiq rejimi</b><div class="row">
 ${["auto","smart","strict","manual"].map(m=>`<button class="b" onclick="act({action:'settings',approval:'${m}'})">${D.approval===m?"✅ ":""}${m}</button>`).join("")}
 </div></div>
 <div class="card"><b>Hisobot va arxiv</b><div class="mut">Har kuni 21:30 da hisobot tayyor xabari va kunlik arxiv.
 Oyning oxirgi kuni oylik arxiv ham qo'shiladi.</div>
 <button class="b" onclick="act({action:'report_build'})">📊 Hozir hisobot tayyorlash</button></div>
 <div class="card"><b>Model</b><div class="mut">${esc(D.model)} · Vision: ${esc(D.vision)}</div>
 <button class="b" onclick="cmd('/azkeycheck')">🔑 Kalit tekshiruvi</button></div>
 <div class="card"><b>Kirish</b><br><button class="b r" onclick="localStorage.removeItem('azcc_token');location.reload()">Chiqish</button></div>`}
load();setInterval(()=>{if(tab!=="chat")load()},20000);
</script></body></html>
"""

if __name__=="__main__":
    _start()
