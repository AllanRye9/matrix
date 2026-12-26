from __future__ import annotations

import logging
import random
import time
from collections import Counter, deque
from itertools import zip_longest

from .districts import district_of
from .extract import UGANDA_RE, enrich
from .http import Fetcher
from .models import Job
from .sources import collect
from .store import Store
from .waha import Fatal, PostFailed, PostUncertain, Waha, format_message

log = logging.getLogger("jobbot")


def run(sources: list, fetcher: Fetcher, store: Store, waha, limit: int,
        dry_run: bool = False, reliefweb_appname: str = "", pause=(3.0, 8.0), mark_seen: bool = False, stats: dict | None = None,
        district_cap: int = 0) -> int:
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
    cap = district_cap or max(1, limit // 3)
    per_district, deferred, scanned, drained = Counter(), [], 0, False
    pending = deque((source, job, False) for source, job in queue)
    while posted < limit:
        # Held-back jobs fill the gap once the queue ends or enough pages were checked.
        if deferred and (not pending or (scanned >= limit * 4 and not drained)):
            pending.extendleft(reversed(deferred))
            deferred, drained = [], True
        if not pending:
            break
        source, job, held = pending.popleft()
        scanned += 1
        suspicious = False
        if job.detail_page and not held:
            try:
                job, suspicious = enrich(job, fetcher.get(job.url).text,
                                         source.get("title_from_h1", False))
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
        job.district = job.district or district_of(job.title, job.location, job.company)
        if source.get("require_uganda") and not (
                job.district or UGANDA_RE.search(f"{job.title} {job.location}")):
            continue
        if not held and not drained and job.district and per_district[job.district] >= cap:
            deferred.append((source, job, True))
            continue
        if dry_run:
            print(format_message(job), end="\n\n")
            posted += 1
            per_district[job.district] += 1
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
            per_district[job.district] += 1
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
