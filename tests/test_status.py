import base64
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import requests

import status_server as s
from jobbot import history

NOW = datetime(2026, 12, 25, 9, tzinfo=timezone.utc)


def run_at(minutes, **data):
    return {"at": (NOW - timedelta(minutes=minutes)).isoformat(), **data}


class Status(unittest.TestCase):
    def test_issues(self):
        bad = run_at(2000, exit_code=1, sources=[["X", 0, 0, "blocked: 403"], ["Y", 0, 0, "skipped: no key"]])
        titles = [t for _, t, _ in s.find_issues("FAILED", "d", [bad], 120, NOW)]
        self.assertEqual(len(titles), 4)
        self.assertEqual(s.find_issues("WORKING", "", [run_at(5, exit_code=0)], 120, NOW), [])

    def test_scraped_text_is_escaped(self):
        page = s.render("WORKING", "", [run_at(1, events=[{"level": "ERROR", "message": "<script>x</script>"}])],
                        120, NOW)
        self.assertNotIn("<script>", page)

    def test_history_is_trimmed(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "h.db"
            for i in range(history.KEEP + 5):
                history.record(db, posted=i)
            self.assertEqual(history.recent(db, 1)[0]["posted"], history.KEEP + 4)
            self.assertEqual(len(history.recent(db, 1000)), history.KEEP)

    def test_password_required(self):
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict("os.environ", {"STATE_DB": str(Path(tmp) / "h.db")}), \
                mock.patch.object(s, "waha_status", return_value=("WORKING", "")):
            server = s.ThreadingHTTPServer(("127.0.0.1", 0), s.make_handler("correct-horse-battery", 120))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{server.server_port}/"
            try:
                self.assertEqual(requests.get(url).status_code, 401)
                self.assertEqual(requests.get(url, auth=("a", "wrong")).status_code, 401)
                self.assertEqual(requests.get(url, auth=("a", "correct-horse-battery")).status_code, 200)
                self.assertEqual(requests.get(url + "health").text, "ok")
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
