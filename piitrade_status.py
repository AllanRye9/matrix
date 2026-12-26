#!/usr/bin/env python3
"""Post new Piitrade listing photos to the WhatsApp channel."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path

from dotenv import load_dotenv

from jobbot import history, piitrade, switch
from jobbot.http import Fetcher
from jobbot.waha import Waha

ROOT = Path(__file__).resolve().parent


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true", help="print captions, post and record nothing")
    ap.add_argument("--limit", type=int, help="maximum listings this run")
    args = ap.parse_args(argv)

    load_dotenv(ROOT / ".env")
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(asctime)s %(levelname)s %(message)s")
    log = logging.getLogger("jobbot")

    if not args.dry_run and not switch.is_on(switch.LISTINGS):
        log.info("Piitrade listing posts are paused. Set %s=on to resume.", switch.LISTINGS)
        return 0
    base = os.getenv("MY_WAHA_BASE_URL") or os.getenv("WAHA_BASE_URL") or ""
    chat = os.getenv("MY_CHANNEL_ID") or ""
    if not args.dry_run and not (base and chat):
        log.error("Set MY_WAHA_BASE_URL (or WAHA_BASE_URL) and MY_CHANNEL_ID")
        return 2
    try:
        per_run = args.limit if args.limit is not None else int(os.getenv("PIITRADE_MAX_PER_RUN") or 1)
        per_day = int(os.getenv("PIITRADE_MAX_PER_DAY") or 8)
        if per_run < 1 or per_day < 1:
            raise ValueError
    except ValueError:
        log.error("Piitrade limits must be positive integers")
        return 2

    db = Path(os.getenv("STATE_DB") or "posted_jobs.db")
    db = db if db.is_absolute() else ROOT / db

    lock = None
    try:  # stop overlapping runs from double posting
        import fcntl
        lock = open(f"{db}.piitrade.lock", "w")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        pass
    except BlockingIOError:
        log.warning("Another Piitrade run is still active; exiting")
        return 0

    scratch = tempfile.TemporaryDirectory()
    seen = piitrade.History(str(Path(scratch.name) / "preview.db" if args.dry_run else db))
    capture, stats, code = history.EventCapture(), {}, 1
    log.addHandler(capture)
    try:
        fetcher = Fetcher(os.getenv("BOT_USER_AGENT") or "UgandaJobsBot/2.0")
        waha = None if args.dry_run else Waha(
            base, chat, os.getenv("WAHA_API_KEY") or "", (os.getenv("WAHA_SESSION") or "").strip(),
            (os.getenv("SEND_IMAGES") or "true").lower() not in ("0", "false", "no"))
        code = piitrade.run(fetcher, seen, waha,
                            os.getenv("PIITRADE_URL") or "https://piitrade.com/",
                            per_run, per_day, args.dry_run, stats=stats)
        return code
    except Exception:
        log.exception("Piitrade run crashed")
        raise
    finally:
        log.removeHandler(capture)
        if not args.dry_run:
            try:
                history.record(db, kind="piitrade", exit_code=code, events=capture.events, **stats)
            except Exception as exc:  # history must never break a run
                log.warning("Could not save run history: %s", exc)
        seen.close()
        scratch.cleanup()
        if lock:
            lock.close()


if __name__ == "__main__":
    sys.exit(main())
