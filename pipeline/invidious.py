"""Transcripts and video length through public Invidious servers.

The Invidious server talks to YouTube, so this works from datacenter IPs (GitHub Actions) where YouTube
blocks direct transcript requests. These are volunteer servers: keep the volume low.
"""
import html
import re
import time

import requests

DIRECTORY = "https://api.invidious.io/instances.json?sort_by=health"
KNOWN = ["https://yt.chocolatemoo53.com"]  # had captions working when tested (Dec 2026)
UA = {"User-Agent": "ai-tool-finder (+https://github.com/sanjaymalladi/ai-tool-finder)"}
BLOCKED = "blocked"

_servers: list[str] | None = None


def servers() -> list[str]:
    """Live servers with the API turned on, healthiest first; cached for this run."""
    global _servers
    if _servers is None:
        found = []
        try:
            for name, d in requests.get(DIRECTORY, headers=UA, timeout=20).json():
                if d.get("type") == "https" and d.get("api") and d.get("uri"):
                    found.append(d["uri"].rstrip("/"))
        except Exception:  # noqa: BLE001 — directory down: fall back to the known list
            pass
        _servers = list(dict.fromkeys(KNOWN + found))
    return _servers


def _get(server: str, path: str, as_json=True):
    r = requests.get(server + path, headers=UA, timeout=60)
    r.raise_for_status()
    return r.json() if as_json else r.text


def _ts(s: str) -> float:
    h, m, rest = s.split(":")
    return int(h) * 3600 + int(m) * 60 + float(rest)


def parse_vtt(vtt: str) -> list[list]:
    """YouTube auto captions roll: each cue repeats the previous line, the last line is the new text."""
    segs = []
    for block in vtt.split("\n\n"):
        lines = block.strip().split("\n")
        if not lines or "-->" not in lines[0]:
            continue
        a, b = [_ts(x.strip().split(" ")[0]) for x in lines[0].split("-->")]
        body = [l for l in lines[1:] if l.strip()]
        if not body or b - a < 0.05:  # 10 ms "hold" cues carry no new text
            continue
        text = html.unescape(re.sub(r"<[^>]+>", "", body[-1])).strip()
        if text:
            segs.append([round(a, 1), text])
    return segs


def transcript(vid: str):
    """Segments, None if the video has no English captions, or BLOCKED if no server could answer."""
    for server in servers()[:6]:
        try:
            tracks = _get(server, f"/api/v1/captions/{vid}").get("captions")
        except Exception:  # noqa: BLE001 — server down, API off, or blocked: try the next one
            continue
        if tracks is None:
            continue
        en = [t for t in tracks if t.get("languageCode", "").startswith("en")]
        if not en:
            if tracks:  # captions exist, just not English
                return None
            continue  # empty list can also mean the server failed to reach YouTube
        en.sort(key=lambda t: "auto" in t.get("label", "").lower())  # human captions first
        try:
            segs = parse_vtt(_get(server, en[0]["url"], as_json=False))
        except Exception:  # noqa: BLE001
            continue
        if segs:
            return segs
        time.sleep(2)
    return BLOCKED


def duration(vid: str) -> int | None:
    for server in servers()[:6]:
        try:
            n = _get(server, f"/api/v1/videos/{vid}?fields=lengthSeconds").get("lengthSeconds")
            if n:
                return int(n)
        except Exception:  # noqa: BLE001
            continue
    return None
