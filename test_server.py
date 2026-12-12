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

    def test_old_jobs_retired(self):
        with s.conn() as c:
            for i, url in enumerate(("https://old.invalid/", "catalog:[]")):
                c.execute(
                    "INSERT INTO jobs VALUES(?,?,'running','',0,1)", (str(i), url)
                )
        s.init()
        with s.conn() as c:
            self.assertEqual(
                c.execute("SELECT COUNT(*) FROM jobs WHERE status='retired'").fetchone()[0], 2
            )

    def test_import_commands_do_not_start_downloads(self):
        for text in ("/import https://example.org/song", "https://example.org/song"):
            with patch.object(s, "say") as send:
                s.handle_update({"message": {
                    "chat": {"type": "private", "id": 42},
                    "from": {"id": 42},
                    "text": text,
                }})
                self.assertIn("отключена", send.call_args.args[1])
        with s.conn() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 0)

    def test_sc_import_and_restore(self):
        from types import SimpleNamespace
        track = SimpleNamespace(
            title="Demo", user=SimpleNamespace(username="Artist"),
            permalink_url="https://soundcloud.com/artist/demo", kind="track",
            artwork_url="", public=True, streamable=True, policy="ALLOW",
            duration=60000, full_duration=60000,
        )
        with patch.object(s.sc, "client") as client:
            client.return_value.search_tracks.return_value = [track]
            client.return_value.resolve.return_value = track
            result = s.sc.lookup("Artist Demo")[0]
            direct = s.sc.lookup(track.permalink_url + "?si=abc")[0]
            self.assertEqual(result["page"], direct["page"])
        with self.assertRaises(s.sc.Issue):
            s.add_soundcloud(result["key"], False)
        path = Path(TEMP.name) / "demo.mp3"
        path.write_bytes(b"test")
        posted = {"audio": {"file_id": "file", "file_unique_id": "uid",
                            "file_size": 4, "title": "Demo", "performer": "Artist"}}
        with patch.object(s.sc, "download", return_value=path), patch.object(s, "tg", return_value=posted) as tg:
            tid = s.add_soundcloud(result["key"], True)
            self.assertEqual(tg.call_args.args[0], "sendAudio")
            self.assertEqual(tg.call_args.args[1]["chat_id"], s.CHANNEL)
            with s.conn() as c:
                c.execute("UPDATE tracks SET hidden=1 WHERE id=?", (tid,))
            self.assertEqual(s.add_soundcloud(direct["key"], True), tid)
            tg.assert_called_once()
            with s.conn() as c:
                self.assertEqual(c.execute("SELECT source_page FROM tracks WHERE hidden=0").fetchone()[0], result["page"])

    def test_sc_invalid_selection(self):
        with self.assertRaises(s.sc.Issue):
            s.sc.lookup("https://example.org/song/title")
        with self.assertRaises(s.sc.Issue):
            s.add_soundcloud("unknown", True)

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
            self.assertEqual(health.json(), {"ok": True, "version": "0.13.0"})
            self.assertEqual(requests.get(u + "/api/library").status_code, 401)
            h = {"Cookie": "music_session=" + s.make_session()}
            self.assertEqual(
                requests.get(u + "/api/library", headers=h).json()["tracks"], []
            )
            for route in ("import", "catalog", "youtube", "album", "acquire", "retry", "cancel"):
                with self.subTest(route=route):
                    result = requests.post(u + "/api/" + route, headers=h, json={"authorized": True})
                    self.assertEqual(result.status_code, 404)
            self.assertEqual(requests.get(u + "/api/jobs", headers=h).status_code, 404)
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
