import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import subprocess
import tempfile
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import requests
import soundcloud_import as sc

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER = int(os.getenv("OWNER_ID", "0"))
CHANNEL = int(os.getenv("CHANNEL_ID", "0"))
APP_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
ROOT = Path(os.getenv("DATA_DIR", "/data"))
ROOT.mkdir(parents=True, exist_ok=True)
DB = ROOT / "library.sqlite"
MAX = 20_000_000

LOCK = threading.Lock()

DATABASE = os.getenv("DATABASE_URL", "")
HOOK = os.getenv("WEBHOOK_SECRET", "")
LOGIN_LOCK = threading.Lock()
login = None


def issue_code():
    global login
    code = secrets.token_hex(8)
    with LOGIN_LOCK:
        login = (hashlib.sha256(code.encode()).digest(), time.monotonic() + 300)
    return code


def redeem(code):
    global login
    with LOGIN_LOCK:
        if not OWNER or not login or time.monotonic() >= login[1]:
            return False
        if not hmac.compare_digest(
            login[0], hashlib.sha256(str(code).strip().encode()).digest()
        ):
            return False
        login = None
        return True


if DATABASE:
    from psycopg.rows import dict_row
    from psycopg_pool import ConnectionPool

    pool = ConnectionPool(
        DATABASE,
        min_size=0,
        max_size=4,
        kwargs={
            "row_factory": dict_row,
            "prepare_threshold": None,
            "sslmode": "require",
        },
    )


def conn():
    if DATABASE:
        return pool.connection()
    c = sqlite3.connect(DB, timeout=20)
    c.row_factory = sqlite3.Row
    return c


def execute(c, sql, params=()):
    return c.execute(sql.replace("?", "%s") if DATABASE else sql, params)


def init():
    with conn() as c:
        schema = """CREATE TABLE IF NOT EXISTS tracks(id TEXT PRIMARY KEY, unique_id TEXT UNIQUE, file_id TEXT, title TEXT, artist TEXT, album TEXT, size INTEGER, message_id INTEGER, hidden INTEGER DEFAULT 0); CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,url TEXT,status TEXT,detail TEXT,follow INTEGER,created INTEGER); CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
        CREATE TABLE IF NOT EXISTS profiles(id TEXT PRIMARY KEY, name TEXT NOT NULL, digest TEXT UNIQUE);
        CREATE TABLE IF NOT EXISTS library(profile TEXT, track TEXT, saved BIGINT, PRIMARY KEY(profile,track));
        CREATE TABLE IF NOT EXISTS updates(id BIGINT PRIMARY KEY, payload TEXT);
        CREATE TABLE IF NOT EXISTS uploads(digest TEXT PRIMARY KEY, track TEXT);"""
        for sql in schema.split(";"):
            if sql.strip():
                execute(c, sql)
        columns = [
            "duration INTEGER DEFAULT 0",
            "cover TEXT",
            "added BIGINT DEFAULT 0",
            "digest TEXT",
            "position_no INTEGER DEFAULT 0",
            "release_key TEXT",
            "art_url TEXT",
            "source_page TEXT",
        ]
        for field in columns:
            if DATABASE:
                execute(c, "ALTER TABLE tracks ADD COLUMN IF NOT EXISTS " + field)
            elif field.split()[0] not in [
                r["name"] for r in execute(c, "PRAGMA table_info(tracks)")
            ]:
                execute(c, "ALTER TABLE tracks ADD COLUMN " + field)
        if DATABASE:
            for table in ("tracks", "jobs", "settings", "updates", "uploads", "profiles", "library"):
                execute(c, "ALTER TABLE " + table + " ENABLE ROW LEVEL SECURITY")
        # Only the original library is migrated. Never re-add deleted songs on startup.
        if execute(c, "INSERT INTO profiles VALUES('owner','Владелец',NULL) ON CONFLICT DO NOTHING").rowcount:
            execute(c, "INSERT INTO library SELECT 'owner',id,added FROM tracks WHERE hidden=0")
        # Keep history for existing installations without restarting retired imports.
        execute(
            c,
            "UPDATE jobs SET status='retired',detail='Импорт по ссылкам отключён' "
            "WHERE status IN ('queued','running','error','cancelled')",
        )


def tg(method, data=None, files=None, timeout=35):
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TOKEN}/{method}",
            data=data,
            files=files,
            timeout=timeout,
        )
        result = r.json()
        if result.get("ok"):
            return result["result"]
    except (requests.RequestException, ValueError):
        pass
    raise RuntimeError("Telegram API: " + method + " не выполнен")


def say(chat, text, markup=None):
    try:
        tg(
            "sendMessage",
            {
                "chat_id": chat,
                "text": text,
                **({"reply_markup": json.dumps(markup)} if markup else {}),
            },
        )
    except RuntimeError:
        pass


def normalize(x):
    return x.strip().lower()


ACCOUNT_LIMIT = 5  # Includes the owner.


def create_profile(name):
    if not isinstance(name, str) or not name.strip() or len(name) > 48:
        raise ValueError()
    code = secrets.token_hex(12)
    with conn() as c:
        # Serialize the count and insert across simultaneous invitations.
        if DATABASE:
            execute(c, "SELECT id FROM profiles WHERE id='owner' FOR UPDATE")
        else:
            execute(c, "BEGIN IMMEDIATE")
        count = execute(c, "SELECT COUNT(*) AS n FROM profiles WHERE digest IS NOT NULL").fetchone()["n"]
        if count + 1 >= ACCOUNT_LIMIT:
            return None
        execute(c, "INSERT INTO profiles VALUES(?,?,?)", (
            secrets.token_hex(16), name.strip(), hashlib.sha256(code.encode()).hexdigest()
        ))
    return code


def profile_for_code(code):
    if redeem(code):
        return "owner"
    if not OWNER or not TOKEN or not isinstance(code, str):
        return None
    with conn() as c:
        row = execute(c, "SELECT id FROM profiles WHERE digest=?",
                      (hashlib.sha256(code.strip().lower().encode()).hexdigest(),)).fetchone()
    return row["id"] if row else None


def attach(c, profile, tid, saved=None):
    execute(c, "INSERT INTO library VALUES(?,?,?) ON CONFLICT DO NOTHING",
            (profile, tid, saved or time.time_ns()))
    if profile == "owner":
        execute(c, "UPDATE tracks SET hidden=0 WHERE id=?", (tid,))


def pref_key(profile):
    return "prefs" if profile == "owner" else "prefs:" + profile


def preferences(profile="owner"):
    with conn() as c:
        r = execute(c, "SELECT v FROM settings WHERE k=?", (pref_key(profile),)).fetchone()
    stored = json.loads(r["v"]) if r else {}
    options = stored.get("options", {})
    for field in ("theme", "sound", "discover"):
        options.pop(field, None)
    return {"options": options, "likes": stored.get("likes", []), "opens": stored.get("opens", {})}


def save_preferences(p, profile="owner"):
    with conn() as c:
        execute(
            c,
            "INSERT INTO settings VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (pref_key(profile), json.dumps(p, ensure_ascii=False)),
        )


def backup_mac(data):
    payload = json.dumps(
        data, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return hmac.new(
        TOKEN.encode(),
        ("backup:" + str(OWNER) + ":" + payload).encode(),
        hashlib.sha256,
    ).hexdigest()


def restore(data):
    signature = data.pop("signature", "")
    if (
        not TOKEN
        or not OWNER
        or not hmac.compare_digest(signature, backup_mac(data))
        or data.get("version") != 1
    ):
        raise ValueError()
    fields = "id,unique_id,file_id,title,artist,album,size,message_id,hidden,duration,cover,added,digest,position_no,release_key,art_url,source_page"
    with LOCK, conn() as c:
        if (
            execute(c, "SELECT id FROM tracks LIMIT 1").fetchone()
            or execute(c, "SELECT k FROM settings WHERE k='prefs'").fetchone()
        ):
            raise ValueError()
        for row in reversed(data["tracks"]):
            execute(
                c,
                "INSERT INTO tracks("
                + fields
                + ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                tuple(row.get(k) for k in fields.split(",")),
            )
            if not row.get("hidden"):
                attach(c, "owner", row["id"], row.get("added"))
        if data["prefs"]:
            execute(
                c,
                "INSERT INTO settings VALUES('prefs',?)",
                (json.dumps(data["prefs"]),),
            )


def register_audio(msg, album="", profile="owner"):
    a = msg.get("audio") or {}
    size = int(a.get("file_size") or 0)
    if not a.get("file_id") or not 0 < size <= MAX:
        raise ValueError("Нужен аудиофайл до 20 МБ.")
    artist = (a.get("performer") or "Неизвестный артист")[:200]
    title = (a.get("title") or Path(a.get("file_name", "Аудио")).stem)[:250]
    uid = a["file_unique_id"]
    tid = hashlib.sha256(uid.encode()).hexdigest()[:32]
    with LOCK:
        with conn() as c:
            cur = execute(
                c,
                "INSERT INTO tracks(id,unique_id,file_id,title,artist,album,size,message_id,hidden) VALUES(?,?,?,?,?,?,?,?,1) ON CONFLICT(unique_id) DO NOTHING",
                (
                    tid,
                    uid,
                    a["file_id"],
                    title,
                    artist,
                    album[:200],
                    size,
                    msg.get("message_id", 0),
                ),
            )
            execute(
                c,
                "UPDATE tracks SET duration=?,cover=COALESCE(?,cover),added=CASE WHEN added=0 THEN ? ELSE added END,file_id=? WHERE id=?",
                (
                    a.get("duration", 0),
                    (a.get("thumbnail") or {}).get("file_id"),
                    time.time_ns(),
                    a["file_id"],
                    tid,
                ),
            )
            attach(c, profile, tid)
    return bool(cur.rowcount)


wake = threading.Event()


def receive():
    while True:
        try:
            with conn() as c:
                row = execute(
                    c,
                    "SELECT * FROM updates WHERE payload IS NOT NULL ORDER BY id LIMIT 1",
                ).fetchone()
            if not row:
                wake.wait(30)
                wake.clear()
                continue
            handle_update(json.loads(row["payload"]))
            with conn() as c:
                execute(c, "UPDATE updates SET payload=NULL WHERE id=?", (row["id"],))
        except Exception:
            logging.warning("Telegram update failed")
            time.sleep(10)


def read_photo(photo):
    f = tg("getFile", {"file_id": photo["file_id"]})
    if not 0 < f.get("file_size", 0) <= 5000000:
        raise ValueError()
    r = requests.get(
        f"https://api.telegram.org/file/bot{TOKEN}/{f['file_path']}",
        allow_redirects=False,
        timeout=20,
    )
    if r.status_code != 200:
        raise ValueError()
    return subprocess.run(
        ["tesseract", "stdin", "stdout", "-l", "rus+eng", "--psm", "6"],
        input=r.content,
        capture_output=True,
        timeout=45,
        check=True,
    ).stdout.decode()


def draft_playlist(text):
    lines = [" ".join(x.split()) for x in text.splitlines() if x.strip()]
    with conn() as c:
        old = execute(c, "SELECT v FROM settings WHERE k='draft'").fetchone()
        lines = ((json.loads(old["v"]) if old else []) + lines)[:150]
        execute(
            c,
            "INSERT INTO settings VALUES('draft',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (json.dumps(lines),),
        )
    return lines


def match_lines(lines):
    with conn() as c:
        rows = execute(
            c, "SELECT id,title,artist FROM tracks WHERE hidden=0"
        ).fetchall()
    pairs = {}
    for t in rows:
        title, artist = normalize(t["title"]), normalize(t["artist"])
        for key in (
            artist + " — " + title,
            title + " — " + artist,
            artist + " - " + title,
            title + " - " + artist,
        ):
            pairs.setdefault(key, set()).add(t["id"])
    ids = []
    found = []
    missing = []
    i = 0
    while i < len(lines):
        line = lines[i]
        hits = pairs.get(normalize(line))
        if not hits and i + 1 < len(lines):
            hits = pairs.get(normalize(line + " — " + lines[i + 1]))
            if hits:
                i += 1
                line += " — " + lines[i]
        if hits and len(hits) == 1:
            tid = next(iter(hits))
            if tid not in ids:
                ids.append(tid)
                found.append(line)
        else:
            missing.append(line)
        i += 1
    return ids, found, missing


def import_list(m, text):
    if text == "/clear":
        with conn() as c:
            execute(c, "DELETE FROM settings WHERE k='draft'")
        return say(OWNER, "Черновик очищен.")
    confirm = text.startswith("/confirm ")
    if m.get("photo"):
        try:
            text = read_photo(m["photo"][-1])
        except Exception:
            return say(
                OWNER, "Не удалось прочитать изображение. Пришли список текстом."
            )
    lines = draft_playlist("" if confirm else text)
    ids, found, missing = match_lines(lines)
    if confirm and ids:
        with LOCK:
            prefs = preferences()
            prefs.setdefault("options", {}).setdefault("lists", []).append(
                {"name": text[9:][:80], "ids": ids}
            )
            save_preferences(prefs)
            with conn() as c:
                execute(c, "DELETE FROM settings WHERE k='draft'")
        return say(OWNER, f"Плейлист создан. Треков: {len(ids)}.")
    report = (
        "В медиатеке: "
        + str(len(ids))
        + "\n"
        + "\n".join(found)
        + "\nНет точного совпадения: "
        + str(len(missing))
        + "\n"
        + "\n".join(missing)
    )
    for i in range(0, len(report), 3500):
        say(OWNER, report[i : i + 3500])
    say(
        OWNER,
        "Можно прислать ещё скриншоты или строки «Артист — Трек». Лимит черновика 150 строк. /confirm Название создаст плейлист из совпадений. /clear очистит список.",
    )


IMPORT_LOCK = threading.Lock()


def add_soundcloud(key, profile="owner"):
    if not CHANNEL or not TOKEN:
        raise sc.Issue("Telegram-канал ещё не подключён.")
    row = sc.selected(key)
    if not IMPORT_LOCK.acquire(blocking=False):
        raise sc.Issue("Уже загружается трек. Дождись завершения.")
    try:
        with conn() as c:
            existing = execute(
                c, "SELECT id FROM tracks WHERE source_page=?", (row["page"],)
            ).fetchone()
            if existing:
                attach(c, profile, existing["id"])
                return existing["id"]
        with tempfile.TemporaryDirectory() as folder:
            path = sc.download(row, folder)
            with path.open("rb") as audio:
                try:
                    posted = tg(
                        "sendAudio",
                        {"chat_id": CHANNEL, "performer": row["artist"], "title": row["title"]},
                        files={"audio": ("track.mp3", audio, "audio/mpeg")},
                        timeout=75,
                    )
                except RuntimeError as err:
                    raise sc.Issue("Telegram не принял трек. Проверь права бота в канале.") from err
        register_audio(posted, row["album"], profile)
        tid = hashlib.sha256(posted["audio"]["file_unique_id"].encode()).hexdigest()[:32]
        with conn() as c:
            execute(
                c,
                "UPDATE tracks SET art_url=?,source_page=?,position_no=?,release_key=? WHERE id=?",
                (row["art"], row["page"], row["position"], row["release"], tid),
            )
        return tid
    finally:
        IMPORT_LOCK.release()


pair_codes = {}


def issue_pairing(profile):
    with LOGIN_LOCK:
        now = time.monotonic()
        for key, (target, expires) in list(pair_codes.items()):
            if target == profile or expires <= now:
                del pair_codes[key]
        key = secrets.token_hex(10)
        pair_codes[key] = (profile, now + 300)
    return "/link " + key


def guest_message(uid, text, msg):
    account = "telegram:" + str(uid)
    if text.startswith("/link "):
        with LOGIN_LOCK:
            pair = pair_codes.pop(text[6:].strip(), None)
        if not pair or pair[1] <= time.monotonic():
            return say(uid, "Команда недействительна. Создай новую в настройках Spotyk.")
        with conn() as c:
            execute(c, "INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                    (account, pair[0]))
    elif text == "/unlink":
        with conn() as c:
            execute(c, "DELETE FROM settings WHERE k=?", (account,))
        return say(uid, "Привязка отключена.")
    with conn() as c:
        row = execute(c, "SELECT id FROM profiles JOIN settings ON profiles.id=settings.v "
                         "WHERE settings.k=? AND profiles.digest IS NOT NULL", (account,)).fetchone()
    if not row:
        if text == "/start" or text.startswith("/link ") or msg.get("audio"):
            say(uid, "Войди по личному коду в Spotyk и нажми «Привязать Telegram» в настройках.")
        return
    if msg.get("audio"):
        return upload_audio(msg, uid, row["id"])
    say(uid, "Telegram привязан. Отправь аудиофайл до 20 МБ. Для отключения отправь /unlink.")


def upload_audio(m, uid, profile):
    if not CHANNEL:
        say(uid, "Сначала настрой CHANNEL_ID.")
        return
    try:
        a = m["audio"]
        with conn() as c:
            known = execute(
                c, "SELECT id FROM tracks WHERE unique_id=?", (a["file_unique_id"],)
            ).fetchone()
        if known:
            register_audio(m, profile=profile)
            return say(uid, "Трек в твоей медиатеке.")
        if not 0 < int(a.get("file_size", 0)) <= MAX:
            raise ValueError("Файл должен быть до 20 МБ.")
        posted = tg(
            "sendAudio",
            {
                "chat_id": CHANNEL,
                "audio": a["file_id"],
                "title": a.get("title") or Path(a.get("file_name", "Аудио")).stem,
                "performer": a.get("performer") or "Неизвестный артист",
            },
        )
        register_audio(posted, profile=profile)
        say(uid, "Трек добавлен в облачную медиатеку.")
    except Exception:
        say(uid, "Не удалось добавить файл. Проверь размер и права бота в канале.")


def handle_update(upd):
    m = upd.get("channel_post")
    if m:
        if m["chat"]["id"] == CHANNEL and m.get("audio"):
            try:
                # A bot-posted file is assigned by the initiating upload.
                with conn() as c:
                    known = execute(c, "SELECT 1 FROM tracks WHERE unique_id=?",
                                    (m["audio"]["file_unique_id"],)).fetchone()
                if not known:
                    register_audio(m)
            except ValueError:
                pass
        return
    m = upd.get("message") or {}
    chat = m.get("chat") or {}
    uid = (m.get("from") or {}).get("id")
    text = m.get("text", "").strip()
    if chat.get("type") != "private" or not uid:
        return
    if text == "/id":
        say(chat["id"], f"Твой Telegram ID: {uid}")
        return
    if uid != OWNER:
        return guest_message(uid, text, m)
    if text == "/login":
        say(uid, "Код входа в Spotyk на 5 минут. Никому его не передавай.")
        say(uid, issue_code())
        return
    if text.startswith("/start") or text == "/app":
        markup = (
            {
                "inline_keyboard": [
                    [{"text": "🎵 Открыть Spotyk", "web_app": {"url": APP_URL}}]
                ]
            }
            if APP_URL.startswith("https://")
            else None
        )
        say(
            uid,
            "/login — код для iPhone. Пришли скриншоты или список «Артист — Трек». Отправь аудиофайл до 20 МБ. /id — твой ID. Перешли сообщение из канала, чтобы узнать его ID.",
            markup,
        )
        return
    origin = m.get("forward_origin") or {}
    if origin.get("type") == "channel":
        say(uid, "ID канала: " + str(origin["chat"]["id"]))
    if m.get("audio"):
        upload_audio(m, uid, "owner")
    elif (
        m.get("photo")
        or text == "/clear"
        or text.startswith("/confirm ")
        or (text and not text.startswith(("/", "https://", "http://")) and not origin)
    ):
        import_list(m, text)
    elif text.startswith(("https://", "http://", "/import")):
        say(uid, "Загрузка по ссылкам отключена. Пришли аудиофайл до 20 МБ.")


def validate_init(raw, now=None):
    if not TOKEN or not OWNER:
        return False
    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
        d = dict(pairs)
        if len(pairs) != len(d):
            return False
        received = d.pop("hash")
        check = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
        secret = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
        expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        age = (now if now is not None else time.time()) - int(d["auth_date"])
        return (
            hmac.compare_digest(received, expected)
            and -60 <= age <= 3600
            and json.loads(d["user"])["id"] == OWNER
        )
    except (KeyError, ValueError, TypeError):
        return False


def make_session(profile="owner"):
    value = str(int(time.time()) + 86400) + "." + secrets.token_hex(16) + "." + profile
    return (
        value
        + "."
        + hmac.new(
            TOKEN.encode(), (f"session:{OWNER}:" + value).encode(), hashlib.sha256
        ).hexdigest()
    )


def session_ok(value):
    try:
        base, sig = value.rsplit(".", 1)
        return bool(
            TOKEN
            and OWNER
            and int(base.split(".")[0]) > time.time()
            and hmac.compare_digest(
                sig,
                hmac.new(
                    TOKEN.encode(),
                    (f"session:{OWNER}:" + base).encode(),
                    hashlib.sha256,
                ).hexdigest(),
            )
        )
    except (ValueError, TypeError):
        return False


def byte_range(raw, size):
    if not raw:
        return 0, size - 1, 200
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", raw)
    if not m or not any(m.groups()):
        raise ValueError()
    a, b = m.groups()
    start = int(a) if a else max(0, size - int(b))
    end = min(size - 1, int(b)) if a and b else size - 1
    if start >= size or start > end:
        raise ValueError()
    return start, end, 206


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, data, headers=()):
        b = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(b)))
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def authed(self):
        try:
            value = SimpleCookie(self.headers.get("Cookie", ""))["music_session"].value
            if not session_ok(value):
                return False
            parts = value.split(".")
            self.profile = parts[2] if len(parts) == 4 else "owner"
            if self.profile == "owner":
                return True
            with conn() as c:
                return bool(execute(c, "SELECT id FROM profiles WHERE id=? AND digest IS NOT NULL",
                                    (self.profile,)).fetchone())
        except Exception:
            return False

    def body(self):
        n = int(self.headers.get("Content-Length", "0"))
        limit = 8388608 if self.path == "/api/restore" and self.authed() else 262144
        if (
            not 0 < n <= limit
            or self.headers.get("Content-Type", "").split(";")[0] != "application/json"
        ):
            raise ValueError("Некорректный запрос.")
        d = json.loads(self.rfile.read(n))
        if not isinstance(d, dict):
            raise ValueError("Некорректный запрос.")
        return d

    def do_POST(self):
        try:
            if self.path == "/telegram":
                if not HOOK or not hmac.compare_digest(
                    self.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), HOOK
                ):
                    return self.reply(403, {})
                update = self.body()
                with conn() as c:
                    execute(
                        c,
                        "INSERT INTO updates VALUES(?,?) ON CONFLICT DO NOTHING",
                        (int(update["update_id"]), json.dumps(update)),
                    )
                wake.set()
                return self.reply(200, {"ok": True})
            d = self.body()
            if self.path == "/api/auth":
                profile = profile_for_code(d.get("code", ""))
                if not profile and validate_init(d.get("initData", "")):
                    profile = "owner"
                if not profile:
                    return self.reply(
                        403, {"error": "Код неверный или срок его действия истёк."}
                    )
                return self.reply(
                    200,
                    {"ok": True},
                    [
                        (
                            "Set-Cookie",
                            "music_session="
                            + make_session(profile)
                            + "; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=86400",
                        )
                    ],
                )
            if not self.authed():
                return self.reply(401, {"error": "Нужна авторизация Telegram."})
            if self.path == "/api/logout":
                return self.reply(200, {}, [("Set-Cookie", "music_session=; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=0")])
            if d.get("profile", self.profile) != self.profile:
                return self.reply(409, {"error": "Профиль сменился. Обнови страницу."})
            if self.path in ("/api/profiles", "/api/revoke", "/api/restore") and self.profile != "owner":
                return self.reply(403, {})
            if self.path == "/api/pair" and self.profile != "owner":
                return self.reply(200, {"command": issue_pairing(self.profile)})
            if self.path == "/api/profiles":
                code = create_profile(d.get("name"))
                if not code:
                    return self.reply(422, {"error": "Все места заняты. Отзови один из личных кодов."})
                return self.reply(200, {"code": code})
            if self.path == "/api/revoke":
                with conn() as c:
                    execute(c, "UPDATE profiles SET digest=NULL WHERE id=? AND id<>'owner'", (d.get("id"),))
                return self.reply(200, {})
            if self.path in ("/api/sc/search", "/api/sc/add"):
                try:
                    if self.path == "/api/sc/search":
                        result = sc.search(d.get("query"), d.get("kind", "tracks"))
                    else:
                        result = {"id": add_soundcloud(d.get("key"), self.profile)}
                except sc.Issue as err:
                    return self.reply(400, {"error": str(err)})
                except subprocess.TimeoutExpired:
                    return self.reply(504, {"error": "Загрузка заняла слишком долго. Попробуй другую запись."})
                except Exception as err:
                    logging.warning("SoundCloud %s: %s", self.path, type(err).__name__)
                    return self.reply(502, {"error": "SoundCloud недоступен или ограничил доступ к записи."})
                return self.reply(200, result)
            if self.path == "/api/restore":
                try:
                    restore(d)
                except (ValueError, TypeError):
                    return self.reply(
                        400,
                        {
                            "error": "Нужна пустая база и копия того же владельца с прежним токеном."
                        },
                    )
                return self.reply(200, {"ok": True})
            if self.path == "/api/preferences":
                p = {
                    k: d.get(k, v)
                    for k, v in {
                        "likes": [],
                        "opens": {},
                        "options": {},
                    }.items()
                }
                if not isinstance(p["likes"], list) or any(
                    not isinstance(p[k], dict)
                    for k in ("opens", "options")
                ):
                    raise ValueError("Некорректные настройки.")
                with LOCK:
                    for field in ("theme", "sound", "discover"):
                        p["options"].pop(field, None)
                    save_preferences(p, self.profile)
                return self.reply(200, {"ok": True})
            if self.path in ("/api/remove", "/api/undo"):
                ids = d.get("ids", [d.get("id")])
                if not isinstance(ids, list) or not 1 <= len(ids) <= 2000 or not all(
                    isinstance(t, str) and t for t in ids
                ):
                    raise ValueError()
                ids = sorted(set(ids))
                removing = self.path == "/api/remove"
                expiry = int(time.time()) + 30 if removing else int(d.get("expiry", 0))
                with conn() as c:
                    if removing:
                        saved = []
                        for tid in ids:
                            row = execute(c, "DELETE FROM library WHERE profile=? AND track=? RETURNING saved",
                                          (self.profile, tid)).fetchone()
                            if row is None:
                                raise ValueError("Обнови медиатеку.")
                            saved.append(str(row["saved"]))
                            if self.profile == "owner":
                                execute(c, "UPDATE tracks SET hidden=1 WHERE id=?", (tid,))
                    else:
                        saved = d.get("saved")
                    payload = json.dumps(["undo", self.profile, ids, saved, expiry])
                    signature = hmac.new(TOKEN.encode(), payload.encode(), hashlib.sha256).hexdigest()
                    if not removing:
                        if expiry < time.time() or not hmac.compare_digest(signature, str(d.get("signature"))):
                            return self.reply(403, {"error": "Время отмены истекло."})
                        for tid, timestamp in zip(ids, saved):
                            attach(c, self.profile, tid, int(timestamp))
                return self.reply(200, {"expiry": expiry, "signature": signature, "saved": saved})
            self.reply(404, {"error": "Не найдено"})
        except (ValueError, TypeError, AttributeError):
            self.reply(
                400,
                {
                    "error": "Некорректный запрос. Проверь настройки."
                },
            )
        except Exception:
            self.reply(500, {"error": "Ошибка сервера."})

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            return self.reply(200, {"ok": True, "version": "0.17.0"})
        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/icon.png": ("icon.png", "image/png"),
            "/manifest.webmanifest": (
                "manifest.webmanifest",
                "application/manifest+json",
            ),
            "/themes.js": ("themes.js", "text/javascript"),
            "/themes.css": ("themes.css", "text/css"),
            "/catalog.js": ("catalog.js", "text/javascript"),
            "/studio.js": ("studio.js", "text/javascript"),
        }
        if path in assets:
            name, mime = assets[path]
            b = Path(__file__).with_name(name).read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            return self.wfile.write(b)
        if not self.authed():
            return self.reply(401, {"error": "Нужна авторизация Telegram."})
        if path in ("/api/backup", "/api/profiles") and self.profile != "owner":
            return self.reply(403, {})
        if path == "/api/profiles":
            with conn() as c:
                rows = execute(c, "SELECT id,name FROM profiles WHERE digest IS NOT NULL ORDER BY name").fetchall()
            return self.reply(200, [dict(r) for r in rows])
        if path == "/api/backup":
            with conn() as c:
                rows = execute(
                    c,
                    "SELECT * FROM tracks WHERE id IN (SELECT track FROM library WHERE profile='owner') ORDER BY added DESC"
                    + ("" if DATABASE else ",rowid DESC"),
                ).fetchall()
                settings = execute(
                    c, "SELECT v FROM settings WHERE k='prefs'"
                ).fetchone()
            data = {
                "version": 1,
                "tracks": [dict(r) for r in rows],
                "prefs": json.loads(settings["v"]) if settings else {},
            }
            data["signature"] = backup_mac(data)
            return self.reply(
                200,
                data,
                [("Content-Disposition", 'attachment; filename="spotyk.json"')],
            )
        if path == "/api/library":
            with conn() as c:
                rows = execute(
                    c,
                    "SELECT t.* FROM tracks t JOIN library l ON t.id=l.track WHERE l.profile=? ORDER BY l.saved DESC,t.id",
                    (self.profile,),
                ).fetchall()
            return self.reply(
                200,
                {
                    "tracks": [
                        {
                            "id": r["id"],
                            "title": r["title"],
                            "artists": [r["artist"]],
                            "album": r["album"],
                            "type": "cloud",
                            "duration": r["duration"],
                            "artwork": "/cover/" + r["id"]
                            if r["cover"]
                            else (r["art_url"] or ""),
                            "position": r["position_no"] or 0,
                            "release": r["release_key"] or "",
                            "sourcePage": r["source_page"] or "",
                        }
                        for r in rows
                    ],
                    "prefs": preferences(self.profile),
                    "profile": self.profile,
                },
            )
        if path.startswith("/cover/"):
            with conn() as c:
                r = execute(
                    c,
                    "SELECT cover FROM tracks WHERE id=? AND id IN (SELECT track FROM library WHERE profile=?)",
                    (path.split("/")[-1], self.profile),
                ).fetchone()
            if not r or not r["cover"]:
                return self.reply(404, {})
            try:
                f = tg("getFile", {"file_id": r["cover"]})
                if not 0 < f.get("file_size", 0) <= 1000000:
                    return self.reply(404, {})
                result = requests.get(
                    f"https://api.telegram.org/file/bot{TOKEN}/{f['file_path']}",
                    timeout=10,
                    allow_redirects=False,
                )
                if result.status_code != 200:
                    return self.reply(502, {})
            except Exception:
                return self.reply(502, {})
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Cache-Control", "private, no-store")
            self.end_headers()
            return self.wfile.write(result.content)
        if path.startswith("/audio/"):
            return self.media(path.split("/")[-1])
        self.reply(404, {"error": "Не найдено"})

    def media(self, tid):
        with conn() as c:
            r = execute(
                c, "SELECT file_id,size FROM tracks WHERE id=? AND id IN (SELECT track FROM library WHERE profile=?)", (tid, self.profile)
            ).fetchone()
        if not r:
            return self.reply(404, {"error": "Трек не найден."})
        try:
            f = tg("getFile", {"file_id": r["file_id"]})
            size = int(f.get("file_size") or r["size"])
            start, end, status = byte_range(self.headers.get("Range"), size)
        except ValueError:
            self.send_response(416)
            self.send_header("Content-Range", f"bytes */{size}")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        except Exception:
            return self.reply(502, {"error": "Файл недоступен в Telegram."})
        try:
            # Never redirect to Telegram: its file URL contains the bot token.
            with requests.get(
                f"https://api.telegram.org/file/bot{TOKEN}/{f['file_path']}",
                stream=True,
                timeout=(10, 60),
                headers={
                    "Accept-Encoding": "identity",
                    "Range": f"bytes={start}-{end}",
                },
                allow_redirects=False,
            ) as upstream:
                if upstream.status_code not in (200, 206):
                    return self.reply(502, {"error": "Telegram не вернул аудио."})
                if (
                    upstream.status_code == 206
                    and upstream.headers.get("Content-Range")
                    != f"bytes {start}-{end}/{size}"
                ):
                    return self.reply(502, {"error": "Некорректный диапазон аудио."})
                skip = start if upstream.status_code == 200 else 0
                remaining = end - start + 1
                self.send_response(status)
                self.send_header(
                    "Content-Type",
                    "audio/mp4"
                    if f["file_path"].lower().endswith(".m4a")
                    else "audio/mpeg",
                )
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "private, no-store")
                self.send_header("Content-Length", str(remaining))
                if status == 206:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                for chunk in upstream.iter_content(65536):
                    if skip >= len(chunk):
                        skip -= len(chunk)
                        continue
                    chunk = chunk[skip:]
                    skip = 0
                    chunk = chunk[:remaining]
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
                    if remaining <= 0:
                        break
        except (requests.RequestException, OSError):
            self.close_connection = True


if __name__ == "__main__":
    if os.getenv("RENDER") and not DATABASE:
        raise SystemExit("DATABASE_URL required on Render")
    if not TOKEN:
        raise SystemExit("BOT_TOKEN required")
    if not APP_URL.startswith("https://") or not re.fullmatch(
        "[a-zA-Z0-9_-]{32,256}", HOOK
    ):
        raise SystemExit("HTTPS PUBLIC_URL and WEBHOOK_SECRET required")
    init()
    tg(
        "setWebhook",
        {
            "url": APP_URL + "/telegram",
            "secret_token": HOOK,
            "allowed_updates": json.dumps(["message", "channel_post"]),
        },
    )
    threading.Thread(target=receive, daemon=True).start()
    ThreadingHTTPServer(
        ("0.0.0.0", int(os.getenv("PORT", "8080"))), Handler
    ).serve_forever()
