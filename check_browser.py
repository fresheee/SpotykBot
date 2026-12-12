import io
import math
import os
import struct
import tempfile
import threading
import wave

os.environ.pop("DATABASE_URL", None)
os.environ.update(
    DATA_DIR=tempfile.mkdtemp(), BOT_TOKEN="test", OWNER_ID="42", CHANNEL_ID="-1"
)
import server as s

data = io.BytesIO()
with wave.open(data, "wb") as f:
    f.setparams((1, 2, 44100, 0, "NONE", ""))
    f.writeframes(
        b"".join(
            struct.pack("<h", int(1500 * math.sin(2 * math.pi * 62 * i / 44100)))
            for i in range(44100 * 12)
        )
    )
from playwright.sync_api import sync_playwright

s.init()
s.register_audio(
    {
        "audio": {
            "file_size": 100,
            "file_id": "f",
            "file_unique_id": "u",
            "performer": "Artist",
            "title": "Song",
        }
    }
)
s.register_audio(
    {
        "audio": {
            "file_size": 100,
            "file_id": "f2",
            "file_unique_id": "u2",
            "performer": "Artist",
            "title": "Second",
            "thumbnail": {"file_id": "img"},
        }
    },
    "Album",
)
http = s.ThreadingHTTPServer(("127.0.0.1", 0), s.Handler)
threading.Thread(target=http.serve_forever, daemon=True).start()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 390, "height": 844})
    page.set_default_timeout(3000)
    errors = []
    page.on("pageerror", lambda e: errors.append(e.stack))
    page.route("https://telegram.org/**", lambda r: r.abort())

    def audio_route(route):
        raw = data.getvalue()
        start, end, status = s.byte_range(route.request.headers.get("range"), len(raw))
        headers = {"Accept-Ranges": "bytes"}
        if status == 206:
            headers["Content-Range"] = f"bytes {start}-{end}/{len(raw)}"
        route.fulfill(
            status=status,
            headers=headers,
            body=raw[start : end + 1],
            content_type="audio/wav",
        )

    page.route("**/audio/**", audio_route)
    page.route(
        "**/cover/**", lambda r: r.fulfill(path="icon.png", content_type="image/png")
    )
    page.goto("http://127.0.0.1:" + str(http.server_port))
    page.fill("#code", s.issue_code())
    page.click("#enter button")
    page.click("#home-view .avatar")
    page.check("#enabled")
    page.select_option("#preset", label="Рок")
    print(page.evaluate("[graph.filters.length,sound().bands,graph.ctx.state]"))
    page.click("#studio button")
    page.click("nav [data-page=create]")
    page.click("#yt-import summary")
    page.fill("#yt-input", "https://youtu.be/abcdefghijk")
    page.click("#yt-form button")
    page.click("#yt-results [data-grab]")
    assert page.locator("#accept input[required]").count() == 1
    assert "YouTube" in page.inner_text("#studio")
    page.click("#studio button")
    page.click("#yt-import summary")
    page.route(
        "**/api/catalog",
        lambda r: r.fulfill(
            json={
                "tracks": [
                    {
                        "artist": "Маяк",
                        "title": "Песня",
                        "key": "demo",
                        "download": True,
                        "source": "Audius",
                        "page": "https://audius.co/",
                    }
                ],
                "albums": [
                    {
                        "title": "Альбом",
                        "artist": "Маяк",
                        "key": "b",
                        "source": "Apple Music",
                    }
                ],
                "failed": [],
            }
        ),
    )
    page.route(
        "**/api/album",
        lambda r: r.fulfill(
            json={
                "count": 1,
                "tracks": [
                    {
                        "artist": "Маяк",
                        "title": "Трек",
                        "download": False,
                        "source": "Apple Music",
                        "page": "https://music.apple.com/",
                    }
                ],
                "download": False,
            }
        ),
    )
    page.fill("#query", "Маяк")
    page.click("#catalog-form button")
    page.click("#catalog-results [data-grab]")
    assert page.locator("#accept input[required]").count() == 1
    page.click("#studio button")
    page.click("[data-cat=albums]")
    page.click("[data-release]")
    page.wait_for_selector("#studio [data-find]")
    assert page.locator("#all-songs").count() == 0
    page.click("#studio button")
    page.click(".catalog-actions button:last-child")
    page.fill("#listname", "Test")
    page.check("#studio input[type=checkbox]")
    page.click("#commit")
    page.wait_for_timeout(300)
    print(page.evaluate("[state.options.lists,document.body.scrollWidth]"))
    page.locator("#library-content [data-action=track]").first.click()
    page.click("#player-title")
    page.wait_for_function("audio.currentTime>0.15")
    page.evaluate(
        """window.an=graph.ctx.createAnalyser(); graph.limiter.connect(an);window.power=()=>{const x=new Float32Array(an.fftSize);an.getFloatTimeDomainData(x);return Math.hypot(...x)}"""
    )
    page.evaluate("sound().bands[1]=-12;applySound()")
    page.wait_for_timeout(650)
    low = page.evaluate("power()")
    page.evaluate("sound().bands[1]=12;applySound()")
    page.wait_for_timeout(650)
    high = page.evaluate("power()")
    print("signal", low, high)
    assert high > low * 2 and low > 0
    page.click("#toggle")
    assert page.evaluate("audio.paused")
    for width, height in [(320, 568), (390, 844), (430, 932)]:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(270)
        assert page.evaluate(
            "document.querySelector('.deck').scrollHeight<=document.querySelector('.deck').clientHeight+1"
        )

    page.wait_for_function("document.querySelector('.artbox img')?.naturalWidth>0")
    assert page.inner_text("#album") == "Album"
    page.click("#forward")
    assert page.inner_text(".meta strong") == "Song"
    page.click("#prev")
    assert page.inner_text(".meta strong") == "Second"
    page.wait_for_function("!audio.paused && audio.readyState>=2")
    page.click("#toggle")
    page.click("#fav")
    assert page.evaluate("state.likes.includes(activeTrack.id)")
    page.click("#dislike")
    assert page.evaluate(
        "state.options.dislikes.includes(activeTrack.id) && !state.likes.includes(activeTrack.id)"
    )
    page.click("#dislike")
    page.click("#seek")
    page.wait_for_function("audio.currentTime>4")
    page.click("#more")
    page.click("#loop")
    page.click("#mix")
    assert page.evaluate("repeat===1 && !!original")
    page.click("#studio button")
    page.click("#toggle")
    page.click("#collapse")
    page.click("nav [data-page=search]")
    assert page.evaluate("!audio.paused")
    page.reload()
    page.wait_for_function("authenticated && state.options.lists?.length")
    page.click("#search-view .avatar")
    page.click("[data-theme-id=ipod]")
    page.click(".wheel [data-do=ok]")
    assert page.inner_text(".status b") == "Album"
    page.click(".wheel [data-do=back]")
    page.click(".wheel [data-do=menu]")
    page.click("[data-do=songs]")
    first = page.inner_text(".caption strong")
    ring = page.locator(".wheel").bounding_box()

    def turn(start, direction):
        for i in range(9):
            angle = start + direction * i * 0.08
            page.mouse.move(
                ring["x"] + ring["width"] * (0.5 + 0.37 * math.cos(angle)),
                ring["y"] + ring["height"] * (0.5 + 0.37 * math.sin(angle)),
            )
            if not i:
                page.mouse.down()
        page.mouse.up()

    turn(math.pi - 0.1, 1)
    assert page.inner_text(".caption strong") != first
    turn(0, -1)
    assert page.inner_text(".caption strong") == first
    page.click(".wheel [data-do=ok]")
    page.wait_for_function("!audio.paused && audio.currentTime > 0")
    src = page.evaluate("audio.src")
    assert page.is_visible("#now")
    turn(0, 1)
    assert page.evaluate("audio.currentTime >= 5")
    page.click(".wheel [data-do=ok]")
    assert page.evaluate("audio.paused")
    page.click(".wheel [data-do=ok]")
    page.click(".wheel [data-do=back]")
    page.click(".wheel [data-do=menu]")
    page.click(".device-menu [data-do=library]")
    turn(0, 1)
    assert page.is_visible("#library-view .pod-focus")
    page.click(".wheel [data-do=back]")
    page.click(".wheel [data-do=create]")
    assert page.is_visible("#query")
    page.click(".wheel [data-do=back]")
    page.click(".wheel [data-do=settings]")
    page.click("[data-theme-id=arcade]")
    page.click(".arc-links [data-do=library]")
    assert page.evaluate("!audio.paused") and page.evaluate("audio.src") == src
    page.click("nav [data-page=home]")
    page.evaluate("write")
    page.reload()
    page.wait_for_selector(".arc-links")
    page.click(".arc-links [data-do=settings]")
    page.click("[data-theme-id=green]")
    assert page.is_visible("#home-view .avatar")
    assert not errors, errors
    b.close()
