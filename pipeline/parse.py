"""Turn a video description + chapters + transcript into a list of tool mentions."""
import re

FOOTER = re.compile(
    r"^(see my x|newsletter|find ai tools|support:|here'?s my equipment|follow me|"
    r"subscribe|my equipment|lenovo|dell|gpu:|mic:|audio interface)",
    re.I,
)
TOOL_LINE = re.compile(r"^\s*[-•*]?\s*(.+?)\s*[:\-–—]?\s+(https?://\S+)\s*$")
BARE_URL = re.compile(r"^\s*(https?://\S+)\s*$")
SKIP_NAME = re.compile(r"sponsor|thanks to|use code|my code|discount|affiliate", re.I)
SKIP_HOST = re.compile(r"(amzn\.to|ko-fi\.com|substack\.com|ai-search\.io|x\.com/aisearchio|nvda\.ws)", re.I)


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.lower())


def tokens(s: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9.]+", s.lower()) if len(t) > 1}


def parse_tools(description: str) -> list[dict]:
    """Return [{name, links[]}] from the 'Name https://url' block of a description."""
    tools: dict[str, dict] = {}
    order: list[str] = []
    last = None
    for line in description.splitlines():
        if FOOTER.match(line.strip()):
            break
        m = TOOL_LINE.match(line)
        if m:
            name, url = m.group(1).strip(" :-–—"), m.group(2).rstrip(").,")
            if not name or len(name) > 90 or SKIP_NAME.search(name) or SKIP_HOST.search(url):
                last = None
                continue
            if "http" in name:  # line with several urls, keep the first as name-less
                continue
            key = norm(name)
            if not key:
                continue
            if key not in tools:
                tools[key] = {"name": name, "links": []}
                order.append(key)
            if url not in tools[key]["links"]:
                tools[key]["links"].append(url)
            last = key
            continue
        b = BARE_URL.match(line)
        if b and last and not SKIP_HOST.search(b.group(1)):
            # continuation line: extra link for the previous tool
            tools[last]["links"].append(b.group(1).rstrip(").,"))
            continue
        if line.strip():
            last = None
    return [tools[k] for k in order]


URL_NOISE = {"https", "http", "www", "github", "io", "com", "org", "ai", "net", "blog", "blogs", "html", "page", "home",
             "project", "projects", "index", "en", "news", "p", "abs", "pdf", "research", "models", "model", "the"}
SKIP_CHAPTER = re.compile(r"\b(intro|outro|sponsor|conclusion|summary|thanks)\b", re.I)


def url_words(url: str) -> list[str]:
    words = [w for w in re.split(r"[^a-z0-9]+", url.lower()) if w and w not in URL_NOISE and not w.isdigit()]
    return words


def name_from_url(url: str) -> str:
    """Readable name from a link: the last meaningful path part (repo, project page, model)."""
    from urllib.parse import urlparse
    u = urlparse(url)
    parts = [x for x in u.path.split("/") if x and x.lower() not in URL_NOISE and not re.fullmatch(r"[\d.v]+|index\.html?", x.lower())]
    raw = parts[-1] if parts else (u.hostname or "").split(".")[0]
    if len(parts) >= 2 and u.hostname and "github.com" in u.hostname:
        raw = parts[1]
    raw = re.sub(r"\.(html?|pdf)$", "", raw)
    if not parts and u.hostname and u.hostname.endswith("github.io"):
        raw = u.hostname.split(".")[0]
    return re.sub(r"[-_]+", " ", raw).strip()


def similarity(url: str, title: str) -> float:
    from difflib import SequenceMatcher
    t = norm(title)
    if len(t) < 3:
        return 0.0
    u = "".join(url_words(url))
    if t in u:
        return 1.0
    ws = [w for w in url_words(url) if len(w) >= 4]
    if any(w in t for w in ws):
        return 0.8
    m = SequenceMatcher(None, t, u).find_longest_match(0, len(t), 0, len(u))
    return m.size / len(t)


def parse_sources(description: str, chapters: list[dict]) -> list[dict]:
    """'Sources in order of mention:' followed by bare links; names come from the matching chapter."""
    lines = description.splitlines()
    start = next((i for i, l in enumerate(lines) if re.match(r"\s*sources?\b.*:\s*$", l, re.I)), None)
    urls = []
    if start is not None:
        for l in lines[start + 1:]:
            b = BARE_URL.match(l)
            if b:
                urls.append(b.group(1).rstrip(").,"))
            elif l.strip():
                break
    else:  # a short research video: only bare links, no names
        for l in lines:
            if FOOTER.match(l.strip()):
                break
            b = BARE_URL.match(l)
            if b and not SKIP_HOST.search(b.group(1)):
                urls.append(b.group(1).rstrip(").,"))
        if len(urls) > 3:
            return []
    urls = [u for u in urls if not SKIP_HOST.search(u)]
    chs = [c for c in chapters if not SKIP_CHAPTER.search(c["title"])]
    out, ptr = [], 0
    for u in urls:
        window = chs[ptr:ptr + 5]
        scores = [similarity(u, c["title"]) for c in window]
        best = max(range(len(window)), key=lambda i: scores[i], default=None)
        if best is not None and scores[best] >= 0.6:
            c = window[best]
            out.append({"name": c["title"].strip(), "links": [u], "chapter": c})
            ptr += best + 1
            continue
        rest = chs[ptr:]
        far = [(similarity(u, c["title"]), i) for i, c in enumerate(rest)]
        sc, i = max(far, default=(0, 0))
        if sc >= 0.8:  # a run of chapters without links (news, sponsors) pushed it past the window
            out.append({"name": rest[i]["title"].strip(), "links": [u], "chapter": rest[i]})
            ptr += i + 1
        else:
            out.append({"name": name_from_url(u) or u, "links": [u], "chapter": None})
    return out


def match_chapter(name: str, chapters: list[dict]) -> dict | None:
    if not chapters:
        return None
    n = norm(name)
    for c in chapters:
        if norm(c["title"]) == n:
            return c
    for c in chapters:
        cn = norm(c["title"])
        if cn and (cn in n or n in cn) and min(len(cn), len(n)) >= 4:
            return c
    best, score = None, 0.0
    tn = tokens(name)
    for c in chapters:
        tc = tokens(c["title"])
        if not tn or not tc:
            continue
        j = len(tn & tc) / len(tn | tc)
        if j > score:
            best, score = c, j
    return best if score >= 0.5 else None


def transcript_slice(segments: list[list], start: float, end: float, limit: int = 2400) -> str:
    out = []
    size = 0
    for s, text in segments:
        if s < start:
            continue
        if s >= end:
            break
        out.append(text)
        size += len(text) + 1
        if size > limit:
            break
    return trim_start(clean(" ".join(out)))


def trim_start(t: str) -> str:
    """Chapter starts often catch the end of the previous sentence ("description below. Also...")."""
    m = re.match(r"^(.{0,80}?[.!?])\s+(?=[A-Z])", t)
    if m and len(m.group(1).split()) <= 6 and (t[:1].islower() or len(m.group(1).split()) <= 3):
        return t[m.end():]
    if t[:1].islower():
        c = re.match(r"^(\S+\s){0,2}\S+,\s+(?=[A-Z])", t)  # "week, Google drops ..."
        if c:
            return t[c.end():]
        return t[:1].upper() + t[1:]
    return t


def find_in_transcript(name: str, segments: list[list]) -> float | None:
    """Best-effort: first time the tool's most distinctive word is spoken."""
    words = sorted((w for w in re.split(r"[^A-Za-z0-9]+", name) if len(w) >= 4), key=len, reverse=True)
    for w in words[:2]:
        wl = w.lower()
        for s, text in segments:
            if wl in text.lower():
                return max(0.0, s - 3)
    return None


def clean(t: str) -> str:
    t = re.sub(r"\[(music|applause|laughter)\]", " ", t, flags=re.I)
    t = t.replace("\n", " ")
    return re.sub(r"\s+", " ", t).strip()


def build_mentions(video: dict) -> list[dict]:
    chapters = video.get("chapters") or []
    segments = video.get("transcript") or []
    duration = video.get("duration") or 0
    mentions = []
    tools = parse_tools(video.get("description", ""))
    if not tools:
        tools = parse_sources(video.get("description", ""), chapters)
        if len(tools) == 1 and tools[0]["chapter"] is None:
            # one paper or post explained across the whole video: name it after the video
            tools[0]["name"] = re.sub(r"\s*[:|]\s*AI NEWS$", "", video.get("title", "")).strip() or tools[0]["name"]
            tools[0]["whole_video"] = True
    if not tools and video.get("title"):
        # a review of one model with no links: index the video itself
        tools = [{"name": re.sub(r"\s*[:|]\s*AI NEWS$", "", video["title"]).strip(), "links": [], "chapter": None, "whole_video": True}]
    for t in tools:
        ch = t["chapter"] if "chapter" in t else match_chapter(t["name"], chapters)
        if ch is None and "chapter" in t:
            ch = match_chapter(t["name"], chapters)
        start = end = None
        if t.get("whole_video"):
            start, end = 0, duration or None
        elif ch:
            start, end = ch["start_time"], ch["end_time"]
        elif segments:
            start = find_in_transcript(t["name"], segments)
            if start is not None:
                end = min(start + 75, duration or start + 75)
        excerpt = transcript_slice(segments, start, end) if (segments and start is not None) else ""
        mentions.append({
            "name": t["name"],
            "links": t["links"],
            "start": int(start) if start is not None else None,
            "end": int(end) if end is not None else None,
            "chapter_matched": bool(ch),
            "excerpt": excerpt,
        })
    return mentions
