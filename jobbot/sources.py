"""Fetch one source, trying feeds first and listing pages second."""
from __future__ import annotations

import logging
from datetime import date
from urllib.parse import urlsplit

import requests

from .extract import parse_feed, parse_listing, parse_reliefweb, parse_table
from .http import Blocked, Fetcher
from .models import Job

log = logging.getLogger("jobbot")


def collect(source: dict, fetcher: Fetcher, reliefweb_appname: str = "") -> tuple[list[Job], str]:
    """Returns (jobs, status). Never raises for a single bad source."""
    name, kind = source["name"], source.get("type", "html")
    errors = []

    if kind == "reliefweb":
        if not reliefweb_appname:
            return [], "skipped: RELIEFWEB_APPNAME not set"
        try:
            r = fetcher.session.post(
                "https://api.reliefweb.int/v2/jobs", params={"appname": reliefweb_appname},
                timeout=fetcher.timeout,
                json={"filter": {"field": "country.iso3", "value": "uga"},
                      "sort": ["date.created:desc"], "limit": 40,
                      "fields": {"include": ["title", "url", "url_alias", "source.name",
                                             "city.name", "date.closing"]}})
            r.raise_for_status()
            jobs = parse_reliefweb(r.json(), name)
            return jobs, "ok" if jobs else "empty"
        except (requests.RequestException, ValueError) as exc:
            return [], f"error: {exc}"

    for feed in source.get("feeds", []):
        try:
            jobs = parse_feed(fetcher.get(feed).content, name)
            if jobs:
                return jobs, "ok (feed)"
            errors.append("feed empty")
        except Exception as exc:  # fall through to the listing page
            errors.append(f"feed: {exc}")

    jobs: dict[str, Job] = {}
    for page in source.get("pages", []):
        try:
            text = fetcher.get(page).text
            if kind == "table":
                found = parse_table(text, page, name, source.get("company", ""))
            else:
                found = parse_listing(text, page, name, source["link_pattern"])
            for job in found:
                jobs.setdefault(job.url, job)
            if kind == "table" and found:
                break  # the other pages are alternative addresses for the same table
        except requests.exceptions.SSLError:
            host = urlsplit(page).netloc
            log.warning("[%s] Invalid TLS certificate on %s", name, host)
            errors.append(f"invalid TLS certificate on {host}")
        except Blocked as exc:
            errors.append(f"blocked: {exc}")
            break
        except Exception as exc:  # one broken page must not end the run
            errors.append(str(exc))

    if kind == "table":
        live = [j for j in jobs.values() if not j.expired(date.today())]
        if jobs and not live:
            return [], "ok (no open vacancies)"
        jobs = {j.url: j for j in live}
    if jobs:
        return list(jobs.values()), "ok"
    return [], "; ".join(errors) or "empty: no links matched, check link_pattern"
