"""Optional summaries via free OpenRouter models. Everything here may fail; callers fall back."""
import json
import os
import re
import time

import requests

API = "https://openrouter.ai/api/v1"
CATEGORIES = [
    "Image", "Video", "Audio & Music", "Voice & Speech", "3D", "Avatars & Animation",
    "LLM & Chat", "Coding", "Agents & Automation", "Robotics", "World Models & Games",
    "Research & Science", "Productivity", "Other",
]
ACCESS = ["open-source", "free", "freemium", "paid", "waitlist", "research-only", "unknown"]

# Preferred free models, tried first if they are still listed as free. Others free ones follow.
PREFERRED = [
    "deepseek/deepseek-chat-v3.1:free",
    "qwen/qwen3-235b-a22b:free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemma-3-27b-it:free",
    "mistralai/mistral-small-3.2-24b-instruct:free",
]


class RateLimited(Exception):
    pass


def key() -> str | None:
    return os.environ.get("OPENROUTER_API_KEY") or None


_models_cache: list[str] | None = None


def free_models() -> list[str]:
    global _models_cache
    if _models_cache is not None:
        return _models_cache
    try:
        data = requests.get(f"{API}/models", timeout=30).json()["data"]
    except Exception:  # noqa: BLE001
        _models_cache = PREFERRED[:]
        return _models_cache
    free = []
    for m in data:
        p = m.get("pricing") or {}
        if str(p.get("prompt")) in ("0", "0.0") and str(p.get("completion")) in ("0", "0.0") \
                and (m.get("context_length") or 0) >= 32000 and m["id"].endswith(":free"):
            free.append(m["id"])
    override = [m.strip() for m in os.environ.get("OPENROUTER_MODELS", "").split(",") if m.strip()]
    ordered = [m for m in override + PREFERRED if m in free] + [m for m in free if m not in override + PREFERRED]
    _models_cache = ordered[:8]
    return _models_cache


PROMPT = """You are indexing AI tools mentioned in a YouTube video by the channel "AI Search".
Video title: {title}

For each tool below you get: its name, link, text from its website, and the transcript of what the
YouTuber said about it. Return ONLY a JSON array with one object per tool, in the same order, with:
- "i": the tool's number
- "does": one plain sentence, what the tool/model/paper does (max 30 words)
- "said": one or two sentences on what the YouTuber said or showed about it: demo results, verdict,
  limitations, how to use it, hardware needs (max 45 words). Write it as "Shows ...", "Says ...".
- "category": one of {categories}
- "tags": 3-6 short lowercase search keywords (task, modality, e.g. "text-to-video", "lip sync")
- "access": one of {access} (open-source if weights/code are released)

Tools:
{tools}
"""


def _tool_block(i, m, site):
    parts = [f"[{i}] {m['name']} — {m['links'][0] if m['links'] else ''}"]
    if site:
        st = " ".join(x for x in [site.get("title", ""), site.get("description", ""), site.get("text", "")[:500]] if x)
        if st:
            parts.append(f"Website: {st[:800]}")
    if m.get("excerpt"):
        parts.append(f"Transcript: {m['excerpt'][:1100]}")
    return "\n".join(parts)


def _extract_json(text: str):
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end < 0:
        raise ValueError("no json array")
    return json.loads(text[start:end + 1])


def summarize_video(title: str, mentions: list[dict], sites: dict) -> tuple[list[dict], str]:
    """Return (results aligned to mentions, model used). Raises on total failure."""
    if not key():
        raise RuntimeError("no OPENROUTER_API_KEY")
    blocks = [_tool_block(i + 1, m, sites.get(m["links"][0]) if m["links"] else None) for i, m in enumerate(mentions)]
    prompt = PROMPT.format(title=title, categories=", ".join(CATEGORIES), access=", ".join(ACCESS),
                           tools="\n\n".join(blocks))
    last_err = None
    for model in free_models():
        try:
            r = requests.post(
                f"{API}/chat/completions",
                headers={"Authorization": f"Bearer {key()}", "Content-Type": "application/json",
                         "X-Title": "AI tool finder"},
                json={"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2},
                timeout=180,
            )
            if r.status_code == 429:
                body = r.text.lower()
                if "per-day" in body or "per day" in body or "free-models-per-day" in body:
                    raise RateLimited("daily free limit reached")
                last_err = f"{model}: 429"
                time.sleep(8)
                continue
            if r.status_code >= 400:
                last_err = f"{model}: HTTP {r.status_code}"
                continue
            content = r.json()["choices"][0]["message"]["content"] or ""
            arr = _extract_json(content)
            out = [None] * len(mentions)
            for obj in arr:
                try:
                    i = int(obj.get("i")) - 1
                except Exception:  # noqa: BLE001
                    continue
                if 0 <= i < len(mentions):
                    out[i] = _clean(obj)
            if sum(o is not None for o in out) >= max(1, len(mentions) // 2):
                return out, model
            last_err = f"{model}: only {sum(o is not None for o in out)}/{len(mentions)} parsed"
        except RateLimited:
            raise
        except Exception as e:  # noqa: BLE001
            last_err = f"{model}: {type(e).__name__}"
    raise RuntimeError(last_err or "no free models")


def _clean(o: dict) -> dict:
    cat = o.get("category") if o.get("category") in CATEGORIES else "Other"
    acc = o.get("access") if o.get("access") in ACCESS else "unknown"
    tags = [str(t).lower().strip()[:30] for t in (o.get("tags") or []) if str(t).strip()][:6]
    return {
        "does": str(o.get("does") or "").strip()[:300],
        "said": str(o.get("said") or "").strip()[:400],
        "category": cat,
        "tags": tags,
        "access": acc,
    }
