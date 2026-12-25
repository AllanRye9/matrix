from __future__ import annotations

import logging
import random
import time
from itertools import zip_longest

from .extract import UGANDA_RE, enrich
from .http import Fetcher
from .models import Job
from .sources import collect
from .store import Store
from .waha import Fatal, PostFailed, PostUncertain, Waha, format_message

log = logging.getLogger("jobbot")


def run(sources: list, fetcher: Fetcher, store: Store, waha, limit: int,
        dry_run: bool = False, reliefweb_appname: str = "", pause=(3.0, 8.0), mark_seen: bool = False, stats: dict | None = None) -> int:
    """Returns a process exit code."""
    if not (dry_run or mark_seen):
        try:
            waha.check()  # fail fast, before scraping anything
        except Fatal as exc:
            log.error("%s", exc)
            return 1
    stats = {} if stats is None else stats

    enabled = [s for s in sources if s.get("enabled", True)]
    random.shuffle(enabled)
    batches, report = [], []
    for source in enabled:
        log.info("[%s] Scraping...", source["name"])
        jobs, status = collect(source, fetcher, reliefweb_appname)
        fresh = [j for j in jobs if not store.seen(j)]
        report.append((source["name"], len(jobs), len(fresh), status))
        batches.append([(source, j) for j in fresh])
    stats["sources"] = sorted(report)

    # Round-robin so one large site cannot use the whole post limit.
    queue = [item for group in zip_longest(*batches) for item in group if item]
    if mark_seen:
        for _, job in queue:
            store.save(job, "seen")
        log.info("Marked %d current job(s) as seen; nothing posted.", len(queue))
        return 0
    posted = failures = streak = 0
    for source, job in queue:
        if posted >= limit:
            break
        suspicious = False
        if job.detail_page:
            try:
                job, suspicious = enrich(job, fetcher.get(job.url).text)
            except Exception as exc:
                log.warning("[%s] Details unavailable for %s: %s", job.source, job.url, exc)
        if job.expired() or store.seen(job):
            if not dry_run:
                store.save(job, "expired" if job.expired() else "duplicate")
            continue
        if suspicious:
            log.warning("[%s] Skipped, asks applicants for money: %s", job.source, job.url)
            if not dry_run:
                store.save(job, "suspicious")
            continue
        if source.get("require_uganda") and not UGANDA_RE.search(f"{job.title} {job.location}"):
            continue
        if dry_run:
            print(format_message(job), end="\n\n")
            posted += 1
            continue
        try:
            waha.post(job)
        except PostUncertain as exc:
            log.warning("Delivery unknown, will not resend: %s (%s)", job.title, exc)
            store.save(job, "uncertain")
            failures += 1
            streak += 1
        except PostFailed as exc:
            log.error("[%s] Post failed for %s: %s", job.source, job.title, exc)
            failures += 1
            streak += 1
        except Fatal as exc:
            log.error("Posting stopped: %s", exc)
            failures += 1
            break
        else:
            store.save(job)
            posted += 1
            streak = 0
            log.info("[%s] Posted: %s", job.source, job.title)
            time.sleep(random.uniform(*pause))
        if streak >= 3:
            log.error("Posting stopped after 3 failures in a row")
            break

    stats.update(posted=posted, failures=failures)
    log.info("%-32s %6s %5s  %s", "SOURCE", "FOUND", "NEW", "STATUS")
    for name, found, new, status in sorted(report):
        log.info("%-32s %6d %5d  %s", name, found, new, status)
    log.info("Done. %s %d job(s), %d failure(s).",
             "Previewed" if dry_run else "Posted", posted, failures)
    if failures and not posted:
        return 1
    return 0 if any(found for _, found, _, _ in report) else 1
