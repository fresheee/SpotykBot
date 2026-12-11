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
http = s.ThreadingHTTPServer(("127.0.0.1", 0), s.Handler)
threading.Thread(target=http.serve_forever, daemon=True).start()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--no-sandbox"])
    page = b.new_page(viewport={"width": 390, "height": 844})
    page.set_default_timeout(3000)
    page.on("pageerror", lambda e: print("ERROR", e))
    page.route("https://telegram.org/**", lambda r: r.abort())
    page.route(
        "**/audio/**",
        lambda r: r.fulfill(body=data.getvalue(), content_type="audio/wav"),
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
    page.click("#newlist")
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
    page.click("#studio button")
    page.click("nav [data-page=search]")
    assert page.evaluate("!audio.paused")
    page.reload()
    page.wait_for_function("authenticated && state.options.lists?.length")
    b.close()
