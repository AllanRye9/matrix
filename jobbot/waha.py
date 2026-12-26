"""WAHA client with session preflight, image-to-text fallback and useful errors."""
from __future__ import annotations

import logging
import time
from urllib.parse import urlsplit

import requests

from .models import Job

log = logging.getLogger("jobbot")


class PostFailed(Exception):
    """This message was definitely not sent."""


class PostUncertain(Exception):
    """The request may have been delivered; do not resend."""


class Fatal(Exception):
    """Posting cannot work right now (auth or session)."""


def format_message(job: Job) -> str:
    lines = [f"📢 *New Job: {job.title.replace('*', '')}*"]
    if job.company:
        lines.append(f"🏢 Company: {job.company}")
    lines.append(f"📍 District: {job.district}" if job.district else
              f"📍 Location: {job.location or 'Uganda'}")
    if job.deadline:
        lines.append(f"⏳ Deadline: {job.deadline:%d %b %Y}")
    lines += [f"🔗 Apply: {job.url}", f"🌐 Source: {job.source}",
              "⚠️ Never pay to apply for a job.",
              "🤝 Please share with someone who needs it."]
    return "\n".join(lines)


class Waha:
    def __init__(self, base_url: str, chat_id: str, api_key: str = "",
                 session_name: str = "", send_images: bool = True,
                 restart_wait: float = 60, poll: float = 5):
        base = base_url.rstrip("/")
        self.base = base[:-4] if base.lower().endswith("/api") else base
        self.chat_id, self.send_images = chat_id, send_images
        self.restart_wait, self.poll = restart_wait, poll
        self.explicit_session = bool(session_name)
        self.session_name = session_name or "default"
        self.http = requests.Session()
        if api_key:
            self.http.headers["X-Api-Key"] = api_key

    def _get(self, path: str) -> requests.Response:
        try:
            r = self.http.get(f"{self.base}{path}", timeout=15)
        except requests.RequestException as exc:
            raise Fatal(f"WAHA unreachable at {self.base}: {exc}")
        if r.status_code in (401, 403):
            raise Fatal(f"WAHA rejected the API key (HTTP {r.status_code})")
        return r

    def check(self) -> None:
        r = self._get(f"/api/sessions/{self.session_name}")
        if r.status_code == 404:
            status = self._discover()
        elif not r.ok:
            raise Fatal(f"Cannot read session '{self.session_name}': HTTP {r.status_code} {r.text[:300]}")
        else:
            try:
                status = r.json().get("status")
            except ValueError:
                raise Fatal(f"{self.base} did not answer like WAHA: {r.text[:200]}")
        if status == "FAILED":
            status = self._restart()
        if status == "SCAN_QR_CODE":
            raise Fatal(f"Session '{self.session_name}' is logged out. Scan the QR code "
                        "in the WAHA dashboard.")
        if status != "WORKING":
            raise Fatal(f"Session '{self.session_name}' is {status}, not WORKING. "
                        "Restart it or rescan the QR code in the WAHA dashboard.")

    def _restart(self) -> str:
        """Try one restart of a FAILED session and wait for it to settle."""
        log.warning("Session '%s' is FAILED; restarting it", self.session_name)
        path = f"/api/sessions/{self.session_name}"
        try:
            r = self.http.post(f"{self.base}{path}/restart", timeout=30)
        except requests.RequestException as exc:
            log.warning("Restart request failed: %s", exc)
            return "FAILED"
        if not r.ok:
            log.warning("Restart refused: HTTP %s %s", r.status_code, r.text[:200])
            return "FAILED"
        deadline = time.monotonic() + self.restart_wait
        status = "STARTING"
        while True:
            time.sleep(self.poll)
            r = self._get(path)
            try:
                status = r.json().get("status") if r.ok else status
            except ValueError:
                pass
            if status in ("WORKING", "SCAN_QR_CODE") or time.monotonic() >= deadline:
                return status

    def _discover(self) -> str:
        """The named session is missing: adopt the only working one, or say what exists."""
        r = self._get("/api/sessions?all=true")
        try:
            found = {s["name"]: s.get("status") for s in r.json()} if r.ok else None
        except (ValueError, TypeError, KeyError):
            found = None
        if found is None:
            raise Fatal(f"Session '{self.session_name}' not found and sessions could not be listed "
                        f"(HTTP {r.status_code}). Check that {self.base} is your WAHA server.")
        working = [name for name, status in found.items() if status == "WORKING"]
        if not self.explicit_session and len(working) == 1:
            self.session_name = working[0]
            log.info("Using WAHA session '%s' (set WAHA_SESSION to pin it)", self.session_name)
            return "WORKING"
        if not found:
            raise Fatal("WAHA lists no sessions for this server and API key. Create and start one "
                        "in the dashboard, then scan the QR code.")
        listing = ", ".join(f"{name} ({status})" for name, status in found.items())
        raise Fatal(f"Session '{self.session_name}' not found. Available: {listing}. "
                    "Set WAHA_SESSION in .env to a WORKING one.")

    def post_photo(self, jpeg_base64: str, caption: str) -> None:
        """Send a listing photo to the channel, or only the caption if images are off."""
        if not self.send_images:
            self._send("sendText", {"text": caption})
            return
        self._send("sendImage", {"caption": caption, "file": {
            "mimetype": "image/jpeg", "filename": "listing.jpg", "data": jpeg_base64}})

    def _send(self, endpoint: str, payload: dict) -> None:
        payload = {"session": self.session_name, "chatId": self.chat_id, **payload}
        try:
            r = self.http.post(f"{self.base}/api/{endpoint}", json=payload, timeout=(10, 60))
        except requests.ConnectTimeout as exc:
            raise PostFailed(str(exc))
        except requests.RequestException as exc:
            raise PostUncertain(str(exc))
        if r.status_code in (401, 403):
            raise Fatal(f"WAHA rejected the request (HTTP {r.status_code})")
        if not r.ok:
            detail = f"{endpoint} HTTP {r.status_code}: {r.text[:400]}"
            if r.status_code == 422 and "session status" in r.text.lower():
                raise Fatal(detail)
            raise PostFailed(detail)

    def _image_type(self, url: str) -> str:
        """Only JPEG/PNG that really resolve; the old code labelled everything JPEG."""
        try:
            r = requests.head(url, timeout=10, allow_redirects=True)
            kind = r.headers.get("Content-Type", "").split(";")[0].strip().lower()
            return kind if r.ok and kind in ("image/jpeg", "image/png") else ""
        except requests.RequestException:
            return ""

    def post(self, job: Job) -> None:
        message = format_message(job)
        kind = self._image_type(job.image_url) if self.send_images and job.image_url else ""
        if kind:
            name = urlsplit(job.image_url).path.rsplit("/", 1)[-1] or "job"
            try:
                self._send("sendImage", {"caption": message, "file": {
                    "mimetype": kind, "filename": name, "url": job.image_url}})
                return
            except PostFailed as exc:
                log.warning("Image rejected, sending text instead. %s", exc)
        self._send("sendText", {"text": message})
