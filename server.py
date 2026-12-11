import os, json, sqlite3, threading, time, hmac, hashlib, secrets, tempfile, subprocess, re, queue, logging
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit, unquote
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from http.cookies import SimpleCookie
import requests
from mutagen import File as AudioFile

TOKEN=os.getenv('BOT_TOKEN',''); OWNER=int(os.getenv('OWNER_ID','0')); CHANNEL=int(os.getenv('CHANNEL_ID','0'))
APP_URL=os.getenv('PUBLIC_URL','').rstrip('/')
ROOT=Path(os.getenv('DATA_DIR','/data')); ROOT.mkdir(parents=True,exist_ok=True)
DB=ROOT/'library.sqlite'; MAX=20_000_000; MAX_TRACKS=50
JOBS=queue.Queue(); LOCK=threading.Lock()

def conn():
    c=sqlite3.connect(DB,timeout=20); c.row_factory=sqlite3.Row; return c

def init():
    with conn() as c:
        c.executescript('''CREATE TABLE IF NOT EXISTS tracks(id TEXT PRIMARY KEY, unique_id TEXT UNIQUE, file_id TEXT, title TEXT, artist TEXT, album TEXT, size INTEGER, message_id INTEGER, hidden INTEGER DEFAULT 0); CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,url TEXT,status TEXT,detail TEXT,follow INTEGER,created INTEGER); CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);''')
        c.execute("UPDATE jobs SET status='error',detail='Сервер перезапущен; отправь ссылку повторно.' WHERE status IN ('queued','running')")

def tg(method, data=None, files=None, timeout=35):
    try:
        r=requests.post(f'https://api.telegram.org/bot{TOKEN}/{method}',data=data,files=files,timeout=timeout)
        result=r.json()
        if result.get('ok'): return result['result']
    except (requests.RequestException,ValueError): pass
    raise RuntimeError('Telegram API: '+method+' не выполнен')

def say(chat, text, markup=None):
    try: tg('sendMessage',{'chat_id':chat,'text':text,**({'reply_markup':json.dumps(markup)} if markup else {})})
    except RuntimeError: pass

def normalize(x): return x.strip().lower()

def preferences():
    with conn() as c: r=c.execute("SELECT v FROM settings WHERE k='prefs'").fetchone()
    return json.loads(r['v']) if r else {'follow':[],'custom':[],'likes':[],'opens':{},'artistOpens':{}}

def save_preferences(p):
    with conn() as c: c.execute("INSERT OR REPLACE INTO settings VALUES('prefs',?)",(json.dumps(p,ensure_ascii=False),))

def register_audio(msg, album='', follow=True):
    a=msg.get('audio') or {}; size=int(a.get('file_size') or 0)
    if not a.get('file_id') or not 0<size<=MAX: raise ValueError('Нужен аудиофайл до 20 МБ.')
    artist=(a.get('performer') or 'Неизвестный артист')[:200]; title=(a.get('title') or Path(a.get('file_name','Аудио')).stem)[:250]
    uid=a['file_unique_id']; tid=hashlib.sha256(uid.encode()).hexdigest()[:32]
    with LOCK:
        with conn() as c:
            cur=c.execute('INSERT OR IGNORE INTO tracks(id,unique_id,file_id,title,artist,album,size,message_id) VALUES(?,?,?,?,?,?,?,?)',(tid,uid,a['file_id'],title,artist,album[:200],size,msg.get('message_id',0)))
            c.execute("UPDATE tracks SET hidden=0, album=CASE WHEN ?<>'' THEN ? ELSE album END WHERE id=?",(album[:200],album[:200],tid))
        if follow and artist!='Неизвестный артист':
            p=preferences(); aid=normalize(artist)
            if aid not in p['follow']: p['follow'].append(aid)
            if not any(x['id']==aid for x in p['custom']): p['custom'].append({'id':aid,'name':artist,'url':'','genre':'Исполнитель'})
            save_preferences(p)
    return bool(cur.rowcount)

def spotify_url(raw):
    try:
        u=urlsplit(raw.strip()); m=re.fullmatch(r'/(?:intl-[a-zA-Z-]+/)?(track|album|playlist)/([a-zA-Z0-9]{22})/?',u.path)
        if u.scheme=='https' and u.netloc=='open.spotify.com' and m: return 'https://open.spotify.com/'+m[1]+'/'+m[2]
    except ValueError: pass
    raise ValueError('Нужна ссылка open.spotify.com на трек, альбом или плейлист.')

def enqueue(raw,follow=True):
    if not CHANNEL: raise ValueError('Сначала настрой CHANNEL_ID.')
    url=spotify_url(raw); jid=secrets.token_hex(12)
    with LOCK, conn() as c:
        if c.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running')").fetchone()[0]>=3: raise ValueError('Очередь заполнена.')
        c.execute('INSERT INTO jobs VALUES(?,?,?,?,?,?)',(jid,url,'queued','В очереди',int(follow),int(time.time())))
    JOBS.put((jid,url,follow)); return jid

def job_status(jid,status,detail):
    with conn() as c: c.execute('UPDATE jobs SET status=?,detail=? WHERE id=?',(status,detail,jid))

def worker():
    while True:
        jid,url,follow=JOBS.get(); done=skipped=duplicates=0
        try:
            job_status(jid,'running','spotDL обрабатывает ссылку')
            with tempfile.TemporaryDirectory(prefix='music-import-') as td:
                # No shell; Spotify URL is strictly validated. No permanent audio on server.
                try: result=subprocess.run(['spotdl','download',url,'--output',td+'/{artists} - {title}.{output-ext}','--format','mp3','--threads','2','--bitrate','128k'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=1800)
                except subprocess.TimeoutExpired: raise RuntimeError('Истекло время обработки spotDL.')
                files=sorted(Path(td).rglob('*.mp3'))
                if not files: raise RuntimeError('spotDL не вернул MP3. Источник или каталог могут быть недоступны.')
                skipped=max(0,len(files)-MAX_TRACKS)
                for f in files[:MAX_TRACKS]:
                    if not 0<f.stat().st_size<=MAX: skipped+=1; continue
                    try:
                        tags=AudioFile(f,easy=True); get=lambda k,d:(tags.get(k,[d])[0] if tags else d)
                        title=get('title',f.stem); artist=get('artist','Неизвестный артист'); album=get('album','')
                        with f.open('rb') as stream: msg=tg('sendAudio',{'chat_id':CHANNEL,'title':title[:250],'performer':artist[:200]},files={'audio':(f.name,stream,'audio/mpeg')},timeout=120)
                        if register_audio(msg,album,follow): done+=1
                        else: skipped+=1; duplicates+=1
                    except Exception: skipped+=1
                    job_status(jid,'running',f'В канал добавлено: {done}, пропущено: {skipped}')
                if not done and not skipped: raise RuntimeError('Нет доступных файлов.')
                status='done' if done or duplicates else 'error'
                detail=f'Добавлено: {done}. Пропущено: {skipped}.'+(' spotDL завершился с ошибкой; импорт мог быть неполным.' if result.returncode else '')
                job_status(jid,status,detail); say(OWNER,detail)
        except Exception as e:
            detail=(str(e) if isinstance(e,RuntimeError) else 'Ошибка обработки импорта.')+f' Добавлено: {done}.'
            job_status(jid,'error',detail); say(OWNER,detail)
        finally: JOBS.task_done()

def poll():
    offset=0
    while True:
        try:
            for upd in tg('getUpdates',{'offset':offset,'timeout':25,'allowed_updates':json.dumps(['message','channel_post'])},timeout=35):
                offset=upd['update_id']+1
                try: handle_update(upd)
                except Exception: logging.warning('Update processing failed')
        except Exception: time.sleep(4)

def handle_update(upd):
    m=upd.get('channel_post')
    if m:
        if m['chat']['id']==CHANNEL and m.get('audio'):
            # Our own uploads are indexed by worker; direct channel posts can be indexed with /sync via forwarding.
            if not (m.get('from') or {}).get('is_bot'):
                # Channel posts may omit sender; defer registration briefly to avoid losing album metadata from worker.
                def later():
                    try: register_audio(m,follow=False)
                    except Exception: pass
                threading.Timer(8,later).start()
        return
    m=upd.get('message') or {}; chat=m.get('chat') or {}; uid=(m.get('from') or {}).get('id'); text=m.get('text','').strip()
    if chat.get('type')!='private' or not uid: return
    if text=='/id': say(chat['id'],f'Твой Telegram ID: {uid}'); return
    if uid!=OWNER: return
    if text.startswith('/start') or text=='/app':
        markup={'inline_keyboard':[[{'text':'🎵 Открыть Music App','web_app':{'url':APP_URL}}]]} if APP_URL.startswith('https://') else None
        say(uid,'Отправь разрешённый MP3 или /import ССЫЛКА (подтверждая право на скачивание). /id — твой ID. Перешли сообщение из канала, чтобы узнать его ID.',markup); return
    origin=m.get('forward_origin') or {}
    if origin.get('type')=='channel': say(uid,'ID канала: '+str(origin['chat']['id']))
    if m.get('audio'):
        if not CHANNEL: say(uid,'Сначала настрой CHANNEL_ID.'); return
        try:
            a=m['audio'];
            if not 0<int(a.get('file_size',0))<=MAX: raise ValueError('Файл должен быть до 20 МБ.')
            posted=tg('sendAudio',{'chat_id':CHANNEL,'audio':a['file_id'],'title':a.get('title') or Path(a.get('file_name','Аудио')).stem,'performer':a.get('performer') or 'Неизвестный артист'})
            register_audio(posted); say(uid,'Трек добавлен в облачную медиатеку.')
        except Exception: say(uid,'Не удалось добавить файл. Проверь размер и права бота в канале.')
    elif text.startswith('/import '):
        try: jid=enqueue(text[8:].strip()); say(uid,'Импорт поставлен в очередь: '+jid)
        except ValueError as e: say(uid,str(e))
    elif text.startswith('https://open.spotify.com/'):
        say(uid,'Если у тебя есть разрешение на скачивание, отправь команду /import '+text)

def validate_init(raw, now=None):
    if not TOKEN or not OWNER: return False
    try:
        pairs=parse_qsl(raw,keep_blank_values=True,strict_parsing=True); d=dict(pairs)
        if len(pairs)!=len(d): return False
        received=d.pop('hash'); check='\n'.join(f'{k}={v}' for k,v in sorted(d.items()))
        secret=hmac.new(b'WebAppData',TOKEN.encode(),hashlib.sha256).digest()
        expected=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
        age=(now if now is not None else time.time())-int(d['auth_date'])
        return hmac.compare_digest(received,expected) and -60<=age<=3600 and json.loads(d['user'])['id']==OWNER
    except (KeyError,ValueError,TypeError): return False

def make_session():
    value=str(int(time.time())+86400)+'.'+secrets.token_hex(16)
    return value+'.'+hmac.new(TOKEN.encode(),('session:'+value).encode(),hashlib.sha256).hexdigest()

def session_ok(value):
    try:
        base,sig=value.rsplit('.',1); return bool(TOKEN and OWNER and int(base.split('.')[0])>time.time() and hmac.compare_digest(sig,hmac.new(TOKEN.encode(),('session:'+base).encode(),hashlib.sha256).hexdigest()))
    except (ValueError,TypeError): return False

def byte_range(raw,size):
    if not raw: return 0,size-1,200
    m=re.fullmatch(r'bytes=(\d*)-(\d*)',raw)
    if not m or not any(m.groups()): raise ValueError()
    a,b=m.groups(); start=int(a) if a else max(0,size-int(b)); end=min(size-1,int(b)) if a and b else size-1
    if start>=size or start>end: raise ValueError()
    return start,end,206

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def reply(self,status,data,headers=()):
        b=json.dumps(data,ensure_ascii=False).encode(); self.send_response(status); self.send_header('Content-Type','application/json; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(b)))
        for k,v in headers: self.send_header(k,v)
        self.end_headers(); self.wfile.write(b)
    def authed(self):
        try: return session_ok(SimpleCookie(self.headers.get('Cookie',''))['music_session'].value)
        except Exception: return False
    def body(self):
        n=int(self.headers.get('Content-Length','0'))
        if not 0<n<=262144 or self.headers.get('Content-Type','').split(';')[0]!='application/json': raise ValueError('Некорректный запрос.')
        d=json.loads(self.rfile.read(n));
        if not isinstance(d,dict): raise ValueError('Некорректный запрос.')
        return d
    def do_POST(self):
        try:
            d=self.body()
            if self.path=='/api/auth':
                if not validate_init(d.get('initData','')): return self.reply(403,{'error':'Открой Mini App из своего Telegram.'})
                return self.reply(200,{'ok':True},[('Set-Cookie','music_session='+make_session()+'; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=86400')])
            if not self.authed(): return self.reply(401,{'error':'Нужна авторизация Telegram.'})
            if self.path=='/api/import':
                if d.get('authorized') is not True: raise ValueError('Подтверди разрешение на скачивание.')
                return self.reply(202,{'id':enqueue(d.get('url',''),bool(d.get('follow',True)))})
            if self.path=='/api/preferences':
                p={k:d.get(k,v) for k,v in {'follow':[],'custom':[],'likes':[],'opens':{},'artistOpens':{}}.items()}
                if any(not isinstance(p[k],list) for k in ('follow','custom','likes')) or any(not isinstance(p[k],dict) for k in ('opens','artistOpens')): raise ValueError('Некорректные настройки.')
                with LOCK: save_preferences(p)
                return self.reply(200,{'ok':True})
            if self.path=='/api/remove':
                with conn() as c: c.execute('UPDATE tracks SET hidden=1 WHERE id=?',(d.get('id'),))
                return self.reply(200,{'ok':True})
            self.reply(404,{'error':'Не найдено'})
        except (ValueError,TypeError,AttributeError): self.reply(400,{'error':'Некорректный запрос или ссылка; проверь настройки и разрешение.'})
        except Exception: self.reply(500,{'error':'Ошибка сервера.'})
    def do_GET(self):
        path=urlsplit(self.path).path
        if path=='/health': return self.reply(200,{'ok':True})
        if path=='/':
            b=Path(__file__).with_name('index.html').read_bytes(); self.send_response(200); self.send_header('Content-Type','text/html; charset=utf-8'); self.send_header('Cache-Control','no-store'); self.send_header('Content-Length',str(len(b))); self.end_headers(); return self.wfile.write(b)
        if not self.authed(): return self.reply(401,{'error':'Нужна авторизация Telegram.'})
        if path=='/api/library':
            with conn() as c: rows=c.execute('SELECT id,title,artist,album FROM tracks WHERE hidden=0 ORDER BY rowid DESC').fetchall()
            return self.reply(200,{'tracks':[{'id':r['id'],'title':r['title'],'artists':[r['artist']],'album':r['album'],'type':'cloud','artwork':''} for r in rows],'prefs':preferences()})
        if path.startswith('/api/jobs/'):
            with conn() as c: r=c.execute('SELECT id,status,detail FROM jobs WHERE id=?',(path.split('/')[-1],)).fetchone()
            return self.reply(200,dict(r)) if r else self.reply(404,{'error':'Задание не найдено.'})
        if path.startswith('/audio/'): return self.media(path.split('/')[-1])
        self.reply(404,{'error':'Не найдено'})
    def media(self,tid):
        with conn() as c: r=c.execute('SELECT file_id,size FROM tracks WHERE id=? AND hidden=0',(tid,)).fetchone()
        if not r: return self.reply(404,{'error':'Трек не найден.'})
        try:
            f=tg('getFile',{'file_id':r['file_id']}); size=int(f.get('file_size') or r['size']); start,end,status=byte_range(self.headers.get('Range'),size)
        except ValueError:
            self.send_response(416); self.send_header('Content-Range',f'bytes */{size}'); self.send_header('Content-Length','0'); self.end_headers(); return
        except Exception: return self.reply(502,{'error':'Файл недоступен в Telegram.'})
        try:
            # Never redirect to Telegram: its file URL contains the bot token.
            with requests.get(f'https://api.telegram.org/file/bot{TOKEN}/{f["file_path"]}',stream=True,timeout=(10,60),headers={'Accept-Encoding':'identity','Range':f'bytes={start}-{end}'},allow_redirects=False) as upstream:
                if upstream.status_code not in (200,206): return self.reply(502,{'error':'Telegram не вернул аудио.'})
                if upstream.status_code==206 and upstream.headers.get('Content-Range')!=f'bytes {start}-{end}/{size}': return self.reply(502,{'error':'Некорректный диапазон аудио.'})
                skip=start if upstream.status_code==200 else 0; remaining=end-start+1
                self.send_response(status); self.send_header('Content-Type','audio/mp4' if f['file_path'].lower().endswith('.m4a') else 'audio/mpeg'); self.send_header('Accept-Ranges','bytes'); self.send_header('Cache-Control','private, no-store'); self.send_header('Content-Length',str(remaining))
                if status==206: self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
                self.end_headers()
                for chunk in upstream.iter_content(65536):
                    if skip>=len(chunk): skip-=len(chunk); continue
                    chunk=chunk[skip:]; skip=0; chunk=chunk[:remaining]; self.wfile.write(chunk); remaining-=len(chunk)
                    if remaining<=0: break
        except (requests.RequestException,OSError): self.close_connection=True

if __name__=='__main__':
    if not TOKEN: raise SystemExit('BOT_TOKEN required')
    init(); threading.Thread(target=poll,daemon=True).start(); threading.Thread(target=worker,daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0',int(os.getenv('PORT','8080'))),Handler).serve_forever()
