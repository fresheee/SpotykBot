import hashlib
import hmac
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

TEMP = tempfile.TemporaryDirectory()
os.environ.update(
    DATA_DIR=TEMP.name, BOT_TOKEN="123:test", OWNER_ID="42", CHANNEL_ID="-100123"
)
os.environ.pop("DATABASE_URL", None)
import server as s


class Tests(unittest.TestCase):
    def setUp(self):
        s.DB = Path(TEMP.name) / "test.sqlite"
        s.DB.unlink(missing_ok=True)
        s.init()

    def test_video_links(self):
        for base in [
            "https://youtu.be/",
            "https://www.youtube.com/shorts/",
            "https://music.youtube.com/watch?v=",
        ]:
            self.assertEqual(
                s.yt.canonical(
                    base + "abcdefghijk&list=1"
                    if base.endswith("=")
                    else base + "abcdefghijk?si=test"
                ),
                s.yt.BASE + "abcdefghijk",
            )
        for link in [
            "https://youtube.com.fake.org/watch?v=abcdefghijk",
            "https://youtube.com@evil.org/watch?v=abcdefghijk",
            "https://youtu.be/short",
            "http://youtube.com/watch?v=abcdefghijk",
            "https://youtube.com/playlist?list=abcdefghijkl",
        ]:
            with self.assertRaises(ValueError):
                s.yt.canonical(link)

    def test_old_job_retired(self):
        with s.conn() as c:
            c.execute(
                "INSERT INTO jobs VALUES('old','https://old.invalid/','running','',0,1)"
            )
        with patch.object(s, "JOBS") as q:
            s.init()
            q.put.assert_not_called()
        with s.conn() as c:
            self.assertEqual(
                c.execute("SELECT status FROM jobs").fetchone()[0], "retired"
            )

    def test_video_playlist(self):
        info = {
            "title": "Set",
            "entries": [
                {"id": "abcdefghijk", "title": "First"},
                {"id": "zzzzzzzzzzz", "title": "Second"},
            ],
        }
        with patch.object(s.yt, "run", return_value=info):
            items = s.yt.lookup("https://youtube.com/playlist?list=PLabcdefghijk")
            self.assertEqual([x["position"] for x in items], [1, 2])
            self.assertEqual(items[1]["album"], "Set")
            key = s.catalog.remember(dict(items[0], tracks=items))["key"]
            self.assertEqual(s.catalog.payload(key), items)
            info["entries"] *= 26
            with self.assertRaises(ValueError):
                s.yt.lookup("https://youtube.com/playlist?list=PLabcdefghijk")

    def test_video_errors_private(self):
        with patch.object(
            s.subprocess,
            "run",
            return_value=s.subprocess.CompletedProcess(
                [], 1, b"", b"HTTP 403 private-url"
            ),
        ) as call:
            with self.assertRaisesRegex(s.yt.ImportIssue, "403") as error:
                s.yt.lookup("Test artist")
            self.assertNotIn("private-url", str(error.exception))
            self.assertNotIn("BOT_TOKEN", call.call_args.kwargs["env"])
            self.assertEqual(call.call_args.args[0][-1], "ytsearch7:Test artist")

    def test_video_audio_pipeline(self):
        import shutil, subprocess

        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg required")

        def source(td, args, target, timeout):
            self.assertIn("--no-playlist", args)
            subprocess.run(
                [
                    "ffmpeg",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=2",
                    str(Path(td) / "source.m4a"),
                ],
                check=True,
            )
            return {
                "title": "Video",
                "track": "Tone",
                "artist": "Tester",
                "album": "Demo",
                "id": "abcdefghijk",
                "duration": 2,
            }

        def upload(method, data, files, timeout):
            self.assertEqual(method, "sendAudio")
            stream = files["audio"][1]
            self.assertAlmostEqual(s.yt.MP3(stream).info.length, 2, delta=0.1)
            return {
                "audio": {"file_id": "f", "file_unique_id": "u", "file_size": 30000}
            }

        with (
            patch.object(s.yt, "run", side_effect=source) as run,
            patch.object(s, "tg", side_effect=upload),
            patch.object(s, "say"),
            patch.object(s, "cancelled", return_value=False),
        ):
            s.catalog_worker(
                "x",
                [s.yt.video("https://youtu.be/abcdefghijk") for _ in range(2)],
                False,
            )
            self.assertEqual(run.call_count, 1)
        with s.conn() as c:
            self.assertEqual(
                tuple(c.execute("SELECT title,artist,album FROM tracks").fetchone()),
                ("Tone", "Tester", "Demo"),
            )

    def test_selection_restrictions(self):
        c = s.catalog
        for url in [
            "https://archive.org.example.com/a",
            "http://archive.org/a",
            "https://user@archive.org/a",
            "https://localhost/a",
            "https://archive.org:9000/a",
        ]:
            self.assertFalse(c.safe(url, c.IA))
        row = c.record(
            c.AM,
            "Singer",
            "Song",
            "https://music.apple.com",
            "https://archive.org/song.mp3",
        )
        with self.assertRaises(ValueError):
            c.payload(c.remember(row)["key"])
        with self.assertRaises(ValueError):
            c.payload("https://archive.org/test")
        allowed = c.record(c.IA, "Artist", "Title", "", "https://archive.org/test.mp3")
        public = c.remember(allowed)
        self.assertNotIn("media", public)
        self.assertEqual(c.payload(public["key"]), [allowed])
        with patch.object(c.time, "monotonic", return_value=time.monotonic() + 3600):
            with self.assertRaises(ValueError):
                c.payload(public["key"])

    def test_archive_album(self):
        c = s.catalog
        meta = {
            "metadata": {"licenseurl": "https://creativecommons.org/licenses/by/4.0/"},
            "files": [
                {"name": str(i) + ".mp3", "size": "3000", "track": str(i)}
                for i in [3, 1, 2]
            ],
        }
        release = c.record(
            c.IA,
            "Artist",
            "EP",
            "https://archive.org/details/test",
            kind="album",
            ref="test",
            art="",
        )
        with patch.object(c, "get", return_value=meta):
            data = c.album(c.remember(release)["key"])
            self.assertEqual([row["title"] for row in data["tracks"]], ["1", "2", "3"])
            self.assertEqual(len(c.payload(data["key"])), 3)
            meta["files"][0]["size"] = str(c.LIMIT + 1)
            blocked = c.album(c.remember(release)["key"])
            self.assertFalse(blocked["download"])
            with self.assertRaises(ValueError):
                c.payload(blocked["key"])
            meta["metadata"].clear()
            self.assertEqual(c.archive_tracks(release), [])

    def test_catalog_duplicates(self):
        c = s.catalog
        item = c.record(
            c.IA,
            "Artist",
            "Song",
            "https://archive.org/details/test",
            "https://archive.org/test.mp3",
            album="EP",
            position=4,
            release="ia:test",
        )
        path = Path(TEMP.name) / "test.mp3"
        path.write_bytes(b"audio")
        posted = {
            "audio": {
                "file_unique_id": "audio1",
                "file_id": "telegram1",
                "file_size": 5,
            }
        }
        with (
            patch.object(c, "fetch_audio", return_value=path),
            patch.object(s, "cancelled", return_value=False),
            patch.object(s, "say"),
            patch.object(s, "tg", return_value=posted) as tg,
        ):
            s.catalog_worker("1", [item, item], False)
            tg.assert_called_once()
        with s.conn() as db:
            row = db.execute(
                "SELECT title,artist,album,position_no,release_key FROM tracks"
            ).fetchone()
            self.assertEqual(tuple(row), ("Song", "Artist", "EP", 4, "ia:test"))

    def test_provider_failure(self):
        c = s.catalog
        with patch.object(c, "get", side_effect=s.requests.ConnectionError):
            data = c.search("Artist")
            self.assertIn(c.AU, data["failed"])
            self.assertEqual(data["tracks"], [])

    def test_auth(self):
        d = {
            "auth_date": str(int(time.time())),
            "user": json.dumps({"id": 42}),
            "query_id": "abc",
        }
        sign = lambda d: hmac.new(
            hmac.new(b"WebAppData", s.TOKEN.encode(), hashlib.sha256).digest(),
            "\n".join(f"{k}={v}" for k, v in sorted(d.items())).encode(),
            hashlib.sha256,
        ).hexdigest()
        self.assertTrue(s.validate_init(urlencode(dict(d, hash=sign(d)))))
        d["user"] = json.dumps({"id": 43})
        self.assertFalse(s.validate_init(urlencode(dict(d, hash=sign(d)))))
        self.assertFalse(s.validate_init("hash=bad"))
        self.assertTrue(s.session_ok(s.make_session()))
        self.assertFalse(s.session_ok(s.make_session() + "x"))

    def test_range(self):
        self.assertEqual(s.byte_range("bytes=10-19", 100), (10, 19, 206))
        self.assertEqual(s.byte_range("bytes=-10", 100), (90, 99, 206))
        self.assertEqual(s.byte_range(None, 100), (0, 99, 200))
        with self.assertRaises(ValueError):
            s.byte_range("bytes=100-", 100)

    def test_index(self):
        msg = {
            "message_id": 7,
            "audio": {
                "file_unique_id": "abc",
                "file_id": "f",
                "file_size": 100,
                "title": "T",
                "performer": "Artist",
            },
        }
        self.assertTrue(s.register_audio(msg, "Album"))
        self.assertFalse(s.register_audio(msg))
        self.assertIn("artist", s.preferences()["follow"])
        with s.conn() as c:
            self.assertEqual(
                c.execute("SELECT album FROM tracks").fetchone()[0], "Album"
            )

    def test_http(self):
        import threading

        import requests

        http = s.ThreadingHTTPServer(("127.0.0.1", 0), s.Handler)
        t = threading.Thread(target=http.serve_forever, daemon=True)
        t.start()
        u = "http://127.0.0.1:" + str(http.server_port)
        try:
            health = requests.get(u + "/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json(), {"ok": True, "version": "0.10.0"})
            self.assertEqual(requests.get(u + "/api/library").status_code, 401)
            h = {"Cookie": "music_session=" + s.make_session()}
            self.assertEqual(
                requests.get(u + "/api/library", headers=h).json()["tracks"], []
            )
            self.assertEqual(
                requests.post(
                    u + "/api/import", headers=h, json={"authorized": False}
                ).status_code,
                400,
            )
        finally:
            http.shutdown()
            http.server_close()

    def test_login(self):
        code = s.issue_code()
        self.assertFalse(s.redeem("bad"))
        self.assertTrue(s.redeem(code))
        self.assertFalse(s.redeem(code))
        with patch.object(s.time, "monotonic", return_value=0):
            code = s.issue_code()
        with patch.object(s.time, "monotonic", return_value=301):
            self.assertFalse(s.redeem(code))

    def test_queue_restart(self):
        with patch.object(s, "JOBS") as q:
            jid = s.enqueue("https://youtu.be/abcdefghijk")
            s.job_status(jid, "running", "test")
            q.reset_mock()
            s.init()
            self.assertEqual(q.put.call_args.args[0][0], jid)
            s.job_status(jid, "cancelled", "")
            s.job_status(jid, "done", "")
            self.assertTrue(s.cancelled(jid))

    def test_draft(self):
        self.test_index()
        lines = s.draft_playlist("Artist — T")
        ids, found, missing = s.match_lines(lines + ["Artist — T (Live)"])
        self.assertEqual(len(ids), 1)
        self.assertEqual(missing, ["Artist — T (Live)"])
        with patch.object(s, "say"):
            s.import_list({}, "/confirm Mix")
        self.assertEqual(s.preferences()["options"]["lists"][0]["ids"], ids)

    def test_webhook(self):
        import threading

        import requests

        http = s.ThreadingHTTPServer(("127.0.0.1", 0), s.Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        u = "http://127.0.0.1:" + str(http.server_port) + "/telegram"
        try:
            with patch.object(s, "HOOK", "abc"):
                d = {"update_id": 123}
                self.assertEqual(requests.post(u, json=d).status_code, 403)
                for i in range(2):
                    self.assertEqual(
                        requests.post(
                            u,
                            json=d,
                            headers={"X-Telegram-Bot-Api-Secret-Token": "abc"},
                        ).status_code,
                        200,
                    )
                with s.conn() as c:
                    self.assertEqual(
                        c.execute("SELECT count(*) FROM updates").fetchone()[0], 1
                    )
        finally:
            http.shutdown()
            http.server_close()

    def test_restore(self):
        self.test_index()
        with s.conn() as c:
            data = {
                "version": 1,
                "tracks": [dict(r) for r in c.execute("SELECT * FROM tracks")],
                "prefs": s.preferences(),
            }
        signed = dict(data, signature=s.backup_mac(data))
        with self.assertRaises(ValueError):
            s.restore(signed.copy())
        self.setUp()
        with self.assertRaises(ValueError):
            s.restore(dict(signed, prefs={}))
        s.restore(signed.copy())
        self.assertEqual(s.preferences(), data["prefs"])
        with s.conn() as c:
            self.assertEqual(
                c.execute("SELECT album FROM tracks").fetchone()[0], "Album"
            )


if __name__ == "__main__":
    unittest.main()
