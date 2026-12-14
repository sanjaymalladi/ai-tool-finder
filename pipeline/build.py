"""Merge stored videos into the files the static site loads: site/data/tools.json (+ vectors.bin)."""
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

from parse import norm
from sites import domain

GUESS = [  # used only when no LLM category exists
    ("Video", r"\bvideo|text-to-video|i2v|t2v|film|motion"),
    ("Audio & Music", r"\bmusic|song|audio|sound"),
    ("Voice & Speech", r"\bvoice|speech|tts|transcri|asr|dubbing"),
    ("3D", r"\b3d\b|mesh|gaussian|nerf|point cloud|reconstruct"),
    ("Avatars & Animation", r"avatar|talking head|lip ?sync|animat|mocap|character"),
    ("Robotics", r"robot|humanoid|unitree"),
    ("World Models & Games", r"world model|game"),
    ("Coding", r"\bcod(e|ing)|developer|ide\b|programming"),
    ("Agents & Automation", r"\bagent|automation|browser use|computer use"),
    ("Image", r"\bimage|photo|picture|diffusion|text-to-image|edit"),
    ("Research & Science", r"math|protein|science|biology|physics|theorem|proof"),
    ("LLM & Chat", r"\bllm|language model|chat|reasoning|gpt|qwen|llama|deepseek|gemini|claude"),
]


def guess_category(text: str) -> str:
    t = text.lower()
    for cat, rx in GUESS:
        if re.search(rx, t):
            return cat
    return "Other"


def spoken_intro(excerpt: str) -> str:
    """First sentences of what he says about the tool, usually a clear plain description."""
    sents = [x.strip() for x in re.split(r"(?<=[.!?])\s+", excerpt) if x.strip()]
    out = ""
    for x in sents[:4]:
        if len(out) + len(x) > 260:
            break
        out = (out + " " + x).strip()
    return out or short(excerpt, 220)


def canon(url: str) -> str:
    try:
        u = urlparse(url)
        return (u.hostname or "").removeprefix("www.") + u.path.rstrip("/").lower()
    except Exception:  # noqa: BLE001
        return url


def short(text: str, n: int) -> str:
    if len(text) <= n:
        return text
    cut = text[:n].rsplit(" ", 1)[0]
    return cut + "…"


def build(root: Path) -> None:
    videos = []
    for p in sorted((root / "data" / "videos").glob("*.json")):
        videos.append(json.loads(p.read_text(encoding="utf-8")))
    videos.sort(key=lambda v: v.get("upload_date", ""), reverse=True)
    site_cache = json.loads((root / "data" / "cache" / "sites.json").read_text(encoding="utf-8")) \
        if (root / "data" / "cache" / "sites.json").exists() else {}

    groups: list[dict] = []
    by_key: dict[str, int] = {}
    out_videos = {}
    for v in videos:
        d = v.get("upload_date", "")
        out_videos[v["id"]] = {
            "t": v["title"],
            "d": f"{d[:4]}-{d[4:6]}-{d[6:]}" if len(d) == 8 else "",
            "tr": bool(v.get("transcript")),
            "du": v.get("duration") or 0,
        }
        llm_res = (v.get("llm") or {}).get("results") or []
        for i, m in enumerate(v.get("mentions") or []):
            link = m["links"][0] if m["links"] else ""
            keys = [k for k in ("u:" + canon(link) if link else "", "n:" + norm(m["name"])) if k and len(k) > 4]
            gi = next((by_key[k] for k in keys if k in by_key), None)
            if gi is not None and any(x["v"] == v["id"] for x in groups[gi]["m"]):
                gi = None  # two different tools in one video sharing a link: keep both
            s = site_cache.get(link) or {}
            ai = llm_res[i] if i < len(llm_res) and llm_res[i] else {}
            mention = {"v": v["id"], "t": m["start"], "e": m["end"], "x": short(m.get("excerpt", ""), 700), "s": ai.get("said", "")}
            if gi is None:
                gi = len(groups)
                groups.append({
                    "name": m["name"], "url": link, "links": m["links"],
                    "dom": domain(link),
                    "img": s.get("image", "") if s.get("ok") else "",
                    "st": s.get("title", "") if s.get("ok") else "",
                    "sd": short(s.get("description", "") if s.get("ok") else "", 300),
                    "stx": s.get("text", "")[:400] if s.get("ok") else "",
                    "does": ai.get("does", ""),
                    "cat": ai.get("category", ""),
                    "tags": ai.get("tags", []),
                    "acc": ai.get("access", ""),
                    "m": [mention],
                })
            else:
                g = groups[gi]
                g["m"].append(mention)
                for l in m["links"]:
                    if l not in g["links"]:
                        g["links"].append(l)
                if not g["does"] and ai.get("does"):  # fill from older mention if newest lacks it
                    g.update(does=ai["does"], cat=ai.get("category", ""), tags=ai.get("tags", []), acc=ai.get("access", ""))
            for k in keys:
                by_key.setdefault(k, gi)

    tools = []
    for i, g in enumerate(groups):
        spoken = spoken_intro(g["m"][0]["x"])
        if not g["cat"]:
            g["cat"] = guess_category(spoken) if guess_category(spoken) != "Other" \
                else guess_category(" ".join([g["name"], g["sd"], g["stx"]]))
        if not g["does"]:
            g["does"] = spoken or g["sd"] or short(g["stx"], 220)
        g["id"] = i
        g.pop("stx")
        tools.append(g)

    data = root / "site" / "data"
    data.mkdir(parents=True, exist_ok=True)
    payload = {"built": int(time.time()), "videos": out_videos, "tools": tools}
    (data / "tools.json").write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")

    # text used for semantic search, one line per tool, same order as tools
    lines = []
    for g in tools:
        said = " ".join(m["s"] for m in g["m"] if m["s"])
        ex = g["m"][0]["x"][:300]
        lines.append(" ".join(x for x in [g["name"] + ".", g["does"], said, ", ".join(g["tags"]), g["cat"], ex] if x))
    (root / "data" / "embed_input.json").write_text(json.dumps(lines, ensure_ascii=False), encoding="utf-8")
    print(f"build: {len(tools)} tools from {len(videos)} videos -> site/data/tools.json", flush=True)

    node = shutil.which("node")
    script = root / "pipeline" / "embed.mjs"
    if node and (root / "pipeline" / "node_modules").exists():
        r = subprocess.run([node, str(script)], cwd=root / "pipeline")
        if r.returncode != 0:
            print("build: embeddings failed; site falls back to keyword search", flush=True)
    else:
        print("build: node deps missing (cd pipeline && npm install); skipping embeddings", flush=True)
