"""Polite HTTP client: retries, per-host delay, robots.txt, size cap."""
from __future__ import annotations

import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

MAX_BYTES = 5_000_000


class Blocked(Exception):
    """The site refuses automated access. Respected, never worked around."""


class Fetcher:
    def __init__(self, user_agent: str, delay: float = 1.5, timeout=(10, 25)):
        self.ua = user_agent
        self.delay = delay
        self.timeout = timeout
        self._robots: dict[str, RobotFileParser] = {}
        self._last: dict[str, float] = {}
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": user_agent,
            "Accept": "text/html,application/xhtml+xml,application/rss+xml,application/xml;q=0.9,*/*;q=0.8",
        })
        retry = Retry(total=2, connect=1, backoff_factor=1.5,
                      status_forcelist=(429, 500, 502, 503, 504),
                      allowed_methods=("GET", "HEAD"), raise_on_status=False)
        self.session.mount("https://", HTTPAdapter(max_retries=retry))
        self.session.mount("http://", HTTPAdapter(max_retries=retry))

    def _wait(self, host: str) -> None:
        gap = self.delay - (time.monotonic() - self._last.get(host, 0.0))
        if gap > 0:
            time.sleep(gap)
        self._last[host] = time.monotonic()

    def allowed(self, url: str) -> bool:
        p = urlsplit(url)
        root = f"{p.scheme}://{p.netloc}"
        if root not in self._robots:
            rp = RobotFileParser()
            self._wait(p.netloc)
            r = self.session.get(root + "/robots.txt", timeout=self.timeout)
            if r.status_code in (401, 403):
                rp.disallow_all = True
            elif r.status_code >= 500:
                raise requests.HTTPError(f"robots.txt returned {r.status_code}", response=r)
            elif r.status_code >= 400:
                rp.allow_all = True
            else:
                rp.parse(r.text.splitlines())
            self._robots[root] = rp
        return self._robots[root].can_fetch(self.ua, url)

    def get(self, url: str, **kwargs) -> requests.Response:
        if not self.allowed(url):
            raise Blocked(f"robots.txt disallows {url}")
        self._wait(urlsplit(url).netloc)
        r = self.session.get(url, timeout=self.timeout, stream=True, **kwargs)
        if r.status_code in (401, 403):
            r.close()
            raise Blocked(f"HTTP {r.status_code} from {url}")
        r.raise_for_status()
        body = bytearray()
        for chunk in r.iter_content(65536):
            body.extend(chunk)
            if len(body) > MAX_BYTES:
                r.close()
                raise requests.RequestException(f"Response too large: {url}")
        r._content = bytes(body)
        return r
