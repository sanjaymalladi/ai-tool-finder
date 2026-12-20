"""Optional summaries by a small LLM. Everything here may fail; callers fall back.

Two backends:
- local: an OpenAI-compatible server on this machine (llama.cpp's llama-server), when LLM_BASE_URL is set.
  This is what GitHub Actions uses: no external service, no key.
- OpenRouter free models, when OPENROUTER_API_KEY is set and LLM_BASE_URL is not.
"""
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


LOCAL = os.environ.get("LLM_BASE_URL", "").rstrip("/")  # e.g. http://127.0.0.1:8080/v1
LOCAL_MODEL = os.environ.get("LLM_MODEL", "local")
CALL_SECONDS = 120     # hard limit per OpenRouter request, including its "still processing" keep-alives
LOCAL_SECONDS = 900    # a CPU model is slow but steady; this only catches a stuck server
LOCAL_BATCH = 12       # tools per request on a CPU model: about 6 minutes, well inside LOCAL_SECONDS
MODELS_PER_VIDEO = 3   # models to try for one video before moving on


class RateLimited(Exception):
    pass


_slow: set[str] = set()  # models that timed out this run go to the back of the list


def _post(payload: dict, url: str = f"{API}/chat/completions", seconds: float = CALL_SECONDS,
          headers: dict | None = None) -> dict:
    """POST with a wall-clock deadline. requests' own timeout only counts silence between bytes,
    and OpenRouter keeps the connection busy with whitespace while a slow model thinks."""
    deadline = time.monotonic() + seconds
    if headers is None:
        headers = {"Authorization": f"Bearer {key()}", "X-Title": "AI tool finder"}
    with requests.post(
        url, headers={"Content-Type": "application/json", **headers},
        json=payload, timeout=(15, seconds), stream=True,
    ) as r:
        body = bytearray()
        for chunk in r.iter_content(8192):
            body += chunk
            if time.monotonic() > deadline:
                raise TimeoutError(f"no answer within {CALL_SECONDS}s")
        return {"status": r.status_code, "text": body.decode("utf-8", "replace")}


def key() -> str | None:
    """Truthy when summaries can run."""
    return "local" if LOCAL else (os.environ.get("OPENROUTER_API_KEY") or None)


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


def _tool_block(i, m, site, short=False):
    """short: smaller context for a CPU model (prompt reading is most of its time)."""
    web, said = (450, 700) if short else (800, 1100)
    parts = [f"[{i}] {m['name']} — {m['links'][0] if m['links'] else ''}"]
    if site:
        st = " ".join(x for x in [site.get("title", ""), site.get("description", ""), site.get("text", "")[:500]] if x)
        if st:
            parts.append(f"Website: {st[:web]}")
    if m.get("excerpt"):
        parts.append(f"Transcript: {m['excerpt'][:said]}")
    return "\n".join(parts)


SCHEMA = {  # llama-server turns this into a grammar, so a small model cannot return broken JSON
    "type": "array",
    "items": {
        "type": "object",
        "properties": {
            "i": {"type": "integer"},
            "does": {"type": "string"},
            "said": {"type": "string"},
            "category": {"type": "string", "enum": CATEGORIES},
            "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
            "access": {"type": "string", "enum": ACCESS},
        },
        "required": ["i", "does", "said", "category", "tags", "access"],
    },
}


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
    if LOCAL:
        out = []
        for start in range(0, len(mentions), LOCAL_BATCH):
            out += _local_batch(title, mentions[start:start + LOCAL_BATCH], sites)
        if sum(o is not None for o in out) >= max(1, len(mentions) // 2):
            return out, LOCAL_MODEL
        raise RuntimeError(f"local LLM: only {sum(o is not None for o in out)}/{len(mentions)} parsed")
    blocks = [_tool_block(i + 1, m, sites.get(m["links"][0]) if m["links"] else None) for i, m in enumerate(mentions)]
    prompt = PROMPT.format(title=title, categories=", ".join(CATEGORIES), access=", ".join(ACCESS),
                           tools="\n\n".join(blocks))
    last_err = None
    models = [m for m in free_models() if m not in _slow] + [m for m in free_models() if m in _slow]
    for model in models[:MODELS_PER_VIDEO]:
        try:
            r = _post({"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2,
                       "max_tokens": 6000, "reasoning": {"effort": "low", "exclude": True}})
            if r["status"] == 429:
                body = r["text"].lower()
                if "per-day" in body or "per day" in body or "free-models-per-day" in body:
                    raise RateLimited("daily free limit reached")
                last_err = f"{model}: 429"
                time.sleep(8)
                continue
            if r["status"] >= 400:
                last_err = f"{model}: HTTP {r['status']}"
                continue
            content = json.loads(r["text"])["choices"][0]["message"]["content"] or ""
            out = _align(_extract_json(content), len(mentions))
            if sum(o is not None for o in out) >= max(1, len(mentions) // 2):
                return out, model
            last_err = f"{model}: only {sum(o is not None for o in out)}/{len(mentions)} parsed"
        except RateLimited:
            raise
        except Exception as e:  # noqa: BLE001
            if isinstance(e, (TimeoutError, requests.Timeout)):
                _slow.add(model)
            last_err = f"{model}: {type(e).__name__}"
    raise RuntimeError(last_err or "no free models")


def _local_batch(title: str, mentions: list[dict], sites: dict) -> list:
    blocks = [_tool_block(i + 1, m, sites.get(m["links"][0]) if m["links"] else None, short=True)
              for i, m in enumerate(mentions)]
    prompt = PROMPT.format(title=title, categories=", ".join(CATEGORIES), access=", ".join(ACCESS),
                           tools="\n\n".join(blocks))
    r = _post({"model": LOCAL_MODEL, "messages": [{"role": "user", "content": prompt}], "temperature": 0.2,
               "max_tokens": 120 * len(mentions) + 400,
               "response_format": {"type": "json_schema", "json_schema": {"name": "tools", "schema": SCHEMA}},
               "chat_template_kwargs": {"enable_thinking": False}},
              url=f"{LOCAL}/chat/completions", seconds=LOCAL_SECONDS, headers={})
    if r["status"] >= 400:
        raise RuntimeError(f"local LLM: HTTP {r['status']} {r['text'][:200]}")
    return _align(_extract_json(json.loads(r["text"])["choices"][0]["message"]["content"] or ""), len(mentions))


def _align(arr: list, n: int) -> list:
    out = [None] * n
    for obj in arr:
        try:
            i = int(obj.get("i")) - 1
        except Exception:  # noqa: BLE001
            continue
        if 0 <= i < n:
            out[i] = _clean(obj)
    return out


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
