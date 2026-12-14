"""Fetch a tool's web page and pull out title, description, preview image and a bit of text."""
import re
import time
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
NO_FETCH = re.compile(r"^(x\.com|twitter\.com|www\.instagram\.com|www\.tiktok\.com|www\.youtube\.com|youtu\.be)$")
RETRY_AFTER_DAYS = 7


def domain(url: str) -> str:
    try:
        return urlparse(url).hostname.removeprefix("www.") or ""
    except Exception:
        return ""


def _meta(soup, *names):
    for n in names:
        tag = soup.find("meta", attrs={"property": n}) or soup.find("meta", attrs={"name": n})
        if tag and tag.get("content"):
            return tag["content"].strip()
    return ""


def _text(soup, limit=1200):
    for t in soup(["script", "style", "noscript", "nav", "footer", "header", "svg", "form"]):
        t.decompose()
    root = soup.find("article") or soup.find("main") or soup.find(id="readme") or soup.body or soup
    parts, size = [], 0
    for el in root.find_all(["h1", "h2", "h3", "p", "li"]):
        txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True))
        if len(txt) < 25:
            continue
        parts.append(txt)
        size += len(txt)
        if size > limit:
            break
    return " ".join(parts)[:limit]


def fetch_site(url: str) -> dict:
    host = urlparse(url).hostname or ""
    out = {"url": url, "fetched": int(time.time()), "ok": False}
    if NO_FETCH.match(host):
        out["skipped"] = "social"
        return out
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=15)
        out["status"] = r.status_code
        ctype = r.headers.get("content-type", "")
        if r.status_code >= 400:
            return out
        if "pdf" in ctype or url.lower().endswith(".pdf"):
            out.update(ok=True, title="", description="PDF document", image="", text="")
            return out
        if "html" not in ctype:
            return out
        soup = BeautifulSoup(r.text[:2_000_000], "html.parser")
        title = _meta(soup, "og:title", "twitter:title") or (soup.title.string.strip() if soup.title and soup.title.string else "")
        desc = _meta(soup, "og:description", "description", "twitter:description")
        img = _meta(soup, "og:image", "og:image:url", "twitter:image", "twitter:image:src")
        if img:
            img = urljoin(r.url, img)
        out.update(
            ok=True,
            final_url=r.url,
            title=title[:200],
            description=desc[:500],
            image=img,
            text=_text(soup),
        )
    except Exception as e:  # noqa: BLE001
        out["error"] = type(e).__name__
    return out


def needs_fetch(cache: dict, url: str) -> bool:
    c = cache.get(url)
    if not c:
        return True
    if c.get("ok") or c.get("skipped"):
        return False
    return time.time() - c.get("fetched", 0) > RETRY_AFTER_DAYS * 86400
