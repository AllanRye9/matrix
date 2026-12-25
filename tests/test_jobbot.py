import json
import sqlite3
import tempfile
import threading
import unittest
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import requests

from jobbot.extract import (enrich, looks_like_fee_scam, parse_feed, parse_listing, parse_table,
                            split_title)
from jobbot.http import Fetcher
from jobbot.models import Job, canonical_url
from jobbot.runner import run
from jobbot.sources import collect
from jobbot.store import Store
from jobbot.waha import Fatal, Waha

STATE = {"restarts": 0, "after_restart": "FAILED", "sessions": [], "session": "WORKING", "image_status": 422, "sent": []}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, body="", kind="text/html"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body.encode())

    def do_HEAD(self):
        self.reply(200, kind="image/png")

    def do_GET(self):
        if self.path == "/robots.txt":
            self.reply(200, "User-agent: *\nDisallow: /private", "text/plain")
        elif self.path == "/api/sessions/default":
            self.reply(200, json.dumps({"status": STATE["session"]}), "application/json")
        elif self.path.startswith("/api/sessions?"):
            self.reply(200, json.dumps(STATE["sessions"]), "application/json")
        elif self.path == "/list":
            self.reply(200, '<a href="/jobs/driver"><h3>Driver at BRAC</h3></a>'
                            '<a href="/jobs/nurse">Nurse – Mildmay</a><a href="/about">About us</a>')
        elif self.path.startswith("/jobs/"):
            self.reply(200, '<meta property="og:image" content="/logo.png">Deadline: 30th December 2099')
        else:
            self.reply(404)

    def do_POST(self):
        if self.path.endswith("/restart"):
            STATE["restarts"] += 1
            STATE["session"] = STATE["after_restart"]
            self.reply(201, "{}")
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/sendImage":
            self.reply(STATE["image_status"], '{"error":"nope"}')
        else:
            STATE["sent"].append(body)
            self.reply(201, "{}")


class Parsing(unittest.TestCase):
    def test_feed(self):
        xml = (b'<?xml version="1.0"?><rss><channel><item><title>Accountant at KCB</title>'
               b'<link>https://x.ug/jobs/a/?utm_source=f</link></item></channel></rss>')
        job = parse_feed(xml, "s")[0]
        self.assertEqual((job.title, job.company, job.url), ("Accountant", "KCB", "https://x.ug/jobs/a"))

    def test_split_title(self):
        self.assertEqual(split_title("Project Engineer Jobs – Fika"), ("Project Engineer", "Fika"))
        self.assertEqual(split_title("Sales Officer – Solar at Acme"), ("Sales Officer – Solar", "Acme"))
        self.assertEqual(split_title("Field Agent – Kampala"), ("Field Agent – Kampala", ""))

    def test_listing_stays_on_host(self):
        html = '<a href="https://evil.example/listings/x">Manager</a><a href="/listings/y">Manager</a>'
        jobs = parse_listing(html, "https://www.x.ug/jobs", "s", "^/listings/")
        self.assertEqual([j.url for j in jobs], ["https://www.x.ug/listings/y"])

    def test_table_open_only(self):
        html = ("<table><tr><th>Reference</th><th>Post</th><th>Ministry / Agency</th>"
                "<th>Closing date</th><th>Status</th></tr>"
                "<tr><td>A/1</td><td>Engineer</td><td>Works</td><td>02 Feb 2099</td><td>Open</td></tr>"
                "<tr><td>A/2</td><td>Clerk</td><td>Works</td><td>02 Feb 2020</td><td>Closed</td></tr></table>")
        jobs = parse_table(html, "https://psc.example/Jobs", "PSC")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].deadline, date(2099, 2, 2))
        self.assertEqual(jobs[0].url, "https://psc.example/Jobs#A-1")

    def test_json_ld(self):
        data = {"@type": "JobPosting", "title": "Officer", "validThrough": "2020-01-01T00:00",
                "hiringOrganization": {"name": "UNDP"},
                "jobLocation": {"address": {"addressLocality": "Gulu"}}}
        job, _ = enrich(Job("s", "x", "https://x.ug/j"),
                        f'<script type="application/ld+json">{json.dumps(data)}</script>')
        self.assertEqual((job.company, job.location, job.expired()), ("UNDP", "Gulu", True))

    def test_scam_filter(self):
        self.assertTrue(looks_like_fee_scam("Send a registration fee of 50,000 to apply."))
        self.assertFalse(looks_like_fee_scam("We do not charge any application fee. Never pay a registration fee of any kind."))

    def test_canonical(self):
        self.assertEqual(canonical_url("HTTPS://X.ug/a/?utm_x=1&id=2#top"), "https://x.ug/a?id=2")


class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        STATE.update(session="WORKING", image_status=422, sent=[], restarts=0, after_restart="FAILED")
        self.store = Store(":memory:")
        self.addCleanup(self.store.close)
        self.sources = [{"name": "T", "pages": [self.base + "/list"], "link_pattern": "^/jobs/"}]

    def go(self, sources=None):
        return run(sources or self.sources, Fetcher("t", delay=0), self.store,
                   Waha(self.base, "1@newsletter", restart_wait=0, poll=0), 10, pause=(0, 0))

    def test_rejected_image_falls_back_to_text_and_dedupes(self):
        self.assertEqual(self.go(), 0)
        self.assertEqual(len(STATE["sent"]), 2)
        self.assertIn("Deadline: 30 Dec 2099", STATE["sent"][0]["text"])
        self.go()
        self.assertEqual(len(STATE["sent"]), 2)

    def test_mark_seen_then_nothing_posts(self):
        run(self.sources, Fetcher("t", delay=0), self.store, None, 10, mark_seen=True)
        self.go()
        self.assertEqual(STATE["sent"], [])

    def test_stopped_session_sends_nothing(self):
        STATE["session"] = "FAILED"
        self.assertEqual(self.go(), 1)
        self.assertEqual(STATE["sent"], [])

    def test_failed_session_is_restarted_once(self):
        STATE.update(session="FAILED", after_restart="WORKING")
        self.assertEqual(self.go(), 0)
        self.assertEqual((STATE["restarts"], len(STATE["sent"])), (1, 2))

    def test_logged_out_session_asks_for_qr(self):
        STATE.update(session="FAILED", after_restart="SCAN_QR_CODE")
        with self.assertLogs("jobbot", "ERROR") as logs:
            self.assertEqual(self.go(), 1)
        self.assertIn("Scan the QR", "".join(logs.output))
        self.assertEqual(STATE["sent"], [])

    def test_robots_and_dead_source_do_not_stop_others(self):
        bad = [{"name": "private", "pages": [self.base + "/private"], "link_pattern": "x"},
               {"name": "dead", "pages": ["http://127.0.0.1:1/"], "link_pattern": "x"}]
        self.assertEqual(self.go(bad + self.sources), 0)
        self.assertEqual(len(STATE["sent"]), 2)


class SessionDiscovery(unittest.TestCase):
    setUpClass = classmethod(EndToEnd.setUpClass.__func__)
    tearDownClass = classmethod(EndToEnd.tearDownClass.__func__)

    def client(self, sessions, name=""):
        STATE["sessions"] = [{"name": n, "status": s} for n, s in sessions]
        # "other" and unset names are not served by the fake, so they return 404
        waha = Waha(self.base, "1@newsletter", session_name=name)
        if not name:
            waha.session_name = "missing"
        return waha

    def test_adopts_only_working_session(self):
        waha = self.client([("jobs", "WORKING"), ("old", "STOPPED")])
        waha.check()
        self.assertEqual(waha.session_name, "jobs")

    def test_never_overrides_explicit_name(self):
        with self.assertRaisesRegex(Fatal, "jobs \\(WORKING\\)"):
            self.client([("jobs", "WORKING")], name="other").check()

    def test_will_not_guess_between_two(self):
        with self.assertRaisesRegex(Fatal, "Available"):
            self.client([("a", "WORKING"), ("b", "WORKING")]).check()

    def test_no_sessions(self):
        with self.assertRaisesRegex(Fatal, "no sessions"):
            self.client([]).check()


class CertificateFallback(unittest.TestCase):
    SOURCE = {"name": "PSC", "type": "table",
              "pages": ["https://www.x.ug/Jobs", "https://x.ug/Jobs"]}
    TABLE = ("<table><tr><th>Post</th><th>Closing date</th></tr>"
             "<tr><td>Engineer</td><td>02 Feb 2099</td></tr></table>")

    class Fake:
        def __init__(self, bad):
            self.bad, self.calls = bad, []

        def get(self, url):
            self.calls.append(url)
            if url in self.bad:
                raise requests.exceptions.SSLError("hostname mismatch")
            return SimpleNamespace(text=CertificateFallback.TABLE)

    def test_uses_other_address(self):
        fake = self.Fake(self.SOURCE["pages"][:1])
        jobs, status = collect(self.SOURCE, fake)
        self.assertEqual((len(jobs), status), (1, "ok"))
        self.assertTrue(jobs[0].url.startswith("https://x.ug/"))

    def test_stops_after_first_working_address(self):
        fake = self.Fake([])
        collect(self.SOURCE, fake)
        self.assertEqual(len(fake.calls), 1)

    def test_reports_when_both_fail(self):
        jobs, status = collect(self.SOURCE, self.Fake(self.SOURCE["pages"]))
        self.assertEqual(jobs, [])
        self.assertIn("invalid TLS certificate on x.ug", status)


class Migration(unittest.TestCase):
    def test_old_history_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "posted_jobs.db")
            db = sqlite3.connect(path)
            db.execute("CREATE TABLE jobs (url TEXT PRIMARY KEY, title TEXT, source TEXT, "
                       "image_url TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
            db.execute("INSERT INTO jobs (url) VALUES ('https://x.ug/a/')")
            db.commit()
            db.close()
            store = Store(path)
            self.assertTrue(store.seen(Job("s", "t", canonical_url("https://x.ug/a/"))))
            store.close()


if __name__ == "__main__":
    unittest.main()
