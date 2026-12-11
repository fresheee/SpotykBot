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
    def test_import_preflight_recovery(self):
        providers = []

        def run(cmd, **kwargs):
            providers.append(cmd[-1])
            self.assertNotIn("BOT_TOKEN", kwargs["env"])
            if len(providers) == 1:
                kwargs["stdout"].write(
                    b"check_ytmusic_connection ProxyError: 403 Forbidden"
                )
                return s.subprocess.CompletedProcess(cmd, 1)
            Path(kwargs["cwd"], "test.mp3").write_bytes(b"test")
            return s.subprocess.CompletedProcess(cmd, 0)

        with (
            tempfile.TemporaryDirectory() as td,
            patch.object(s.subprocess, "run", run),
            self.assertLogs(level="WARNING"),
        ):
            result, files = s.download_audio(
                "https://open.spotify.com/track/" + "A" * 22, td
            )
            self.assertEqual(len(files), 1)
            self.assertEqual(providers, ["youtube-music", "youtube"])

    def test_import_private_errors(self):
        def run(cmd, **kwargs):
            kwargs["stdout"].write(b"Processing query: privateURL No results")
            return s.subprocess.CompletedProcess(cmd, 0)

        with (
            tempfile.TemporaryDirectory() as td,
            patch.object(s.subprocess, "run", side_effect=run) as call,
            self.assertLogs(level="WARNING") as logs,
        ):
            with self.assertRaisesRegex(RuntimeError, "Не найдено") as err:
                s.download_audio("https://open.spotify.com/track/" + "A" * 22, td)
            self.assertEqual(call.call_count, 1)
            self.assertNotIn("privateURL", str(err.exception) + str(logs.output))
        self.assertIn("частоту", s.import_problem("HTTP 429", 1))
        self.assertIn("FFmpeg", s.import_problem("FFmpegError", 1))
        self.assertIn("памяти", s.import_problem("", -9))

    def setUp(self):
        s.DB = Path(TEMP.name) / "test.sqlite"
        s.DB.unlink(missing_ok=True)
        s.init()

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

    def test_url(self):
        self.assertEqual(
            s.spotify_url("https://open.spotify.com/album/" + 22 * "A" + "?si=1"),
            "https://open.spotify.com/album/" + 22 * "A",
        )
        with self.assertRaises(ValueError):
            s.spotify_url("https://evil.com/track/" + 22 * "A")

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
            self.assertEqual(health.json(), {"ok": True, "version": "0.7.1"})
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
            jid = s.enqueue("https://open.spotify.com/track/" + "A" * 22)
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
