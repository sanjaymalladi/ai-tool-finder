# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "requests>=2.32",
#   "beautifulsoup4>=4.12",
#   "youtube-transcript-api>=1.2",
#   "yt-dlp[default]",
# ]
# ///
"""AI tool finder pipeline.

  uv run pipeline/update.py                      # new videos from RSS (what the scheduler runs)
  uv run pipeline/update.py --since 2026-01-01   # backfill everything uploaded since a date
  uv run pipeline/update.py --build-only         # only rebuild site/data from what is stored

Each stage only does missing work, so the script can be stopped and re-run at any time.
"""
import argparse
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).parent))
import invidious  # noqa: E402
import llm  # noqa: E402
import parse  # noqa: E402
import sites  # noqa: E402
from build import build  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
VIDEOS = ROOT / "data" / "videos"
CACHE = ROOT / "data" / "cache"
CHANNEL_ID = "UCIgnGlGkVRhd4qNFcEwLL4A"
CHANNEL_URL = "https://www.youtube.com/@theAIsearch/videos"
RSS = f"https://www.youtube.com/feeds/videos.xml?channel_id={CHANNEL_ID}"
MAX_TRANSCRIPT_TRIES = 6   # answers of "no transcript"
MAX_BLOCKED_TRIES = 30     # runs where no source could answer (about 10 days at 3 runs a day)
BLOCKED = invidious.BLOCKED  # YouTube is rate limiting this IP; try again in a later run
ON_CI = bool(os.environ.get("GITHUB_ACTIONS"))  # datacenter IP: YouTube blocks direct requests


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def load_env():
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def read_json(p: Path, default):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(p: Path, data, compact=False):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":") if compact else None,
                              indent=None if compact else 1), encoding="utf-8")
    for attempt in range(10):  # Windows: antivirus/indexer can briefly lock the target
        try:
            tmp.replace(p)
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(1)


def vpath(vid):
    return VIDEOS / f"{vid}.json"


def pause(a=5, b=10):
    time.sleep(random.uniform(a, b))


# ── YouTube ──────────────────────────────────────────────────────────────────

def ytdlp(*args, timeout=180):
    return subprocess.run([sys.executable, "-m", "yt_dlp", "--no-warnings", *args],
                          capture_output=True, text=True, encoding="utf-8", timeout=timeout)


RSS_NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "m": "http://search.yahoo.com/mrss/"}
_rss: dict[str, dict] = {}


def rss_ids() -> list[str]:
    for attempt in range(3):
        try:
            r = requests.get(RSS, timeout=30)
            r.raise_for_status()
            break
        except requests.RequestException as e:
            if attempt == 2:
                log(f"RSS feed unavailable ({e}); skipping new videos this run")
                return []
            time.sleep(20 * (attempt + 1))
    ids = []
    for e in ET.fromstring(r.content).findall("a:entry", RSS_NS):
        vid = e.findtext("yt:videoId", namespaces=RSS_NS)
        stats = e.find("m:group/m:community/m:statistics", RSS_NS)
        _rss[vid] = {
            "title": e.findtext("a:title", "", RSS_NS),
            "published": e.findtext("a:published", "", RSS_NS),
            "description": e.find("m:group", RSS_NS).findtext("m:description", "", RSS_NS),
            "views": int(stats.get("views")) if stats is not None and stats.get("views") else None,
        }
        ids.append(vid)
    return ids


CHAPTER_LINE = re.compile(r"^\s*(?:(\d+):)?(\d{1,2}):(\d{2})\s+(.+?)\s*$", re.M)


def chapters_from_description(description: str, duration: int | None) -> list[dict]:
    """YouTube makes chapters from description timestamps (first one 0:00); same rule here."""
    found = [(int(h or 0) * 3600 + int(m) * 60 + int(s), t) for h, m, s, t in CHAPTER_LINE.findall(description)
             if int(s) < 60 and (not h or int(m) < 60)]  # YouTube skips impossible times like 27:65
    if not found or found[0][0] != 0:
        return []
    out = []
    for i, (start, title) in enumerate(found):
        end = found[i + 1][0] if i + 1 < len(found) else (duration or start + 600)
        out.append({"start_time": start, "end_time": end, "title": title})
    return out


def info_from_rss(vid: str) -> dict | None:
    r = _rss.get(vid)
    if not r:
        return None
    import datetime as dt
    when = dt.datetime.fromisoformat(r["published"])
    length = invidious.duration(vid)
    return {
        "id": vid,
        "title": r["title"],
        "upload_date": when.strftime("%Y%m%d"),
        "timestamp": int(when.timestamp()),
        "duration": length,
        "description": r["description"],
        "chapters": chapters_from_description(r["description"], length),
        "thumbnail": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
        "view_count": r["views"],
        "transcript": None,
        "transcript_tries": 0,
    }


def channel_ids() -> list[str]:
    p = ytdlp("--flat-playlist", "--print", "%(id)s", CHANNEL_URL, timeout=600)
    if p.returncode != 0:
        raise RuntimeError(p.stderr[-500:])
    return [x.strip() for x in p.stdout.splitlines() if x.strip()]


def fetch_info(vid: str) -> dict | None:
    if ON_CI and vid in _rss:  # yt-dlp is blocked on GitHub's IPs; RSS has everything we need
        return info_from_rss(vid)
    p = ytdlp("-j", "--skip-download", f"https://www.youtube.com/watch?v={vid}")
    if p.returncode != 0:
        log(f"  ! info failed {vid}: {p.stderr.strip()[-200:]}")
        if vid in _rss:
            log("    using the RSS feed instead")
            return info_from_rss(vid)
        return None
    d = json.loads(p.stdout)
    if d.get("live_status") in ("is_upcoming", "is_live"):
        return None
    return {
        "id": d["id"],
        "title": d.get("title", ""),
        "upload_date": d.get("upload_date", ""),
        "timestamp": d.get("timestamp"),
        "duration": d.get("duration"),
        "description": d.get("description", ""),
        "chapters": [{"start_time": int(c["start_time"]), "end_time": int(c["end_time"]), "title": c["title"]}
                     for c in (d.get("chapters") or [])],
        "thumbnail": f"https://i.ytimg.com/vi/{d['id']}/hqdefault.jpg",
        "view_count": d.get("view_count"),
        "transcript": None,
        "transcript_tries": 0,
    }


def fetch_transcript(vid: str):
    """Segments, None if the video has no transcript, or BLOCKED if no source could answer.

    Order: direct (home IP only), Invidious (works anywhere), yt-dlp (home IP only)."""
    if ON_CI:
        return invidious.transcript(vid)
    blocked = False
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
        t = YouTubeTranscriptApi().fetch(vid, languages=["en", "en-US", "en-GB"])
        return [[round(s.start, 1), s.text] for s in t]
    except Exception as e:  # noqa: BLE001
        blocked = type(e).__name__ in ("IpBlocked", "RequestBlocked", "TooManyRequests")
        log(f"  · transcript api failed ({type(e).__name__}), trying Invidious")
    segs = invidious.transcript(vid)
    if segs != BLOCKED:
        return segs
    log("  · Invidious could not answer, trying yt-dlp")
    pause(3, 6)
    with tempfile.TemporaryDirectory() as tmp:
        p = ytdlp("--skip-download", "--write-auto-subs", "--write-subs", "--sub-langs", "en-orig,en",
                  "--sub-format", "json3", "-o", str(Path(tmp) / "%(id)s"), f"https://www.youtube.com/watch?v={vid}")
        files = list(Path(tmp).glob("*.json3"))
        if not files:
            log(f"  · yt-dlp subs failed: {p.stderr.strip()[-160:]}")
            return BLOCKED if (blocked or "429" in p.stderr) else None
        ev = json.loads(files[0].read_text(encoding="utf-8")).get("events", [])
        segs = []
        for e in ev:
            txt = "".join(s.get("utf8", "") for s in e.get("segs") or []).strip()
            if txt:
                segs.append([round(e.get("tStartMs", 0) / 1000, 1), txt])
        return segs or None


# ── stages ───────────────────────────────────────────────────────────────────

def discover(since: str | None, max_new: int) -> None:
    if since:
        ids = channel_ids()
        log(f"channel lists {len(ids)} videos; collecting uploads since {since}")
    else:
        ids = rss_ids()
        log(f"RSS lists {len(ids)} recent videos")
    cutoff = since.replace("-", "") if since else None
    added = 0
    for vid in ids:
        existing = read_json(vpath(vid), None)
        if existing:
            if cutoff and existing.get("upload_date", "") < cutoff:
                break
            continue
        if added >= max_new:
            log(f"reached --max-new {max_new}; run again to continue")
            break
        info = fetch_info(vid)
        pause(2, 5)
        if not info:
            continue
        if cutoff and info["upload_date"] < cutoff:
            log(f"reached {info['upload_date']} (before {since}); stopping")
            break
        write_json(vpath(vid), info)
        added += 1
        log(f"+ {info['upload_date']} {vid} {info['title'][:70]}")
    log(f"discover: {added} new videos")


def transcripts(limit: int, gap: float) -> None:
    todo = []
    for p in sorted(VIDEOS.glob("*.json")):
        v = read_json(p, {})
        if v.get("transcript") is None and not gave_up(v):
            todo.append(v)
    todo.sort(key=lambda v: v.get("upload_date", ""), reverse=True)
    log(f"transcripts: {len(todo)} missing, doing up to {limit}")
    fails_in_row = blocked_in_row = 0
    for v in todo[:limit]:
        segs = fetch_transcript(v["id"])
        if segs == BLOCKED:
            v["transcript_blocked"] = v.get("transcript_blocked", 0) + 1
            write_json(vpath(v["id"]), v)
            blocked_in_row += 1
            log(f"  · {v['id']} no source could answer (blocked run {v['transcript_blocked']})")
            if blocked_in_row >= 3:
                log("  3 blocked in a row; leaving the rest for a later run")
                return
            pause(gap, gap * 1.8)
            continue
        blocked_in_row = 0
        v["transcript_tries"] = v.get("transcript_tries", 0) + 1
        if segs:
            v["transcript"] = segs
            fails_in_row = 0
            log(f"  ✓ {v['id']} {len(segs)} lines")
        else:
            fails_in_row += 1
            log(f"  ✗ {v['id']} no transcript (try {v['transcript_tries']})")
        write_json(vpath(v["id"]), v)
        if fails_in_row >= 3:
            log("  3 failures in a row, YouTube is probably rate limiting; stopping transcripts for now")
            break
        pause(gap, gap * 1.8)


def gave_up(v: dict) -> bool:
    return v.get("transcript_tries", 0) >= MAX_TRANSCRIPT_TRIES or v.get("transcript_blocked", 0) >= MAX_BLOCKED_TRIES


def mentions() -> None:
    n = 0
    for p in VIDEOS.glob("*.json"):
        v = read_json(p, {})
        new = parse.build_mentions(v)
        old = v.get("mentions")
        if new != old:
            v["mentions"] = new
            if old is not None and [m["name"] for m in old] != [m["name"] for m in new]:
                v.pop("llm", None)
            write_json(p, v)
            n += 1
    log(f"mentions: updated {n} videos")


def site_meta() -> dict:
    cache_file = CACHE / "sites.json"
    cache = read_json(cache_file, {})
    urls = set()
    for p in VIDEOS.glob("*.json"):
        for m in read_json(p, {}).get("mentions") or []:
            if m["links"]:
                urls.add(m["links"][0])
    todo = [u for u in urls if sites.needs_fetch(cache, u)]
    log(f"websites: {len(urls)} tools, fetching {len(todo)}")
    with ThreadPoolExecutor(8) as ex:
        for i, res in enumerate(ex.map(sites.fetch_site, todo), 1):
            cache[res["url"]] = res
            if i % 25 == 0:
                write_json(cache_file, cache)
                log(f"  {i}/{len(todo)}")
    write_json(cache_file, cache)
    return cache


def summaries(site_cache: dict, limit: int, minutes: float) -> None:
    if not llm.key():
        log("summaries: no OPENROUTER_API_KEY, skipping (site uses website text instead)")
        return
    todo = []
    for p in VIDEOS.glob("*.json"):
        v = read_json(p, {})
        if v.get("mentions") and not v.get("llm") and (v.get("transcript") or gave_up(v)):
            todo.append(v)
    todo.sort(key=lambda v: v.get("upload_date", ""), reverse=True)
    log(f"summaries: {len(todo)} videos waiting, doing up to {limit} within {minutes:g} min")
    stop_at = time.monotonic() + minutes * 60
    for v in todo[:limit]:
        if time.monotonic() > stop_at:
            log(f"  time budget used; {len(todo) - todo.index(v)} left for the next run")
            return
        t0 = time.monotonic()
        try:
            res, model = llm.summarize_video(v["title"], v["mentions"], site_cache)
        except llm.RateLimited as e:
            log(f"  stop: {e}")
            return
        except Exception as e:  # noqa: BLE001
            log(f"  ✗ {v['id']} {e} ({time.monotonic() - t0:.0f}s)")
            continue
        v["llm"] = {"model": model, "at": int(time.time()), "results": res}
        write_json(vpath(v["id"]), v)
        log(f"  ✓ {v['id']} {sum(r is not None for r in res)}/{len(res)} tools via {model} ({time.monotonic() - t0:.0f}s)")
        time.sleep(4)


def main():
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="backfill uploads since YYYY-MM-DD (uses the full channel list)")
    ap.add_argument("--max-new", type=int, default=400)
    ap.add_argument("--transcripts", type=int, default=40, help="max transcripts to fetch this run")
    ap.add_argument("--transcript-gap", type=float, default=25, help="seconds between transcript requests")
    ap.add_argument("--summaries", type=int, default=25, help="max videos to summarise this run")
    ap.add_argument("--summary-minutes", type=float, default=15, help="time budget for summaries this run")
    ap.add_argument("--build-only", action="store_true")
    ap.add_argument("--no-youtube", action="store_true", help="skip discover + transcripts")
    a = ap.parse_args()
    VIDEOS.mkdir(parents=True, exist_ok=True)
    if not a.build_only:
        if not a.no_youtube:
            discover(a.since, a.max_new)
            transcripts(a.transcripts, a.transcript_gap)
        mentions()
        cache = site_meta()
        summaries(cache, a.summaries, a.summary_minutes)
    build(ROOT)


if __name__ == "__main__":
    main()
