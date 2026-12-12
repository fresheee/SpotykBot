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
    assert page.locator("#enabled,#preset").count() == 0
    page.click("#manage-codes")
    page.fill("#guest-name", "Guest")
    page.click("#issue-code button")
    secret = page.input_value("#issued input")
    assert len(secret) == 24
    for i in range(2, 5):
        page.wait_for_selector(f"#account-count:text('{i} из 5')")
        page.fill("#guest-name", f"Guest {i}")
        page.click("#issue-code button")
    page.wait_for_selector("#account-count:text('5 из 5')")
    assert page.is_hidden("#issue-code")
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("[data-revoke]").last.click()
    page.wait_for_selector("#issue-code")
    page.click("#studio button")
    page.click("nav [data-page=create]")
    assert page.locator("#yt-import, #catalog-form, #artist-url").count() == 0
    page.click("nav [data-page=search]")
    page.fill("#search-input", "Second")
    assert page.inner_text("#search-results .track-open strong") == "Second"
    page.click("nav [data-page=library]")
    page.click("[data-localalbum]")
    assert "Second" in page.inner_text("#studio")
    page.click("#studio button")
    page.click("nav [data-page=create]")
    page.route("**/api/sc/search", lambda r: r.fulfill(json={"tracks": [{
        "title":"Test song", "artist":"Test", "seconds":120, "art":"",
        "key":"choice", "page":"https://soundcloud.com/test/song", "reason":""
    }]}))
    page.route("**/api/sc/add", lambda r: r.fulfill(json={"id":"test"}))
    page.fill("#sc-query", "Test song")
    page.click("#sc-form button")
    assert not page.locator("#sc-rights").count()
    with page.expect_request("**/api/sc/add") as request:
        page.click(".sc-add")
    assert request.value.post_data_json == {"key":"choice","profile":"owner"}
    page.wait_for_selector("#sc-progress:text('в медиатеке')")
    page.click("#make-playlist")
    page.fill("#listname", "Test")
    page.check("#studio input[type=checkbox]")
    page.click("#commit")
    page.wait_for_timeout(300)
    print(page.evaluate("[state.options.lists,document.body.scrollWidth]"))
    page.locator("#library-content [data-action=track]").first.click()
    page.click("#player-title")
    page.wait_for_function("audio.currentTime>0.15")
    assert "Second" in page.inner_text("#home-content")
    assert "На повторе" not in page.inner_text("#home-content")
    assert page.locator("#library-content > [data-page=liked]:first-child").count() == 1
    assert not page.locator("#new-playlist").count()
    page.click("#toggle")
    assert page.evaluate("audio.paused")
    for width, height in [(320, 568), (390, 844), (844, 390), (430, 932)]:
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_timeout(270)
        cover = page.locator(".artbox").bounding_box()
        assert abs(cover["height"] - cover["width"]) < 1
        toggle = page.locator("#toggle").bounding_box()
        assert abs(toggle["height"] - toggle["width"]) < 1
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
    assert not page.locator("#dislike").count()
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
    assert page.locator(".device-menu button").evaluate_all("bs=>bs.map(b=>b.firstChild.textContent)") == ["Все треки","Альбомы","Медиатека"]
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
    assert page.is_visible("#make-playlist")
    page.click(".wheel [data-do=back]")
    page.click(".wheel [data-do=settings]")
    assert page.locator("[data-theme-id]").all_text_contents() == ["Зелёная", "2000s"]
    page.click("[data-theme-id=green]")
    page.click("nav [data-page=library]")
    assert page.evaluate("!audio.paused") and page.evaluate("audio.src") == src
    page.click("nav [data-page=home]")
    page.evaluate("write")
    page.reload()
    page.wait_for_function("authenticated && state.options.lists?.length")
    page.evaluate("state.options.theme = 'removed'; render()")
    assert page.get_attribute("body", "data-theme") == "green"
    assert page.is_visible("#home-view .avatar")
    page.click("nav [data-page=create]")
    ids = page.evaluate("tracks().map(t=>t.id)")
    def releases(route):
        req = route.request.post_data_json
        info = dict(kind=req["kind"], title="Sample", artist="Demo", art="",
                    page="https://soundcloud.com/demo/sets/sample", count=2)
        songs = [dict(key=tid, number=i, title=str(i), page="https://soundcloud.com/demo/"+tid,
                      artist="Demo", seconds=120, art="", reason="") for i, tid in enumerate(ids, 1)]
        route.fulfill(json={"collection":info,"tracks":songs} if req["query"] == info["page"] else {"sets":[info]})
    page.route("**/api/sc/search", releases)
    page.route("**/api/sc/add", lambda r: r.fulfill(json={"id":r.request.post_data_json["key"]}))
    page.fill("#sc-query", "Sample")
    page.click("#sc-tabs [data-kind=playlists]")
    page.wait_for_selector(".sc-set")
    page.click("#sc-tabs [data-kind=albums]")
    page.wait_for_selector(".sc-set")
    assert "2 трека" in page.inner_text(".sc-set")
    page.click(".sc-set")
    page.click("[data-batch]")
    page.wait_for_function("!sending && state.options.albums?.[0]?.ids.length===2")
    page.click("nav [data-page=search]")
    page.fill("#search-input", "Sample")
    page.click("#local-tabs [data-kind=albums]")
    assert "2 трека" in page.inner_text("[data-found]")
    page.click("[data-found]")
    page.click("#studio .album-trash")
    page.wait_for_function("state.tracks.length===0")
    page.click("#undo-track button")
    page.wait_for_function("state.tracks.length===2 && state.options.albums[0].ids.length===2")
    page.click("nav [data-page=create]")
    assert page.locator("#queue-list .saved-track").count() == 2
    page.on("dialog", lambda dialog: dialog.dismiss())
    page.locator("#queue-list .saved-track").first.click()
    page.wait_for_function("state.tracks.length===1")
    page.click("#undo-track button")
    page.wait_for_function("state.tracks.length===2")
    page.locator("#queue-list .saved-track").first.click()
    page.wait_for_function("state.tracks.length===1")
    page.evaluate("write")
    page.reload()
    page.wait_for_function("authenticated && state.tracks.length===1")
    page.click("#create-view .avatar")
    page.click("#logout")
    page.fill("#code", secret)
    page.click("#enter button")
    page.wait_for_function("authenticated && profile && profile !== 'owner'")
    assert page.evaluate("!state.tracks.length && !state.options.history")
    page.click("#home-view .avatar")
    assert page.locator("#manage-codes").count() == 0
    assert page.is_visible("#pair")
    page.click("[data-theme-id=ipod]")
    page.reload()
    page.wait_for_selector(".wheel")
    other = b.new_page(viewport={"width": 390, "height": 844})
    other.route("https://telegram.org/**", lambda r: r.abort())
    other.goto("http://127.0.0.1:" + str(http.server_port))
    other.fill("#code", secret)
    other.click("#enter button")
    other.wait_for_function("authenticated && profile && profile !== 'owner'")
    assert other.get_attribute("body", "data-theme") == "green"
    assert page.get_attribute("body", "data-theme") == "ipod"
    assert other.evaluate("profile") == page.evaluate("profile")
    assert not errors, errors
    b.close()
