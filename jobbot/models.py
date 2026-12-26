from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def clean(text: Optional[str]) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def canonical_url(url: str) -> str:
    """Drop fragments, tracking parameters and trailing slashes so reposts match."""
    p = urlsplit(url.strip())
    query = urlencode([
        (k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
        if not k.lower().startswith(("utm_", "fbclid", "gclid"))
    ])
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/", query, ""))


@dataclass
class Job:
    source: str
    title: str
    url: str
    company: str = ""
    location: str = ""
    district: str = ""
    deadline: Optional[date] = None
    image_url: Optional[str] = None
    detail_page: bool = True  # False when url is a shared listing page

    @property
    def fingerprint(self) -> str:
        """Cross-source identity; empty when the company is unknown (too risky to match)."""
        if not self.company:
            return ""
        norm = lambda s: re.sub(r"[^a-z0-9]+", "", s.lower())
        return f"{norm(self.title)}|{norm(self.company)}|{norm(self.location)}"

    def expired(self, today: Optional[date] = None) -> bool:
        return self.deadline is not None and self.deadline < (today or date.today())
