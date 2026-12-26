"""Piitrade listing photos to the WhatsApp channel."""
from __future__ import annotations

import base64
import io
import logging
import re
import sqlite3
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from PIL import Image

from .http import Blocked
from .models import canonical_url, clean
from .waha import Fatal, PostFailed, PostUncertain

log = logging.getLogger("jobbot")

LISTING = re.compile(r"/listings/[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}/?$", re.I)
PRICE = re.compile(r"UGX\s*([\d,]+)(\s*/\s*[A-Za-z]+)?")
IMAGE_HOSTS = {"piitrade.com", "www.piitrade.com", "piitrade.up.railway.app"}
MAX_SIDE = 1600


@dataclass
class Listing:
    url: str
    title: str
    image_url: str
    price: str = ""


def _image_url(img, base: str) -> str:
    """The original product photo behind an <img>, or '' for logos and icons."""
    srcset = img.get("srcset") or img.get("srcSet") or ""
    for raw in (img.get("src"), img.get("data-src"), srcset.split(" ")[0]):
        if not raw or raw.startswith("data:"):
            continue
        url = urljoin(base, raw)
        parts = urlsplit(url)
        if parts.path == "/_next/image":  # unwrap the Next.js resizing proxy
            url = urljoin(base, parse_qs(parts.query).get("url", [""])[0])
            parts = urlsplit(url)
        name = parts.path.partition("/api/images/")[2]
        if (parts.scheme == "https" and parts.hostname in IMAGE_HOSTS
                and name and not name.lower().startswith("media")):
            return url
    return ""


def _price(card) -> str:
    """Current price: ignore struck-through old prices. 'UGX 1' is a placeholder."""
    parts = []
    for node in card.find_all(string=True):
        struck = any(p.name in ("del", "s") or "line-through" in " ".join(p.get("class") or [])
                     for p in node.parents)
        if not struck:
            parts.append(node)
    match = PRICE.search(clean(" ".join(parts)))
    if not match or int(match[1].replace(",", "") or 0) <= 1:
        return ""
    return f"UGX {match[1]}{(match[2] or '').replace(' ', '')}"


def parse(html: str, base: str) -> list[Listing]:
    soup = BeautifulSoup(html, "html.parser")

    def target(anchor) -> str:
        url = canonical_url(urljoin(base, anchor.get("href", "")))
        return url if LISTING.search(urlsplit(url).path) else ""

    found: dict[str, Listing] = {}
    for anchor in soup.find_all("a", href=True):
        url = target(anchor)
        if not url or url in found:
            continue
        # Grow from the link to the whole card, stopping before a neighbouring listing.
        card = anchor
        while card.parent is not None and card.parent.name not in ("body", "html", "[document]"):
            others = {target(a) for a in card.parent.find_all("a", href=True)} - {"", url}
            if others:
                break
            card = card.parent
            if PRICE.search(card.get_text(" ")) and any(_image_url(i, base) for i in card.find_all("img")):
                break
        image = title = ""
        for img in card.find_all("img"):
            image = _image_url(img, base)
            if image:
                title = clean(img.get("alt"))
                break
        if not image:
            continue
        heading = card.find(["h2", "h3", "h4"])
        title = clean(heading.get_text(" ")) if heading else title or clean(anchor.get_text(" "))
        if title:
            found[url] = Listing(url, title, image, _price(card))
    return list(found.values())


def caption(item: Listing) -> str:
    lines = [f"🛒 *{item.title.replace('*', '')[:150]}*",
             f"💰 {item.price}" if item.price else "💰 Contact seller for price",
             f"🔗 {item.url}"]
    return "\n".join(lines)


def to_jpeg(data: bytes) -> bytes:
    """WhatsApp needs JPEG here; many listing photos are WebP."""
    with Image.open(io.BytesIO(data)) as source:
        rgba = source.convert("RGBA")
    flat = Image.new("RGB", rgba.size, "white")
    flat.paste(rgba, mask=rgba.getchannel("A"))
    flat.thumbnail((MAX_SIDE, MAX_SIDE))
    out = io.BytesIO()
    flat.save(out, "JPEG", quality=85)
    return out.getvalue()


class History:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path, timeout=30)
        self.db.execute("""CREATE TABLE IF NOT EXISTS statuses (
            url TEXT PRIMARY KEY, status TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
        self.db.commit()

    def seen(self, url: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM statuses WHERE url = ?", (url,)).fetchone())

    def today(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM statuses WHERE created_at > "
                               "datetime('now', '-1 day')").fetchone()[0]

    def save(self, url: str, status: str) -> None:
        self.db.execute("INSERT OR IGNORE INTO statuses (url, status) VALUES (?, ?)", (url, status))
        self.db.commit()

    def close(self) -> None:
        self.db.close()


def run(fetcher, history: History, waha, page_url: str, per_run: int, per_day: int,
        dry_run: bool = False, pause: float = 30, stats: dict | None = None) -> int:
    stats = {} if stats is None else stats
    stats.update(posted=0, failures=0)
    try:
        items = parse(fetcher.get(page_url).text, page_url)
    except (requests.RequestException, Blocked) as exc:
        log.error("Cannot read %s: %s", page_url, exc)
        return 1
    if not items:
        log.error("No listings with photos found on %s; the page layout may have changed", page_url)
        return 1
    fresh = [i for i in items if not history.seen(i.url)]
    room = min(per_run, per_day - history.today())
    log.info("Piitrade: %d listings, %d new, posting up to %d", len(items), len(fresh), max(room, 0))
    if room <= 0 or not fresh:
        return 0
    if not dry_run:
        try:
            waha.check()
        except Fatal as exc:
            log.error("%s", exc)
            return 1
    for item in fresh:
        if stats["posted"] >= room or stats["failures"] >= 3:
            break
        if dry_run:
            print(f"\n{caption(item)}\n🖼 {item.image_url}")
            stats["posted"] += 1
            continue
        try:
            photo = to_jpeg(fetcher.get(item.image_url).content)
        except (requests.RequestException, Blocked, OSError, ValueError,
                Image.DecompressionBombError) as exc:
            log.warning("Photo unusable for %s: %s", item.url, exc)
            stats["failures"] += 1
            continue
        if stats["posted"]:
            time.sleep(pause)
        try:
            waha.post_photo(base64.b64encode(photo).decode(), caption(item))
        except PostFailed as exc:
            log.error("Listing rejected for %s: %s", item.url, exc)
            stats["failures"] += 1
            continue
        except PostUncertain as exc:
            log.warning("Listing may or may not have posted, not retrying %s: %s", item.url, exc)
            history.save(item.url, "uncertain")
            stats["failures"] += 1
            continue
        except Fatal as exc:
            log.error("%s", exc)
            return 1
        history.save(item.url, "posted")
        stats["posted"] += 1
        log.info("Listing posted: %s", item.title)
    log.info("Done. Posted %d listing(s).", stats["posted"])
    return 1 if stats["failures"] and not stats["posted"] else 0
