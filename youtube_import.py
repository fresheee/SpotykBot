"""YouTube selection and bounded, single-recording audio import."""

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mutagen.mp3 import MP3

HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "music.youtube.com",
    "youtu.be",
}
BASE = "https://www.youtube.com/watch?v="
LIST = "https://www.youtube.com/playlist?list="
LIMIT = 20_000_000


class ImportIssue(ValueError):
    """Fixed messages safe to display in the app and bot."""


def canonical(raw, allow_list=False):
    if isinstance(raw, str) and len(raw) <= 2048:
        u = urlsplit(raw.strip())
        if u.scheme == "https" and u.netloc.lower() in HOSTS:
            q = parse_qs(u.query)
            if allow_list and u.path == "/playlist" and u.netloc.lower() != "youtu.be":
                key = q.get("list", [""])[0]
                if re.fullmatch(r"[A-Za-z0-9_-]{10,100}", key):
                    return LIST + key
            key = ""
            if u.netloc.lower() == "youtu.be":
                key = u.path[1:].rstrip("/")
            elif u.path == "/watch" and len(q.get("v", [])) == 1:
                key = q["v"][0]
            elif u.path.startswith(("/shorts/", "/embed/", "/live/")):
                key = u.path.split("/", 2)[2].rstrip("/")
            if re.fullmatch(r"[A-Za-z0-9_-]{11}", key):
                return BASE + key
    raise ImportIssue(
        "Нужна HTTPS-ссылка на видео YouTube."
        if not allow_list
        else "Проверь ссылку на видео или плейлист YouTube."
    )


def describe(log):
    log = log.lower()
    if "sign in" in log or "login required" in log:
        return "YouTube требует входа. Отправь свой файл боту."
    if "private video" in log or "unavailable" in log:
        return "Видео закрыто или недоступно."
    if "429" in log:
        return "YouTube ограничил частоту запросов. Повтори позже."
    if "403" in log:
        return "Запрос к YouTube отклонён (403)."
    if "match filter" in log or "max-filesize" in log:
        return "Прямая трансляция или слишком длинная запись."
    if "ffmpeg" in log:
        return "Не удалось преобразовать звук в MP3."
    if "proxyerror" in log or "timed out" in log:
        return "Нет подключения к YouTube."
    return "YouTube не вернул доступное аудио. Проверь ссылку или отправь файл боту."


def run(td, options, target, timeout):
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
            "HTTP_PROXY",
            "HTTPS_PROXY",
            "NO_PROXY",
        )
    }
    env.update(HOME=td, TMPDIR=td, XDG_CONFIG_HOME=td)
    command = [
        sys.executable,
        "-m",
        "yt_dlp",
        "--ignore-config",
        "--no-cache-dir",
        "--no-progress",
        "--socket-timeout",
        "12",
        "--retries",
        "1",
        "--extractor-retries",
        "1",
        "--fragment-retries",
        "1",
        *options,
        "--",
        target,
    ]
    try:
        proc = subprocess.run(
            command, cwd=td, env=env, capture_output=True, timeout=timeout
        )
    except subprocess.TimeoutExpired:
        raise ImportIssue("YouTube не ответил вовремя. Повтори позже.")
    if proc.returncode:
        raise ImportIssue(describe(proc.stderr.decode(errors="replace")))
    try:
        return json.loads(proc.stdout)
    except (ValueError, TypeError):
        raise ImportIssue("Не удалось прочитать данные YouTube.")


def video(url, info=None):
    info = info or {}
    url = canonical(url)
    return dict(
        source="YouTube",
        page=url,
        media=url,
        artist=str(
            info.get("artist")
            or info.get("channel")
            or info.get("uploader")
            or "YouTube"
        )[:190],
        title=str(info.get("track") or info.get("title") or url[-11:])[:190],
        art="https://i.ytimg.com/vi/" + url[-11:] + "/hqdefault.jpg",
        duration=int(info.get("duration") or 0),
    )


def lookup(query):
    q = " ".join(query.split())
    if not 2 <= len(q) <= 512:
        raise ImportIssue("Введи название песни или ссылку YouTube.")
    is_url = "://" in q
    target = canonical(q, True) if is_url else "ytsearch7:" + q
    if target.startswith(BASE):
        return [video(target)]
    playlist = target.startswith(LIST)
    with tempfile.TemporaryDirectory(prefix="yt-list-") as td:
        info = run(
            td,
            [
                "--flat-playlist",
                "--skip-download",
                "--dump-single-json",
                "--playlist-end",
                "51" if playlist else "7",
            ],
            target,
            35,
        )
    entries = info.get("entries") or []
    if playlist and (len(entries) > 50 or (info.get("playlist_count") or 0) > 50):
        raise ImportIssue("В плейлисте больше 50 видео. Выбери отдельные записи.")
    rows = []
    for i, entry in enumerate(entries, 1):
        if (
            not entry
            or not re.fullmatch(r"[\w-]{11}", entry.get("id") or "", re.ASCII)
            or entry.get("availability")
            in ("private", "premium_only", "subscriber_only", "needs_auth")
            or entry.get("live_status") in ("is_live", "is_upcoming")
        ):
            if playlist:
                raise ImportIssue(
                    "Есть закрытые или недоступные видео. Добавь нужные записи по отдельности."
                )
            continue
        row = video(BASE + entry["id"], entry)
        if playlist:
            row.update(
                album=str(info.get("title") or "YouTube")[:180],
                release="yt:" + target.split("=")[-1],
                position=i,
            )
        rows.append(row)
    if not rows:
        raise ImportIssue("Не найдено доступных видео.")
    return rows


def convert(src, dest):
    try:
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-i",
                str(src),
                "-map",
                "0:a:0",
                "-vn",
                "-map_metadata",
                "-1",
                "-b:a",
                "128k",
                "-fs",
                str(LIMIT + 65536),
                str(dest),
            ],
            timeout=120,
            check=True,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        raise ImportIssue("Не удалось преобразовать звук в MP3.")
    if not 0 < dest.stat().st_size <= LIMIT:
        raise ImportIssue("Получился MP3 больше 20 МБ.")
    if not MP3(dest).info.length:
        raise ImportIssue("Пустой аудиофайл.")
    return dest


def download(item, td):
    target = canonical(item["page"])
    info = run(
        td,
        [
            "--no-playlist",
            "--abort-on-error",
            "--format",
            "bestaudio",
            "--max-filesize",
            "48M",
            "--match-filter",
            "!is_live & duration <= 1240",
            "--output",
            "source.%(ext)s",
            "--no-simulate",
            "--dump-single-json",
        ],
        target,
        300,
    )
    files = [f for f in Path(td).glob("source.*") if f.suffix not in (".part", ".ytdl")]
    if len(files) != 1 or info.get("id") != target[-11:]:
        raise ImportIssue("Видео недоступно или длиннее 20 мин 40 с.")
    if info.get("duration", 0) > 1240 or info.get("is_live"):
        raise ImportIssue("Запись слишком длинная или идёт прямой эфир.")
    item.update(video(target, info))
    if not item.get("album") and info.get("album"):
        item.update(
            album=str(info["album"])[:180], position=int(info.get("track_number") or 0)
        )
    return convert(files[0], Path(td) / "track.mp3")
