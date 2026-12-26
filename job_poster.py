#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

from jobbot import history, switch
from jobbot.http import Fetcher
from jobbot.runner import run
from jobbot.store import Store
from jobbot.waha import Waha

ROOT = Path(__file__).resolve().parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Post Ugandan job vacancies to a WhatsApp channel")
    ap.add_argument("--dry-run", action="store_true", help="print messages, post and record nothing")
    ap.add_argument("--mark-seen", action="store_true",
                    help="record everything currently listed without posting (first deployment)")
    ap.add_argument("--source", action="append", help="only sources whose name contains this")
    ap.add_argument("--limit", type=int, help="maximum posts this run")
    args = ap.parse_args(argv)

    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("jobbot")

    if not (args.dry_run or args.mark_seen) and not switch.is_on(switch.JOBS):
        log.info("Job posting is paused. Set %s=on to resume.", switch.JOBS)
        return 0
    base = os.getenv("MY_WAHA_BASE_URL") or os.getenv("WAHA_BASE_URL") or ""
    chat = os.getenv("MY_CHANNEL_ID") or ""
    if not (args.dry_run or args.mark_seen) and not (base and chat):
        log.error("Set MY_WAHA_BASE_URL (or WAHA_BASE_URL) and MY_CHANNEL_ID")
        return 2
    try:
        limit = args.limit if args.limit is not None else int(os.getenv("MY_MAX_POSTS_PER_RUN") or 10)
        if limit < 1:
            raise ValueError
    except ValueError:
        log.error("The post limit must be a positive integer")
        return 2
    if chat and not chat.endswith("@newsletter"):
        log.warning("Channel IDs normally end in @newsletter; got a different kind of chat ID")

    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    if args.source:
        sources = [s for s in sources if any(w.lower() in s["name"].lower() for w in args.source)]
        if not sources:
            log.error("No source matches %s", args.source)
            return 2

    db = Path(os.getenv("STATE_DB") or "posted_jobs.db")
    db = db if db.is_absolute() else ROOT / db

    lock = None
    try:  # stop overlapping cron runs from double posting
        import fcntl
        lock = open(f"{db}.lock", "w")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        pass
    except BlockingIOError:
        log.warning("Another run is still active; exiting")
        return 0

    # A dry run works on a throwaway copy so the real history is never touched.
    scratch = tempfile.TemporaryDirectory()
    path = db
    if args.dry_run:
        path = Path(scratch.name) / "preview.db"
        if db.exists():
            shutil.copy2(db, path)
    store = Store(str(path))
    capture, stats, code = history.EventCapture(), {}, 1
    log.addHandler(capture)
    try:
        fetcher = Fetcher(os.getenv("BOT_USER_AGENT") or "UgandaJobsBot/2.0")
        waha = None if args.dry_run or args.mark_seen else Waha(
            base, chat, os.getenv("WAHA_API_KEY") or "", (os.getenv("WAHA_SESSION") or "").strip(),
            (os.getenv("SEND_IMAGES") or "true").lower() not in ("0", "false", "no"))
        code = run(sources, fetcher, store, waha, limit, args.dry_run,
                   os.getenv("RELIEFWEB_APPNAME") or "",
                   mark_seen=args.mark_seen, stats=stats,
                   district_cap=int(os.getenv("MY_MAX_PER_DISTRICT") or 0))
        return code
    except Exception:
        log.exception("Run crashed")
        raise
    finally:
        log.removeHandler(capture)
        if not (args.dry_run or args.mark_seen or args.source):
            try:
                history.record(db, exit_code=code, events=capture.events, **stats)
            except Exception as exc:  # history must never break a run
                log.warning("Could not save run history: %s", exc)
        store.close()
        scratch.cleanup()
        if lock:
            lock.close()


if __name__ == "__main__":
    sys.exit(main())
