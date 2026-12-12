import hashlib
import hmac
import json
import logging
import os
import queue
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

import catalog
import requests
from mutagen import File as AudioFile

TOKEN = os.getenv("BOT_TOKEN", "")
OWNER = int(os.getenv("OWNER_ID", "0"))
CHANNEL = int(os.getenv("CHANNEL_ID", "0"))
APP_URL = (os.getenv("PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL", "")).rstrip("/")
ROOT = Path(os.getenv("DATA_DIR", "/data"))
ROOT.mkdir(parents=True, exist_ok=True)
DB = ROOT / "library.sqlite"
MAX = 20_000_000
MAX_TRACKS = 50
JOBS = queue.Queue()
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
            for table in ("tracks", "jobs", "settings", "updates", "uploads"):
                execute(c, "ALTER TABLE " + table + " ENABLE ROW LEVEL SECURITY")
        execute(
            c,
            "UPDATE jobs SET status='queued',detail='Возобновление' WHERE status='running'",
        )
        pending = execute(
            c, "SELECT * FROM jobs WHERE status='queued' ORDER BY created"
        ).fetchall()
    for r in pending:
        JOBS.put((r["id"], r["url"], r["follow"]))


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


def preferences():
    with conn() as c:
        r = execute(c, "SELECT v FROM settings WHERE k='prefs'").fetchone()
    return (
        json.loads(r["v"])
        if r
        else {"follow": [], "custom": [], "likes": [], "opens": {}, "artistOpens": {}}
    )


def save_preferences(p):
    with conn() as c:
        execute(
            c,
            "INSERT INTO settings VALUES('prefs',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
            (json.dumps(p, ensure_ascii=False),),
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
        if data["prefs"]:
            execute(
                c,
                "INSERT INTO settings VALUES('prefs',?)",
                (json.dumps(data["prefs"]),),
            )


def register_audio(msg, album="", follow=True):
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
                "INSERT INTO tracks(id,unique_id,file_id,title,artist,album,size,message_id) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(unique_id) DO NOTHING",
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
            execute(
                c,
                "UPDATE tracks SET hidden=0, album=CASE WHEN ?<>'' THEN ? ELSE album END WHERE id=?",
                (album[:200], album[:200], tid),
            )
        if follow and artist != "Неизвестный артист":
            p = preferences()
            aid = normalize(artist)
            if aid not in p["follow"]:
                p["follow"].append(aid)
            if not any(x["id"] == aid for x in p["custom"]):
                p["custom"].append(
                    {"id": aid, "name": artist, "url": "", "genre": "Исполнитель"}
                )
            save_preferences(p)
    return bool(cur.rowcount)


def spotify_url(raw):
    try:
        u = urlsplit(raw.strip())
        m = re.fullmatch(
            r"/(?:intl-[a-zA-Z-]+/)?(track|album|playlist)/([a-zA-Z0-9]{22})/?", u.path
        )
        if u.scheme == "https" and u.netloc == "open.spotify.com" and m:
            return "https://open.spotify.com/" + m[1] + "/" + m[2]
    except ValueError:
        pass
    raise ValueError("Нужна ссылка open.spotify.com на трек, альбом или плейлист.")


def enqueue(raw, follow=True):
    if not CHANNEL:
        raise ValueError("Сначала настрой CHANNEL_ID.")
    return queue_job(spotify_url(raw), follow)


def queue_job(url, follow):
    if not CHANNEL:
        raise ValueError("Сначала настрой CHANNEL_ID.")
    jid = secrets.token_hex(12)
    with LOCK, conn() as c:
        if (
            execute(
                c,
                "SELECT count(*) AS total FROM jobs WHERE status IN ('queued','running')",
            ).fetchone()["total"]
            >= 3
        ):
            raise ValueError("Очередь заполнена.")
        execute(
            c,
            "INSERT INTO jobs VALUES(?,?,?,?,?,?)",
            (jid, url, "queued", "В очереди", int(follow), int(time.time())),
        )
    JOBS.put((jid, url, follow))
    return jid


def cancelled(jid):
    with conn() as c:
        return (
            execute(c, "SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()[
                "status"
            ]
            == "cancelled"
        )


def job_status(jid, status, detail):
    with conn() as c:
        execute(
            c,
            "UPDATE jobs SET status=?,detail=? WHERE id=? AND status<>'cancelled'",
            (status, detail, jid),
        )


def import_problem(output, code):
    log = output.lower()
    if "no space left" in log:
        return "На сервере закончилось временное место."
    if code in (-9, 137):
        return "Процесс остановлен сервером. Проверь лимит памяти Railway."
    if "unrecognized arguments" in log or "invalid choice" in log:
        return "Версия spotDL не поддерживает параметры запуска."
    if "ffmpegerror" in log or "ffmpeg is not installed" in log:
        return "Ошибка обработки звука FFmpeg."
    if "429" in log or "too many requests" in log:
        return "Источник ограничил частоту запросов. Повтори позже."
    if "check_ytmusic_connection" in log:
        return "spotDL не смог подключиться к YouTube Music перед поиском."
    if "sign in to confirm" in log or "not a bot" in log:
        return "Источник аудио требует подтверждения входа."
    if "certificate_verify_failed" in log:
        return "Не удалось проверить сертификат источника."
    if "invalid_client" in log or "invalid client" in log:
        return "Spotify отклонил авторизацию приложения."
    if "403 forbidden" in log or "http error 403" in log:
        return "Источник отклонил запрос сервера (403)."
    if "no results" in log or "no matching" in log or "lookuperror" in log:
        return "Не найдено подходящей записи."
    if "failed to fetch secrets" in log or "spotipy" in log or "spotifyerror" in log:
        return "Не удалось получить данные из каталога Spotify."
    if "downloaderror" in log or "audioprovidererror" in log:
        return "Источник аудио не вернул запись."
    if "timeout" in log or "connectionerror" in log:
        return "Сбой соединения с музыкальным сервисом."
    return f"spotDL не создал MP3 (код завершения {code})."


def download_audio(url, td):
    # Keep provider output private. It can contain signed URLs and credentials.
    command = [
        "spotdl",
        "download",
        url,
        "--output",
        "{track-id} - {title}.{output-ext}",
        "--format",
        "mp3",
        "--threads",
        "1",
        "--bitrate",
        "128k",
        "--simple-tui",
    ]
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        in (
            "PATH",
            "LANG",
            "LC_ALL",
            "SSL_CERT_FILE",
            "REQUESTS_CA_BUNDLE",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
        )
    }
    env.update(HOME=td, TMPDIR=td, XDG_CONFIG_HOME=td, PYTHONUNBUFFERED="1")
    deadline = time.monotonic() + 1800
    for provider in ("youtube-music", "youtube"):
        with tempfile.TemporaryFile(dir=td) as log:
            try:
                result = subprocess.run(
                    command + ["--audio", provider],
                    cwd=td,
                    env=env,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=max(1, deadline - time.monotonic()),
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError("Истекло время обработки spotDL.")
            except FileNotFoundError:
                raise RuntimeError("На сервере не установлен spotDL.")
            files = sorted(Path(td).glob("*.mp3"))
            if files:
                return result, files
            log.seek(max(0, log.tell() - 65536))
            output = log.read().decode(errors="replace")
        reason = import_problem(output, result.returncode)
        logging.warning(
            "spotDL provider=%s exit=%d: %s", provider, result.returncode, reason
        )
        # Retry only if initialization failed before any track was searched.
        if (
            provider == "youtube-music"
            and "check_ytmusic_connection" in output
            and "Processing query:" not in output
            and result.returncode
        ):
            continue
        raise RuntimeError(reason + " Можно отправить разрешённый MP3 до 20 МБ боту.")


def catalog_worker(jid, items, follow):
    saved = existing = 0
    failed = []
    for i, item in enumerate(items, 1):
        if cancelled(jid):
            return
        job_status(
            jid,
            "running",
            f"{i}/{len(items)} · {item['artist']} — {item['title']} · добавлено {saved}",
        )
        try:
            with tempfile.TemporaryDirectory(prefix="spotyk-") as td:
                path = catalog.fetch_audio(item, td)
                if cancelled(jid):
                    return
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
                with conn() as c:
                    known = execute(
                        c, "SELECT id FROM tracks WHERE digest=?", (digest,)
                    ).fetchone()
                    if known:
                        execute(
                            c, "UPDATE tracks SET hidden=0 WHERE id=?", (known["id"],)
                        )
                        existing += 1
                        continue
                with path.open("rb") as stream:
                    posted = tg(
                        "sendAudio",
                        {
                            "chat_id": CHANNEL,
                            "performer": item["artist"],
                            "title": item["title"],
                            "caption": (
                                item["source"]
                                + " · "
                                + item["page"]
                                + " "
                                + item.get("license", "")
                            )[:950],
                        },
                        files={"audio": ("track.mp3", stream, "audio/mpeg")},
                        timeout=120,
                    )
                posted["audio"].update(performer=item["artist"], title=item["title"])
                register_audio(posted, item.get("album", ""), follow)
                uid = posted["audio"]["file_unique_id"]
                with conn() as c:
                    execute(
                        c,
                        "UPDATE tracks SET digest=?,position_no=?,release_key=?,art_url=?,source_page=? WHERE unique_id=?",
                        (
                            digest,
                            item.get("position", 0),
                            item.get("release", ""),
                            item.get("art", ""),
                            item["page"],
                            uid,
                        ),
                    )
                    execute(
                        c,
                        "INSERT INTO uploads VALUES(?,?) ON CONFLICT DO NOTHING",
                        (digest, uid),
                    )
                saved += 1
        except Exception as e:
            reason = "файл недоступен"
            if isinstance(e, RuntimeError):
                reason = "ошибка Telegram"
            elif isinstance(e, ValueError) and str(e) in (
                "Больше 20 МБ",
                "Неподдерживаемый файл",
            ):
                reason = str(e)
            elif isinstance(e, subprocess.SubprocessError):
                reason = "ошибка конвертации"
            failed.append(item["title"][:45] + " (" + reason + ")")
            logging.warning("catalog import: %s %s", item["source"], type(e).__name__)
    if cancelled(jid):
        return
    detail = f"Добавлено {saved} из {len(items)} · уже есть {existing}."
    if failed:
        detail += " Пропущено: " + ", ".join(failed)
    job_status(jid, "error" if failed else "done", detail)
    say(OWNER, detail[:4000])


def worker():
    while True:
        jid, url, follow = JOBS.get()
        done = skipped = duplicates = 0
        try:
            if cancelled(jid):
                continue
            if url.startswith("catalog:"):
                catalog_worker(jid, json.loads(url[8:]), follow)
                continue
            job_status(jid, "running", "spotDL обрабатывает ссылку")
            with tempfile.TemporaryDirectory(prefix="music-import-") as td:
                result, files = download_audio(url, td)
                skipped = max(0, len(files) - MAX_TRACKS)
                for f in files[:MAX_TRACKS]:
                    if cancelled(jid):
                        break
                    if not 0 < f.stat().st_size <= MAX:
                        skipped += 1
                        continue
                    try:
                        digest = hashlib.sha256(f.read_bytes()).hexdigest()
                        with conn() as c:
                            if execute(
                                c, "SELECT track FROM uploads WHERE digest=?", (digest,)
                            ).fetchone():
                                skipped += 1
                                duplicates += 1
                                continue
                        tags = AudioFile(f, easy=True)
                        get = lambda k, d: tags.get(k, [d])[0] if tags else d
                        title = get("title", f.stem)
                        artist = get("artist", "Неизвестный артист")
                        album = get("album", "")
                        with f.open("rb") as stream:
                            msg = tg(
                                "sendAudio",
                                {
                                    "chat_id": CHANNEL,
                                    "title": title[:250],
                                    "performer": artist[:200],
                                },
                                files={"audio": (f.name, stream, "audio/mpeg")},
                                timeout=120,
                            )
                        if register_audio(msg, album, follow):
                            done += 1
                        else:
                            skipped += 1
                            duplicates += 1
                        with conn() as c:
                            execute(
                                c,
                                "INSERT INTO uploads VALUES(?,?) ON CONFLICT DO NOTHING",
                                (digest, msg["audio"]["file_unique_id"]),
                            )
                    except Exception:
                        skipped += 1
                    job_status(
                        jid,
                        "running",
                        f"В канал добавлено: {done}, пропущено: {skipped}",
                    )
                if not done and not skipped:
                    raise RuntimeError("Нет доступных файлов.")
                if cancelled(jid):
                    continue
                status = "done" if done or duplicates else "error"
                detail = f"Добавлено: {done}. Пропущено: {skipped}." + (
                    " spotDL завершился с ошибкой; импорт мог быть неполным."
                    if result.returncode
                    else ""
                )
                job_status(jid, status, detail)
                say(OWNER, detail)
        except Exception as e:
            detail = (
                str(e) if isinstance(e, RuntimeError) else "Ошибка обработки импорта."
            ) + f" Добавлено: {done}."
            job_status(jid, "error", detail)
            say(OWNER, detail)
        finally:
            JOBS.task_done()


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


def handle_update(upd):
    m = upd.get("channel_post")
    if m:
        if m["chat"]["id"] == CHANNEL and m.get("audio"):
            try:
                register_audio(m, follow=False)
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
        return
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
            "/login — код для iPhone. Пришли скриншоты или список «Артист — Трек». Отправь разрешённый MP3 или /import ССЫЛКА (подтверждая право на скачивание). /id — твой ID. Перешли сообщение из канала, чтобы узнать его ID.",
            markup,
        )
        return
    origin = m.get("forward_origin") or {}
    if origin.get("type") == "channel":
        say(uid, "ID канала: " + str(origin["chat"]["id"]))
    if m.get("audio"):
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
                register_audio(m)
                return say(uid, "Трек уже есть в канале.")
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
            register_audio(posted)
            say(uid, "Трек добавлен в облачную медиатеку.")
        except Exception:
            say(uid, "Не удалось добавить файл. Проверь размер и права бота в канале.")
    elif text.startswith("/import "):
        try:
            jid = enqueue(text[8:].strip())
            say(uid, "Импорт поставлен в очередь: " + jid)
        except ValueError as e:
            say(uid, str(e))
    elif (
        m.get("photo")
        or text == "/clear"
        or text.startswith("/confirm ")
        or (text and not text.startswith(("/", "https://", "http://")) and not origin)
    ):
        import_list(m, text)
    elif text.startswith("https://open.spotify.com/"):
        say(
            uid,
            "Если у тебя есть разрешение на скачивание, отправь команду /import "
            + text,
        )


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


def make_session():
    value = str(int(time.time()) + 86400) + "." + secrets.token_hex(16)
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
            return session_ok(
                SimpleCookie(self.headers.get("Cookie", ""))["music_session"].value
            )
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
                if not (
                    redeem(d.get("code", "")) or validate_init(d.get("initData", ""))
                ):
                    return self.reply(
                        403, {"error": "Запроси новый код командой /login у бота."}
                    )
                return self.reply(
                    200,
                    {"ok": True},
                    [
                        (
                            "Set-Cookie",
                            "music_session="
                            + make_session()
                            + "; Path=/; HttpOnly; Secure; SameSite=Strict; Max-Age=86400",
                        )
                    ],
                )
            if not self.authed():
                return self.reply(401, {"error": "Нужна авторизация Telegram."})
            if self.path in ("/api/catalog", "/api/album", "/api/acquire"):
                try:
                    if self.path == "/api/catalog":
                        return self.reply(200, catalog.search(d.get("query", "")))
                    if self.path == "/api/album":
                        return self.reply(200, catalog.album(d["key"]))
                    if d.get("authorized") is not True:
                        raise ValueError("Подтверди разрешение на скачивание.")
                    items = catalog.payload(d["key"])
                    return self.reply(
                        202,
                        {
                            "id": queue_job(
                                "catalog:" + json.dumps(items, ensure_ascii=False),
                                bool(d.get("follow")),
                            )
                        },
                    )
                except ValueError as e:
                    return self.reply(400, {"error": str(e)[:160]})
                except (KeyError, requests.RequestException):
                    return self.reply(
                        502, {"error": "Источник недоступен. Повтори поиск позже."}
                    )
            if self.path in ("/api/cancel", "/api/retry"):
                with conn() as c:
                    row = execute(
                        c, "SELECT * FROM jobs WHERE id=?", (d.get("id"),)
                    ).fetchone()
                    if not row:
                        return self.reply(404, {})
                    if self.path == "/api/cancel":
                        execute(
                            c,
                            "UPDATE jobs SET status='cancelled',detail='Отмена запрошена' WHERE id=? AND status IN ('queued','running')",
                            (row["id"],),
                        )
                        return self.reply(200, {"ok": True})
                if row["status"] not in ("error", "cancelled"):
                    raise ValueError()
                return self.reply(202, {"id": queue_job(row["url"], row["follow"])})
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
            if self.path == "/api/import":
                if d.get("authorized") is not True:
                    raise ValueError("Подтверди разрешение на скачивание.")
                return self.reply(
                    202, {"id": enqueue(d.get("url", ""), bool(d.get("follow", True)))}
                )
            if self.path == "/api/preferences":
                p = {
                    k: d.get(k, v)
                    for k, v in {
                        "follow": [],
                        "custom": [],
                        "likes": [],
                        "opens": {},
                        "artistOpens": {},
                        "options": {},
                    }.items()
                }
                if any(
                    not isinstance(p[k], list) for k in ("follow", "custom", "likes")
                ) or any(
                    not isinstance(p[k], dict)
                    for k in ("opens", "artistOpens", "options")
                ):
                    raise ValueError("Некорректные настройки.")
                with LOCK:
                    save_preferences(p)
                return self.reply(200, {"ok": True})
            if self.path == "/api/remove":
                with conn() as c:
                    execute(c, "UPDATE tracks SET hidden=1 WHERE id=?", (d.get("id"),))
                return self.reply(200, {"ok": True})
            self.reply(404, {"error": "Не найдено"})
        except (ValueError, TypeError, AttributeError):
            self.reply(
                400,
                {
                    "error": "Некорректный запрос или ссылка; проверь настройки и разрешение."
                },
            )
        except Exception:
            self.reply(500, {"error": "Ошибка сервера."})

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/health":
            return self.reply(200, {"ok": True, "version": "0.8.0"})
        assets = {
            "/": ("index.html", "text/html; charset=utf-8"),
            "/icon.png": ("icon.png", "image/png"),
            "/manifest.webmanifest": (
                "manifest.webmanifest",
                "application/manifest+json",
            ),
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
        if path == "/api/backup":
            with conn() as c:
                rows = execute(
                    c,
                    "SELECT * FROM tracks ORDER BY added DESC"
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
                    "SELECT id,title,artist,album,duration,cover,digest,position_no,release_key,art_url,source_page FROM tracks WHERE hidden=0 ORDER BY added DESC"
                    + ("" if DATABASE else ",rowid DESC"),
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
                    "prefs": preferences(),
                },
            )
        if path == "/api/jobs":
            with conn() as c:
                rows = execute(
                    c,
                    "SELECT id,status,detail FROM jobs ORDER BY created DESC LIMIT 10",
                ).fetchall()
            return self.reply(200, [dict(r) for r in rows])
        if path.startswith("/api/jobs/"):
            with conn() as c:
                r = execute(
                    c,
                    "SELECT id,status,detail FROM jobs WHERE id=?",
                    (path.split("/")[-1],),
                ).fetchone()
            return (
                self.reply(200, dict(r))
                if r
                else self.reply(404, {"error": "Задание не найдено."})
            )
        if path.startswith("/cover/"):
            with conn() as c:
                r = execute(
                    c,
                    "SELECT cover FROM tracks WHERE id=? AND hidden=0",
                    (path.split("/")[-1],),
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
                c, "SELECT file_id,size FROM tracks WHERE id=? AND hidden=0", (tid,)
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
    threading.Thread(target=worker, daemon=True).start()
    ThreadingHTTPServer(
        ("0.0.0.0", int(os.getenv("PORT", "8080"))), Handler
    ).serve_forever()
