"""Public SoundCloud selection and single-track conversion for Spotyk."""
import os
import re
import secrets
import subprocess
import threading
import time
from itertools import islice
from pathlib import Path
from urllib.parse import urlsplit

import requests
from soundcloud import SoundCloud


class Issue(Exception):
    pass


CACHE = {}
CACHE_LOCK = threading.Lock()
CLIENT_LOCK = threading.Lock()
_client_id = None


def client():
    global _client_id
    with CLIENT_LOCK:
        if not _client_id or time.monotonic() > _client_id[1]:
            sc = SoundCloud()
            _client_id = (sc.client_id, time.monotonic() + 1800)
            return sc
        return SoundCloud(_client_id[0])


def canonical(raw, short=False):
    u = urlsplit(raw)
    if short and u.scheme == "https" and u.netloc == "on.soundcloud.com" and re.fullmatch(r"/[\w-]+/?", u.path):
        with requests.get(raw, stream=True, timeout=8, allow_redirects=False) as r:
            return canonical(r.headers.get("Location", ""))
    if (u.scheme != "https" or u.netloc not in ("soundcloud.com", "www.soundcloud.com", "m.soundcloud.com")
            or not re.fullmatch(r"/[\w.-]+/(?:sets/)?[\w.-]+/?", u.path)
            or any(part in (".", "..") for part in u.path.split("/"))):
        raise Issue("Нужна публичная ссылка SoundCloud на трек, альбом или плейлист.")
    return "https://soundcloud.com" + u.path.rstrip("/")


def choice(t, album="", position=0, release=""):
    page = canonical(t.permalink_url)
    if "/sets/" in page or t.kind != "track" or not t.public:
        raise Issue("Нужен публичный трек.")
    duration = t.full_duration or t.duration
    reason = ""
    if not t.streamable or t.policy in ("SNIP", "BLOCK") or t.duration + 2000 < duration:
        reason = "Полная запись недоступна"
    elif not 0 < duration <= 1200000:
        reason = "Лимит 20 минут"
    art = t.artwork_url or ""
    row = dict(title=t.title[:200], artist=t.user.username[:150], page=page,
               art=art if art.startswith("https://i1.sndcdn.com/") else "",
               seconds=duration // 1000, album=album, position=position,
               release=release, reason=reason, key=secrets.token_urlsafe(16))
    with CACHE_LOCK:
        if len(CACHE) >= 500:
            CACHE.pop(next(iter(CACHE)))
        CACHE[row["key"]] = (time.monotonic() + 1800, row)
    return row


def selected(key):
    with CACHE_LOCK:
        entry = CACHE.get(str(key))
    if not entry or time.monotonic() > entry[0]:
        raise Issue("Выбор устарел. Повтори поиск.")
    if entry[1]["reason"]:
        raise Issue(entry[1]["reason"])
    return entry[1]


def collection(item):
    art = item.artwork_url or ""
    return {
        "title": item.title[:200], "artist": item.user.username[:150],
        "count": item.track_count, "page": canonical(item.permalink_url),
        "kind": "albums" if item.is_album else "playlists",
        "art": art if art.startswith("https://i1.sndcdn.com/") else "",
    }


def search(query, kind="tracks"):
    if not isinstance(query, str) or not 2 <= len(query.strip()) <= 500:
        raise Issue("Введи название, исполнителя или ссылку.")
    query = query.strip()
    if "://" not in query:
        if kind not in ("tracks", "albums", "playlists"):
            raise Issue("Неизвестная категория.")
        sc = client()
        if kind == "tracks":
            return {"tracks": [choice(t) for t in islice(sc.search_tracks(query, limit=10), 10) if t.public]}
        method = sc.search_albums if kind == "albums" else sc.search_playlists
        rows = {}
        for item in islice(method(query, limit=20), 20):
            if item.public and item.track_count and item.is_album == (kind == "albums"):
                rows[item.id] = collection(item)
            if len(rows) == 10:
                break
        return {"sets": list(rows.values())}

    url = canonical(query, short=True)
    sc = client()
    result = sc.resolve(url)
    if result and result.kind == "track":
        return {"tracks": [choice(result)]}
    if not result or not getattr(result, "tracks", None) or not result.public:
        raise Issue("Трек или подборка недоступны.")
    info = collection(result)
    ids = [t.id for t in result.tracks]
    tracks = {}
    for offset in range(0, len(ids), 50):
        tracks.update((t.id, t) for t in sc.get_tracks(ids[offset:offset+50]))
    songs = []
    for n, tid in enumerate(ids, 1):
        track = tracks.get(tid)
        if track and track.public:
            row = choice(track)
            row["number"] = n
            songs.append(row)
    return {"collection": info, "tracks": songs}


def download(row, folder):
    # Only use a trusted SoundCloud permalink from the server-side selection.
    env = {"HOME": str(folder), "PATH": os.environ["PATH"], "LANG": "C.UTF-8"}
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy", "SSL_CERT_FILE"):
        if name in os.environ:
            env[name] = os.environ[name]
    subprocess.run([
        "scdl", "-l", row["page"], "--no-playlist", "--no-original",
        "--hide-progress", "--name-format", "song", "--path", str(folder),
        "--yt-dlp-args=--compat-options no-certifi --socket-timeout 12 --retries 1 "
        "--max-filesize 32M --abort-on-unavailable-fragments",
    ], cwd=folder, env=env, timeout=120, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    src = next((p for p in Path(folder).glob("song.*") if p.suffix in (".m4a", ".mp3", ".opus")), None)
    if not src:
        raise Issue("SoundCloud не вернул аудио. Выбери другую запись.")
    target = Path(folder) / "track.mp3"
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file",
                    "-i", str(src), "-map", "0:a:0", "-b:a", "128k", "-fs", "20000001",
                    str(target)], check=True, timeout=90, stderr=subprocess.DEVNULL)
    from mutagen.mp3 import MP3
    if target.stat().st_size > 20000000 or MP3(target).info.length + 3 < row["seconds"]:
        raise Issue("Не удалось получить полный трек до 20 МБ.")
    return target
