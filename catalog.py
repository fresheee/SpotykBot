"""Public catalogue adapters. Only opaque, short-lived selection IDs reach the client."""

import concurrent.futures as cf
import html
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlsplit, urljoin
import requests
import youtube_import as yt
from mutagen import File as AudioFile

UA = {"User-Agent": "Spotyk/0.8 (https://github.com/fresheee/SpotykBot)"}
IA = "Internet Archive"
WM = "Wikimedia Commons"
AU = "Audius"
AM = "Apple Music"
JM = "Jamendo"
YT = "YouTube"
LIMIT = 20_000_000
POOL = cf.ThreadPoolExecutor(10)
CACHE = {}
LOCK = threading.Lock()
DOMAINS = {
    IA: ("archive.org",),
    WM: ("upload.wikimedia.org",),
    AU: ("audius.co", "open-audio-validator.com"),
    JM: ("jamendo.com",),
}


def get(url, **params):
    r = requests.get(url, params=params, headers=UA, timeout=(3, 6))
    r.raise_for_status()
    return r.json()


def clean(s):
    if isinstance(s, list):
        s = ", ".join(map(str, s))
    return " ".join(html.unescape(re.sub("<[^>]*>", "", str(s or ""))).split())[:190]


def number(x):
    m = re.match(r"\d+", str(x))
    return int(m[0][:6]) if m else 0


def safe(url, source):
    try:
        u = urlsplit(url)
        return bool(
            u.scheme == "https"
            and u.hostname
            and not u.username
            and u.port in (None, 443)
            and any(
                u.hostname == d or u.hostname.endswith("." + d)
                for d in DOMAINS.get(source, ())
            )
        )
    except (ValueError, TypeError):
        return False


def record(source, artist, title, page, media="", **extra):
    if "art" in extra and not str(extra["art"]).startswith("https://"):
        extra["art"] = ""
    return dict(
        source=source,
        artist=clean(artist) or "Неизвестный артист",
        title=clean(title),
        page=page if str(page).startswith("https://") else "",
        media=media if safe(media, source) else "",
        **extra,
    )


def remember(row):
    key = secrets.token_urlsafe(16)
    with LOCK:
        while len(CACHE) >= 1500:
            CACHE.pop(next(iter(CACHE)))
        CACHE[key] = (time.monotonic() + 1800, row)
    return {
        **{k: v for k, v in row.items() if k not in ("media", "ref", "tracks")},
        "key": key,
        "download": bool(row.get("media")),
    }


def selected(key):
    with LOCK:
        expiry, item = CACHE.get(key, (0, None))
    if not item or expiry < time.monotonic():
        raise ValueError("Повтори поиск — срок выбора истёк.")
    return item


def cc(url):
    return bool(
        re.match(
            r"^https?://(?:www\.)?creativecommons\.org/(?:licenses/(?:by(?:-nc)?(?:-sa|-nd)?)/|publicdomain/(?:zero|mark)/)\d",
            str(url),
        )
    )


def archive(q):
    words = " AND ".join(
        '(creator:"' + w + '" OR title:"' + w + '")' for w in re.findall(r"\w+", q)[:10]
    )
    docs = get(
        "https://archive.org/advancedsearch.php",
        q=f"mediatype:audio AND licenseurl:* AND ({words})",
        output="json",
        rows=7,
        **{
            "fl[]": [
                "identifier",
                "creator",
                "title",
                "licenseurl",
                "format",
                "downloads",
            ],
            "sort[]": "downloads desc",
        },
    )["response"]["docs"]
    for d in docs:
        ref = d["identifier"]
        if not cc(d.get("licenseurl")) or not re.fullmatch(r"[\w.-]+", ref):
            continue
        yield record(
            IA,
            d.get("creator"),
            d.get("title"),
            "https://archive.org/details/" + ref,
            ref=ref,
            kind="release",
            art="https://archive.org/services/img/" + ref,
            license=d["licenseurl"],
        )


def archive_tracks(row):
    ref = row["ref"]
    data = get("https://archive.org/metadata/" + ref)
    meta = data["metadata"]
    if (
        data.get("is_dark")
        or meta.get("access-restricted-item")
        or not cc(meta.get("licenseurl"))
    ):
        return []
    files = [f for f in data["files"] if f["name"].lower().endswith(".mp3")]
    files.sort(
        key=lambda f: (number(f.get("disc")), number(f.get("track")) or 999, f["name"])
    )
    if len(files) > 250:
        return []
    out = []
    for i, f in enumerate(files):
        if ".." in f["name"].split("/"):
            continue
        title = f.get("title") or Path(f["name"]).stem
        media = (
            "https://archive.org/download/" + ref + "/" + quote(f["name"])
            if not f.get("private") and 0 < number_size(f.get("size")) <= LIMIT
            else ""
        )
        out.append(
            record(
                IA,
                f.get("artist") or row["artist"],
                title,
                row["page"],
                media,
                album=row["title"] if len(files) > 1 else "",
                release="ia:" + ref,
                position=i + 1,
                art=row["art"],
                license=meta["licenseurl"],
            )
        )
    return out


def number_size(raw):
    return int(raw) if re.fullmatch("[0-9]{1,14}", str(raw)) else 0


def commons(q):
    pages = (
        get(
            "https://commons.wikimedia.org/w/api.php",
            action="query",
            generator="search",
            gsrsearch=q + " filetype:audio",
            gsrnamespace=6,
            format="json",
            prop="imageinfo",
            iiprop="url|extmetadata|mime|size",
            gsrlimit=7,
        )
        .get("query", {})
        .get("pages", {})
    )
    for p in pages.values():
        x = p["imageinfo"][0]
        m = {k: clean(v["value"]) for k, v in x.get("extmetadata", {}).items()}
        if (
            x["mime"]
            not in (
                "audio/mpeg",
                "audio/ogg",
                "audio/flac",
                "audio/mp4",
                "audio/x-wav",
                "audio/wav",
            )
            or x["size"] > LIMIT
        ):
            continue
        lic = m.get("LicenseUrl", "")
        if not cc(lic) and m.get("LicenseShortName") not in ("Public domain", "CC0"):
            continue
        yield record(
            WM,
            m.get("Artist"),
            m.get("ObjectName") or p["title"],
            x["descriptionurl"],
            x["url"],
            license=lic or m["LicenseShortName"],
        )


def audius(q):
    for d in get("https://api.audius.co/v1/tracks/search", query=q, limit=25)["data"]:
        url = ""
        if (
            d.get("is_downloadable")
            and not d.get("is_download_gated")
            and not d.get("download_conditions")
        ):
            url = (d.get("download") or {}).get("url", "")
        yield record(
            AU,
            d["user"]["name"],
            d["title"],
            "https://audius.co" + d["permalink"],
            url,
            art=(d.get("artwork") or {}).get("150x150", ""),
            license=clean(d.get("license")),
            duration=d.get("duration", 0),
        )


def apple_row(d):
    album = d["wrapperType"] == "collection"
    return record(
        AM,
        d["artistName"],
        d["collectionName"] if album else d["trackName"],
        d.get("collectionViewUrl" if album else "trackViewUrl", ""),
        kind="album" if album else "track",
        ref=d["collectionId"],
        count=d.get("trackCount"),
        album=d.get("collectionName", ""),
        position=number(d.get("discNumber")) * 1000 + number(d.get("trackNumber")),
        art=d.get("artworkUrl100", ""),
        duration=number_size(d.get("trackTimeMillis")) // 1000,
    )


def apple(q, entity):
    for d in get("https://itunes.apple.com/search", term=q, entity=entity, limit=7)[
        "results"
    ]:
        if d.get("collectionId"):
            yield apple_row(d)


def jamendo(q):
    data = get(
        "https://api.jamendo.com/v3.0/tracks/",
        client_id=os.environ["JAMENDO_CLIENT_ID"],
        search=q,
        limit=7,
        format="json",
    )
    if data["headers"]["status"] != "success":
        raise ValueError()
    for d in data["results"]:
        yield record(
            JM,
            d["artist_name"],
            d["name"],
            d["shareurl"],
            d["audiodownload"] if d.get("audiodownload_allowed") is True else "",
            album=d.get("album_name", ""),
            art=d.get("image", ""),
            position=number(d.get("position")),
            license=d.get("license_ccurl", ""),
        )


def youtube(q):
    for d in get(
        "https://www.googleapis.com/youtube/v3/search",
        key=os.environ["YOUTUBE_API_KEY"],
        part="snippet",
        type="video",
        videoCategoryId=10,
        q=q,
        maxResults=6,
    )["items"]:
        s = d["snippet"]
        yield yt.video(
            yt.BASE + d["id"]["videoId"],
            {"channel": clean(s["channelTitle"]), "title": clean(s["title"])},
        )


def search(q):
    q = " ".join(re.findall(r"[\w]+", q))[:100]
    if len(q) < 2:
        raise ValueError("Введи исполнителя или название.")
    adapters = {
        IA: archive,
        WM: commons,
        AU: audius,
        AM: lambda q: apple(q, "song"),
        AM + " · альбомы": lambda q: apple(q, "album"),
    }
    if os.getenv("JAMENDO_CLIENT_ID"):
        adapters[JM] = jamendo
    if os.getenv("YOUTUBE_API_KEY"):
        adapters[YT] = youtube
    futures = {
        name: POOL.submit(lambda fn: list(fn(q)), fn) for name, fn in adapters.items()
    }
    cf.wait(futures.values(), timeout=10)
    rows = []
    failed = []
    for name, f in futures.items():
        if not f.done() or f.exception():
            failed.append(name)
            continue
        rows.extend(f.result())
    # Resolve small archive releases immediately so that single tracks can be added directly.
    pending = {
        i: POOL.submit(archive_tracks, r)
        for i, r in enumerate(rows[:7])
        if r["source"] == IA
    }
    if pending:
        cf.wait(pending.values(), timeout=6)
    for i, f in pending.items():
        if f.done() and not f.exception():
            items = f.result()
            if len(items) == 1:
                rows[i] = items[0]
            elif items:
                rows[i].update(kind="album", tracks=items, count=len(items))
            else:
                rows[i] = None
    tracks = []
    albums = []
    seen = set()
    album_keys = set()
    candidates = []
    for r in rows:
        if not r:
            continue
        if r.get("kind") in ("release", "album"):
            k = (
                r["source"],
                r["title"].casefold(),
                r["artist"].casefold(),
                r.get("count"),
            )
            if k not in album_keys:
                album_keys.add(k)
                albums.append(r)
                candidates.extend(r.get("tracks", [])[:7])
            continue
        candidates.append(r)
    for r in candidates:
        k = (r["source"], r["title"].casefold(), r["artist"].casefold(), r.get("album"))
        if k not in seen:
            tracks.append(r)
            seen.add(k)

    # Mix providers so a prolific uploader cannot occupy the whole first page.
    def ranked(items):
        ranks = {}

        def rank(t):
            provider = t["source"]
            index = ranks.get(provider, 0)
            ranks[provider] = index + 1
            return (index, not t["media"], provider == AM)

        return sorted(items, key=rank)

    tracks = ranked(sorted(tracks, key=lambda r: not r["media"]))
    albums = ranked(albums)
    return {
        "tracks": [remember(r) for r in tracks[:35]],
        "albums": [remember(r) for r in albums],
        "failed": failed,
    }


def album(key):
    row = selected(key)
    if row.get("kind") not in ("album", "release"):
        raise ValueError("Выбери альбом.")
    if row["source"] == AM:
        tracks = [
            apple_row(d)
            for d in get(
                "https://itunes.apple.com/lookup",
                id=row["ref"],
                entity="song",
                limit=200,
            )["results"]
            if d.get("kind") == "song" and d.get("collectionId") == row["ref"]
        ]
        tracks.sort(key=lambda r: r["position"])
    else:
        tracks = row.get("tracks") or archive_tracks(row)
    if not tracks:
        raise ValueError("Нет доступных треков в этом издании.")
    display = [remember(r) for r in tracks[:200]]
    selection = remember(dict(row, tracks=tracks))["key"]
    return {
        "tracks": display,
        "key": selection,
        "count": len(tracks),
        "download": len(tracks) <= 50 and all(t["media"] for t in tracks),
    }


def payload(key):
    item = selected(key)
    items = item.get("tracks", [item])
    if not 1 <= len(items) <= 50 or not all(
        (
            yt.canonical(t["page"]) == t["media"]
            if t["source"] == YT
            else safe(t["media"], t["source"])
        )
        for t in items
    ):
        raise ValueError("Нет разрешённого файла для импорта.")
    return items


def fetch_audio(item, folder):
    url = item["media"]
    raw = Path(folder) / "original"
    for _ in range(6):
        if not safe(url, item["source"]):
            raise ValueError("Недоступный адрес файла")
        with requests.get(
            url, headers=UA, stream=True, timeout=(5, 25), allow_redirects=False
        ) as r:
            if r.is_redirect:
                url = urljoin(url, r.headers["Location"])
                continue
            r.raise_for_status()
            if number_size(r.headers.get("Content-Length")) > LIMIT:
                raise ValueError("Больше 20 МБ")
            with raw.open("wb") as out:
                for chunk in r.iter_content(65536):
                    if out.tell() + len(chunk) > LIMIT:
                        raise ValueError("Больше 20 МБ")
                    out.write(chunk)
            break
    else:
        raise ValueError("Слишком много перенаправлений")
    audio = AudioFile(raw)
    if not audio or not 0 < audio.info.length < 7200:
        raise ValueError("Неподдерживаемый файл")
    if "audio/mpeg" in audio.mime:
        return raw
    mp3 = Path(folder) / "track.mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-protocol_whitelist",
            "pipe",
            "-i",
            "pipe:0",
            "-map",
            "0:a:0",
            "-vn",
            "-b:a",
            "128k",
            "-fs",
            str(LIMIT + 65536),
            str(mp3),
        ],
        input=raw.read_bytes(),
        timeout=120,
        check=True,
        stderr=subprocess.DEVNULL,
    )
    if not 0 < mp3.stat().st_size <= LIMIT:
        raise ValueError("Больше 20 МБ")
    return mp3
