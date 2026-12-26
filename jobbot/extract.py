"""Turn feeds, listing pages, tables, APIs and detail pages into Job objects."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from typing import Iterator, Optional
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

from .districts import district_of
from .models import Job, canonical_url, clean

UGANDA_RE = re.compile(
    r"\b(uganda|kampala|entebbe|wakiso|mukono|jinja|gulu|mbarara|arua|lira|mbale|soroti|moroto|"
    r"kabale|masaka|hoima|fort portal|yumbe|adjumani|kyaka|nakivale|kyangwali)\b", re.I)

GENERIC_LINK_TEXT = {"", "apply", "apply now", "read more", "view", "view job", "details",
                     "more", "easy apply", "see more", "job details"}


def split_title(title: str) -> tuple[str, str]:
    """'Driver at BRAC' / 'Driver Jobs – BRAC' -> (role, company)."""
    title = clean(title)
    title = re.sub(r"\s*\|\s*(?:deadline|closing date|apply by)\b.*$", "", title, flags=re.I)
    # A dash only separates the company in the "Role Jobs – Company" form.
    for pattern in (r"^(.+?\bJobs?)\s+[–—-]\s+(.+)$", r"^(.+)\s+(?:job\s+)?at\s+(.+)$"):
        m = re.match(pattern, title, re.I)
        if m:
            role = re.sub(r"\s+Jobs?$", "", m.group(1), flags=re.I)
            return clean(role), clean(m.group(2))
    return title, ""


def parse_date(text: Optional[str]) -> Optional[date]:
    text = clean(text)
    if not text:
        return None
    iso = re.match(r"(\d{4}-\d{2}-\d{2})", text)
    candidates = [iso.group(1)] if iso else [re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", text)]
    for value in candidates:
        for fmt in ("%Y-%m-%d", "%d %b %Y", "%d %B %Y", "%d/%m/%Y", "%d-%b-%Y"):
            try:
                return datetime.strptime(value, fmt).date()
            except ValueError:
                pass
    return None


def parse_feed(xml: bytes, source: str) -> list[Job]:
    if b"<!DOCTYPE" in xml[:2000].upper() or b"<!ENTITY" in xml.upper():
        raise ValueError("Feed with a DTD rejected")
    root = ET.fromstring(xml.lstrip())
    atom = "{http://www.w3.org/2005/Atom}"
    jobs = []
    for item in [*root.iter("item"), *root.iter(atom + "entry")]:
        title = item.findtext("title") or item.findtext(atom + "title")
        link = item.findtext("link")
        if not link:
            el = item.find(atom + "link")
            link = el.get("href") if el is not None else None
        if not title or not link or urlsplit(link.strip()).scheme not in ("http", "https"):
            continue
        role, company = split_title(title)
        jobs.append(Job(source, role, canonical_url(link), company=company))
    return jobs


def parse_listing(html: str, page_url: str, source: str, link_pattern: str) -> list[Job]:
    """Match job links by URL shape, which survives redesigns better than CSS classes."""
    soup = BeautifulSoup(html, "html.parser")
    pattern = re.compile(link_pattern, re.I)
    host = urlsplit(page_url).netloc.lower().removeprefix("www.")
    found: dict[str, str] = {}
    for a in soup.find_all("a", href=True):
        url = urljoin(page_url, a["href"].strip())
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.netloc.lower().removeprefix("www.") != host:
            continue
        if not pattern.search(parts.path):
            continue
        heading = a.find(["h1", "h2", "h3", "h4", "p"])
        title = clean((heading or a).get_text(" ", strip=True)) or clean(a.get("title"))
        title = re.sub(r"^view details\s*[–—-]\s*", "", title, flags=re.I)
        if title.lower() in GENERIC_LINK_TEXT:
            title = clean(a.get("title"))
        key = canonical_url(url)
        if len(title) > len(found.get(key, "")) and 4 <= len(title) <= 200:
            found[key] = title
    jobs = []
    for url, title in found.items():
        role, company = split_title(title)
        jobs.append(Job(source, role, url, company=company))
    return jobs


def parse_table(html: str, page_url: str, source: str, company: str = "") -> list[Job]:
    """Vacancy tables with Post / Ministry / Closing date / Status columns (PSC)."""
    soup = BeautifulSoup(html, "html.parser")
    jobs = []
    for table in soup.find_all("table"):
        head = [clean(c.get_text(" ")).lower() for c in table.find_all("th")]
        def col(*names):
            return next((i for i, h in enumerate(head) if any(n in h for n in names)), None)
        post, ministry = col("post", "title", "position"), col("ministry", "agency", "employer")
        closing, status, ref = col("closing", "deadline"), col("status"), col("ref")
        if post is None or closing is None:
            continue
        for row in table.find_all("tr"):
            cells = row.find_all("td")
            if len(cells) < len(head):
                continue
            text = [clean(c.get_text(" ")) for c in cells]
            if status is not None and text[status].lower() != "open":
                continue
            link = row.find("a", href=True)
            if link:
                url = canonical_url(urljoin(page_url, link["href"]))
            else:  # unique per vacancy so deduplication still works
                ident = text[ref] if ref is not None else text[post]
                url = f"{page_url}#{re.sub(r'[^A-Za-z0-9]+', '-', ident).strip('-')}"
            jobs.append(Job(source, text[post], url,
                            company=text[ministry] if ministry is not None else company,
                            location="Uganda", deadline=parse_date(text[closing]),
                            detail_page=bool(link)))
    return jobs


def parse_reliefweb(payload: dict, source: str) -> list[Job]:
    jobs = []
    for item in payload.get("data", []):
        f = item.get("fields", {})
        url = f.get("url_alias") or f.get("url")
        if not url or not f.get("title"):
            continue
        orgs = f.get("source") or [{}]
        cities = f.get("city") or []
        jobs.append(Job(source, clean(f["title"]), canonical_url(url),
                        company=clean(orgs[0].get("name")),
                        location=", ".join([c.get("name", "") for c in cities] + ["Uganda"]),
                        deadline=parse_date((f.get("date") or {}).get("closing")),
                        detail_page=False))
    return jobs


def _walk(node) -> Iterator[dict]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


def looks_like_fee_scam(text: str) -> bool:
    """Flags adverts that demand payment. Sentences that deny any fee are ignored."""
    demand = re.compile(
        r"\b(pay|send|deposit)\b.{0,60}\b(registration|application|processing|interview|medical|training)\s+fee"
        r"|\b(registration|application|processing|interview)\s+fee\s+of\b"
        r"|\bsend\b.{0,40}\bmobile money\b", re.I)
    negated = re.compile(r"\b(no|not|never|without|free of)\b|n't", re.I)
    return any(demand.search(s) and not negated.search(s) for s in re.split(r"(?<=[.!?\n])\s+", text))


def enrich(job: Job, html: str, title_from_h1: bool = False) -> tuple[Job, bool]:
    """Fill gaps from schema.org JobPosting and OpenGraph tags. Returns (job, is_suspicious)."""
    soup = BeautifulSoup(html, "html.parser")
    heading = soup.find("h1") if title_from_h1 else None
    if heading:  # listing cards on these sites run many fields together
        role, company = split_title(heading.get_text(" ", strip=True))
        if 4 <= len(role) <= 200:
            job.title, job.company = role, company or job.company
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or "", strict=False)
        except ValueError:
            continue
        posting = next((n for n in _walk(data) if n.get("@type") == "JobPosting"), None)
        if not posting:
            continue
        org = posting.get("hiringOrganization")
        name = org.get("name") if isinstance(org, dict) else org
        if isinstance(name, str) and name.strip():
            job.company = clean(name)
        if isinstance(posting.get("title"), str) and posting["title"].strip():
            job.title = split_title(posting["title"])[0]
        places = [clean(str(v)) for n in _walk(posting.get("jobLocation"))
                  for k, v in n.items() if k in ("addressLocality", "addressRegion", "addressCountry")
                  and isinstance(v, str)]
        if places:
            job.location = ", ".join(dict.fromkeys(places))
        job.deadline = parse_date(str(posting.get("validThrough") or "")) or job.deadline
        break
    if not job.deadline:
        m = re.search(r"(?:deadline|closing date|apply by)\s*(?:of this job)?\s*[:\-]?\s*(?:\w+day,?\s+)?"
                      r"(\d{1,2}(?:st|nd|rd|th)?[\s\-/]\w+[\s\-/]\d{4})", soup.get_text(" "), re.I)
        job.deadline = parse_date(m.group(1)) if m else None
    station = re.search(r"(?:duty station|work ?station|job location|location)\s*[:\-]\s*([^\n|•]{2,60})",
                        soup.get_text("\n"), re.I)
    job.district = district_of(job.title, station.group(1) if station else "", job.location, job.company)
    meta = soup.find("meta", property="og:image") or soup.find("meta", attrs={"name": "twitter:image"})
    if meta and meta.get("content"):
        image = urljoin(job.url, meta["content"].strip())
        if urlsplit(image).scheme in ("http", "https") and not urlsplit(image).path.lower().endswith(".svg"):
            job.image_url = image
    return job, looks_like_fee_scam(soup.get_text("\n"))
