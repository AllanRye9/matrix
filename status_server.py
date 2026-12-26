#!/usr/bin/env python3
"""Password-protected status page that also runs the bot on a schedule."""
from __future__ import annotations

import base64
import hmac
import logging
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from dotenv import load_dotenv

from jobbot import history, switch

ROOT = Path(__file__).resolve().parent
KAMPALA = timezone(timedelta(hours=3))
log = logging.getLogger("status")


def db_path() -> Path:
    db = Path(os.getenv("STATE_DB") or "posted_jobs.db")
    return db if db.is_absolute() else ROOT / db


def waha_status() -> tuple[str, str]:
    """(state, detail). Read-only: never restarts or changes the session."""
    base = (os.getenv("MY_WAHA_BASE_URL") or os.getenv("WAHA_BASE_URL") or "").rstrip("/")
    base = base[:-4] if base.lower().endswith("/api") else base
    name = (os.getenv("WAHA_SESSION") or "").strip() or "default"
    if not base:
        return "NOT CONFIGURED", "MY_WAHA_BASE_URL is empty"
    try:
        r = requests.get(f"{base}/api/sessions/{name}", timeout=8,
                         headers={"X-Api-Key": os.getenv("WAHA_API_KEY") or ""})
        if r.status_code in (401, 403):
            return "AUTH ERROR", "WAHA rejected the API key"
        if r.status_code == 404:
            return "MISSING", f"No session named {name}"
        r.raise_for_status()
        return str(r.json().get("status") or "UNKNOWN"), f"Session {name}"
    except (requests.RequestException, ValueError, AttributeError) as exc:
        return "UNREACHABLE", str(exc)[:200]


ADVICE = {
    "FAILED": "Restart it in the WAHA dashboard. If it stays failed, log out, start and rescan.",
    "SCAN_QR_CODE": "Scan the QR code in the WAHA dashboard.",
    "STOPPED": "Start the session in the WAHA dashboard.",
    "STARTING": "Wait a minute, then refresh.",
    "UNREACHABLE": "Check the WAHA service is running and the URL port is right.",
    "AUTH ERROR": "Make WAHA_API_KEY match on both services.",
    "MISSING": "Create the session or set WAHA_SESSION.",
}


def age_minutes(run: dict, now: datetime) -> float:
    return (now - datetime.fromisoformat(run["at"])).total_seconds() / 60


def job_runs(runs: list) -> list:
    return [r for r in runs if r.get("kind", "jobs") == "jobs"]


def last_sources(runs: list) -> list:
    """A run that stops at the WhatsApp check never scrapes, so look further back."""
    return next((r["sources"] for r in runs if r.get("sources")), [])


def find_issues(state: str, detail: str, runs: list, every: int, now: datetime,
                piitrade: list = (), paused: tuple = ()) -> list:
    """List of (severity, title, what to do). `runs` are job runs only."""
    issues = []
    if state != "WORKING":
        issues.append(("error", f"WhatsApp is {state}: {detail}", ADVICE.get(state, "Check WAHA logs.")))
    if piitrade and piitrade[0].get("exit_code"):
        issues.append(("error", "The last Piitrade listings run failed", "See recent errors below."))
    for label, name in (("Job posting", switch.JOBS), ("Piitrade listings", switch.LISTINGS)):
        if name in paused:
            issues.append(("warn", f"{label} is paused", f"Set {name}=on to resume."))
    if switch.JOBS in paused:
        return issues
    if not runs:
        issues.append(("warn", "No runs recorded yet", "The first run appears here when it finishes."))
        return issues
    last = runs[0]
    if last.get("exit_code"):
        issues.append(("error", "The last run failed", "See recent errors below."))
    # 12 hours covers the overnight pause.
    if every and age_minutes(last, now) > max(every * 2, 720):
        issues.append(("error", "The bot has not run on schedule", "Check the service logs."))
    for name, found, _new, status in last_sources(runs):
        if not found and not status.startswith(("ok", "skipped")):
            issues.append(("warn", f"{name} returned nothing", status[:300]))
    return issues


def ago(minutes: float) -> str:
    if minutes < 60:
        return f"{int(minutes)} min ago"
    if minutes < 2880:
        return f"{int(minutes // 60)} h ago"
    return f"{int(minutes // 1440)} days ago"


def local(iso: str) -> str:
    return datetime.fromisoformat(iso).astimezone(KAMPALA).strftime("%d %b %H:%M")


STYLE = """
:root{color-scheme:light dark;--bg:#f6f7f8;--card:#fff;--ink:#17202a;--mute:#66727f;--line:#e3e7eb;
--ok:#137a4b;--warn:#9a6700;--err:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#101418;--card:#181e24;--ink:#e8edf2;--mute:#9aa7b4;
--line:#2a333c;--ok:#58d29a;--warn:#e9b949;--err:#ff8a80}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 system-ui,sans-serif}main{max-width:860px;margin:auto;padding:24px 16px}
h1{font-size:20px;margin:0}h2{font-size:15px;margin:28px 0 8px}.mute{color:var(--mute)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 16px;margin-bottom:8px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px;margin-top:16px}
.grid b{display:block;font-size:20px}.error{border-left:4px solid var(--err)}
.warn{border-left:4px solid var(--warn)}.good{border-left:4px solid var(--ok)}
.scroll{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:10px}
table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:8px 12px;
border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--mute);font-weight:500}
tr:last-child td{border-bottom:0}td{overflow-wrap:anywhere}
"""


def render(state: str, detail: str, runs: list, every: int, now: datetime,
           paused: tuple = ()) -> str:
    """Server-rendered HTML. Everything from logs and job sites is escaped."""
    e = lambda v: escape(str(v))
    jobs = job_runs(runs)
    issues = find_issues(state, detail, jobs, every, now,
                         [r for r in runs if r.get("kind") == "piitrade"], paused)
    cards = "".join(f'<div class="card {e(s)}"><strong>{e(t)}</strong><div class="mute">{e(a)}</div></div>'
                    for s, t, a in issues) or '<div class="card good"><strong>All systems working</strong></div>'
    posted_24h = sum(r.get("posted", 0) for r in jobs if age_minutes(r, now) <= 1440)

    def table(heads, rows, empty):
        if not rows:
            return f'<div class="card mute">{empty}</div>'
        head = "".join(f"<th>{h}</th>" for h in heads)
        body = "".join("<tr>" + "".join(f"<td>{e(c)}</td>" for c in row) + "</tr>" for row in rows)
        return f'<div class="scroll"><table><tr>{head}</tr>{body}</table></div>'

    sources = sorted(last_sources(jobs))
    events = [(local(r["at"]), ev["level"], ev["message"]) for r in runs for ev in r.get("events", [])][:40]
    history_rows = [(local(r["at"]), "Piitrade listings" if r.get("kind") == "piitrade" else "Jobs",
                     "Failed" if r.get("exit_code") else "OK",
                     r.get("posted", 0), r.get("failures", 0)) for r in runs]
    last = ago(age_minutes(jobs[0], now)) if jobs else "never"
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="60">
<title>Job bot status</title><style>{STYLE}</style></head><body><main>
<h1>Job bot status</h1><div class="mute">Kampala time. Refreshes every minute.</div>
<div class="grid"><div class="card">WhatsApp<b>{e(state)}</b></div><div class="card">Last run<b>{e(last)}</b></div>
<div class="card">Posted, 24 h<b>{posted_24h}</b></div></div>
<h2>Issues</h2>{cards}
<h2>Sources, last scrape</h2>{table(["Source", "Found", "New", "Status"], sources, "No data yet.")}
<h2>Recent errors and warnings</h2>{table(["Time", "Level", "Message"], events, "None.")}
<h2>Recent runs</h2>{table(["Time", "Type", "Result", "Posted", "Failures"], history_rows, "No runs yet.")}
</main></body></html>"""


def make_handler(password: str, every: int):
    cache = {"at": 0.0, "value": ("UNKNOWN", "")}
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send(self, code: int, body: str, kind: str = "text/plain", extra=()):
            data = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", f"{kind}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
            for name, value in extra:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(data)

        def authorised(self) -> bool:
            kind, _, token = (self.headers.get("Authorization") or "").partition(" ")
            try:
                supplied = base64.b64decode(token).decode().partition(":")[2]
            except ValueError:
                return False
            return kind.lower() == "basic" and hmac.compare_digest(supplied.encode(), password.encode())

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/health":
                return self.send(200, "ok")
            if not self.authorised():
                return self.send(401, "Password required",
                                 extra=[("WWW-Authenticate", 'Basic realm="status"')])
            if path != "/":
                return self.send(404, "Not found")
            with lock:
                if time.monotonic() - cache["at"] > 30:
                    cache.update(at=time.monotonic(), value=waha_status())
            state, detail = cache["value"]
            paused = tuple(n for n in (switch.JOBS, switch.LISTINGS) if not switch.is_on(n))
            page = render(state, detail, history.recent(db_path(), 30), every,
                          datetime.now(timezone.utc), paused)
            self.send(200, page, "text/html")

    return Handler


def in_hours(spec: str, now: datetime) -> bool:
    """'6-20' means run from 06:00 up to 20:59 Kampala time."""
    start, end = (int(x) for x in spec.split("-"))
    return start <= now.astimezone(KAMPALA).hour <= end


BOTS = (("jobs", switch.JOBS, "job_poster.py", 1800),
        ("piitrade", switch.LISTINGS, "piitrade_status.py", 900))


def last_run(kind: str):
    return next((r for r in history.recent(db_path(), history.KEEP)
                 if r.get("kind", "jobs") == kind), None)


def tick(every: int, hours: str, attempted: dict, now: datetime) -> None:
    """Start whichever bot is switched on and due. Each keeps its own timetable."""
    for kind, name, script, timeout in BOTS:
        if not switch.is_on(name):
            attempted.pop(kind, None)  # run promptly once switched back on
            continue
        before = last_run(kind)
        due = not before or age_minutes(before, now) >= every
        if kind in attempted:
            due = due and time.monotonic() - attempted[kind] >= every * 60
        if not (due and in_hours(hours, now)):
            continue
        attempted[kind] = time.monotonic()
        try:
            code = subprocess.run([sys.executable, str(ROOT / script)], timeout=timeout).returncode
        except (subprocess.TimeoutExpired, OSError):
            log.exception("%s did not finish", script)
            code = 1
        after = last_run(kind)
        if code and (not after or (before and after["at"] == before["at"])):
            history.record(db_path(), kind=kind, exit_code=code, events=[
                {"level": "ERROR", "message": f"{script} exited early. Check the service logs."}])


def scheduler(every: int, hours: str) -> None:
    attempted: dict = {}
    while True:
        try:
            tick(every, hours, attempted, datetime.now(timezone.utc))
        except Exception:
            log.exception("Scheduled run failed")
        time.sleep(30)


class DualStackServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        super().server_bind()


def main() -> int:
    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s")
    password = os.getenv("STATUS_PASSWORD") or ""
    if len(password) < 12:
        log.error("Set STATUS_PASSWORD to at least 12 characters")
        return 2
    every = int(os.getenv("RUN_EVERY_MINUTES") or 120)
    hours = os.getenv("RUN_HOURS") or "6-20"
    in_hours(hours, datetime.now(timezone.utc))  # reject a bad value at startup
    if every:
        threading.Thread(target=scheduler, args=(max(every, 15), hours), daemon=True).start()
    port = int(os.getenv("PORT") or 8080)
    log.info("Status page on port %d", port)
    handler = make_handler(password, every)
    try:
        server = DualStackServer(("::", port), handler)
    except OSError:  # host without IPv6
        server = ThreadingHTTPServer(("0.0.0.0", port), handler)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
