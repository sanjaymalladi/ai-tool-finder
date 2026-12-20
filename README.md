# AI Tool Finder

Search every AI tool shown on the [AI Search](https://www.youtube.com/@theAIsearch) YouTube channel in 2026:
what each tool does, what was said about it, and the exact moment in the video.

**Live: [ai-tool-finder-site.vercel.app](https://ai-tool-finder-site.vercel.app)**

- Search by name or by what you need ("make music from humming", "lip sync", "text to 3d").
- Filter by category, open source / free, or the last 30 days.
- Copy tool names or links, one at a time or in batches.
- AI agents can search it too, over MCP or a JSON endpoint.

## How it works

```
YouTube RSS ─▶ description links + chapters ─▶ transcripts ─▶ tool websites ─▶ free LLM summaries ─▶ index ─▶ site
```

| Stage | What it does | Code |
|---|---|---|
| Discover | New uploads from the channel RSS feed; older ones with `yt-dlp --flat-playlist` | `pipeline/update.py` |
| Mentions | Tool links from the description ("Name https://…" lines or "Sources in order of mention"), matched to chapters for timestamps | `pipeline/parse.py` |
| Transcripts | What was said about each tool, cut to its chapter | `pipeline/update.py`, `pipeline/parse.py` |
| Websites | Title, description, preview image and a short text from each tool's site (cached, retried after 7 days) | `pipeline/sites.py` |
| Summaries | A small LLM (Qwen 3.5 4B, run locally with llama.cpp) writes *what it does*, *what was said*, category, tags and access (open source, free, paid…) | `pipeline/llm.py` |
| Build | Merges the same tool across videos, writes `site/data/tools.json` and the search vectors | `pipeline/build.py`, `pipeline/embed.mjs` |

Each stage only does missing work, so the pipeline can be stopped and re-run at any time.

### Where transcripts are used

1. **Quote on each tool**: what was said in its chapter, with a link to that moment.
2. **Summaries**: the LLM reads the quote plus the website text.
3. **Search**: the quote is in the keyword index, and its start is in the meaning search.
4. **Fallback**: with no LLM summary yet, the description and category come from the start of the quote.

A video without a transcript still appears, with its links, website info and a description-based summary.

## Getting transcripts

YouTube rate-limits transcript requests and blocks datacenter IPs (GitHub Actions, Vercel, AWS…) almost entirely.
These are the methods we use and tested. On GitHub Actions the pipeline uses Invidious only; on a home machine it
tries direct, then Invidious, then yt-dlp.

| Method | Free | Works from | Status | Notes |
|---|---|---|---|---|
| `youtube-transcript-api`, direct | Yes | Home IP | **In use** (home runs) | First try. A home IP gets blocked (429 / `IpBlocked`) after roughly 20 videos in a row, for hours. |
| `yt-dlp` subtitles (`--sub-langs en-orig,en`, json3) | Yes | Home IP | **In use** (home runs, last resort) | Blocked by the same rate limit as above. |
| Public **Invidious** server, `/api/v1/captions/` + video id | Yes | Anywhere | **In use** (GitHub Actions) | The Invidious server fetches from YouTube, so our IP does not matter. Matched our stored transcripts 100% (2 videos, 1,350 lines). Servers come from `api.invidious.io` plus one known-good server (`pipeline/invidious.py`). Kept to 10 transcripts a run: these are volunteer servers. |
| Free public proxies, rotated | Yes | Anywhere | Tested, optional | About 1 in 100 proxies works (2 of 3 test videos fetched from 300 proxies in 2.5 min). Lists go stale quickly. TLS is still verified. |
| `yt-dlp` + PO token (`bgutil-ytdlp-pot-provider`, `player_client=web`) | Yes | Home IP | Tested, **not used** | The token is generated, but subtitles still return 429: the block is on the IP, not the token. |
| Piped servers | Yes | — | Tested, **not used** | All 15 public servers were dead or blocked by YouTube's bot check. |
| Rotating residential proxies | No (paid) | Anywhere | Not used | The only reliable fix at volume. |
| Cookies / signed-in session | Yes | — | **Avoid** | Can get the Google account banned. |

The pipeline throttles itself: a gap between requests (`--transcript-gap`, default 25 s), and after 3 blocked
videos in a row it leaves the rest for the next run. It gives up on a video after 6 "no transcript" answers or
30 runs where no source could answer (about 10 days).

All of these use YouTube's unofficial endpoints, which YouTube's terms do not allow; no account is involved.

## For AI agents

The site has two Vercel functions (free plan), reading the same `site/data/tools.json` as the page.

**MCP server** at `https://ai-tool-finder-site.vercel.app/api/mcp` (Streamable HTTP, stateless). Add it to Claude Code:

```
claude mcp add --transport http ai-tool-finder https://ai-tool-finder-site.vercel.app/api/mcp
```

| Tool | What it returns |
|---|---|
| `search_tools(query, category?, access?, since_days?, limit?)` | Matching tools: link, one-line description, access, tags, videos with timestamped YouTube links. Empty query lists the newest tools. |
| `get_tool(id)` | One tool by id or name, with all links, website text and the full quote from each video. |
| `get_overview()` | Tool and video counts, date range, last update, categories with counts. |

**JSON search**, no key needed:

```
https://ai-tool-finder-site.vercel.app/api/search?q=lip+sync&limit=10
https://ai-tool-finder-site.vercel.app/api/search?q=video&access=open-source&since_days=30
https://ai-tool-finder-site.vercel.app/api/search?q=                 # newest tools
https://ai-tool-finder-site.vercel.app/api/search?id=123             # one tool, full quotes
https://ai-tool-finder-site.vercel.app/api/search?overview=1         # counts and categories
```

`access` is one of `open-source`, `free`, `freemium`, `paid`, `waitlist`, `research-only`, `unknown`;
`free` also returns freemium and open-source tools. `site/llms.txt` describes all of this for agents that read it.

The agent endpoints use keyword search only (typo tolerant). The meaning search model (about 30 MB) runs in the
browser page, so agents should retry with other words when results are thin.

## Run it

Needs [uv](https://docs.astral.sh/uv/) and Node 20+.

```
cd pipeline && npm install && cd ..              # once, for the search embeddings
uv run pipeline/update.py                        # new videos from RSS
uv run pipeline/update.py --since 2026-01-01     # backfill everything since a date
uv run pipeline/update.py --build-only           # only rebuild site/data
```

| Flag | Default | Meaning |
|---|---|---|
| `--since DATE` | — | Backfill videos uploaded since this date |
| `--max-new N` | 400 | Max new videos per run |
| `--transcripts N` | 40 | Max transcripts to fetch this run |
| `--transcript-gap S` | 25 | Seconds between transcript requests |
| `--summaries N` | 25 | Max videos to summarise this run |
| `--summary-minutes M` | 15 | Time budget for summaries this run; the rest wait for the next run |
| `--no-youtube` | off | Skip discover and transcripts |
| `--build-only` | off | Only rebuild `site/data` |

### Summaries

Summaries need no external service. `pipeline/llm.py` talks to any OpenAI-compatible server set in `LLM_BASE_URL`;
GitHub Actions runs [llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server` with
[Qwen 3.5 4B (Q4_K_M, 3 GB)](https://huggingface.co/ggml-org/Qwen3.5-4B-GGUF) on the runner itself. The server is
given a JSON schema, so the model always returns valid JSON, and big videos are sent 12 tools at a time.

Benchmarked on a GitHub runner (4 CPUs, Dec 2026):

| Model | 2 tools | 5 tools | 21 tools | Notes |
|---|---|---|---|---|
| Qwen 3.5 4B (used) | 45 s | 1 min 51 s | 9 min 37 s | Close to the earlier cloud-model summaries |
| Gemma 4 E2B | 21 s | 52 s | 4 min 5 s | Twice as fast, but mixed up tools and copied the transcript |

To run summaries on your own machine, start a llama.cpp server and point the pipeline at it:

```
llama-server -m Qwen3.5-4B-Q4_K_M.gguf -c 16384 --jinja --port 8080
LLM_BASE_URL=http://127.0.0.1:8080/v1 uv run pipeline/update.py
```

Fallback: without `LLM_BASE_URL`, the pipeline uses free OpenRouter models if `OPENROUTER_API_KEY` is set
(in `.env`, which is in `.gitignore`). OpenRouter's free models were slow and unreliable in Dec 2026 (4 to 14
minutes a video, some never answered), so each call is capped at 2 minutes. Without either, descriptions and
categories come from the transcript and the tool's website.

Vercel needs no environment variables.

To preview the site: `cd site && python3 -m http.server`, then open http://localhost:8000.

## Deploy

- **Vercel** ([ai-tool-finder-site.vercel.app](https://ai-tool-finder-site.vercel.app)): project imported from this repo with root directory `site`, framework
  "Other", no build command and no environment variables. Every push to `main` redeploys. `site/api/` becomes
  the agent functions; everything else is served as static files.
- **Updates**: the GitHub Actions workflow [`update.yml`](.github/workflows/update.yml) runs the pipeline and
  pushes any changes to `main`, which redeploys the site. No laptop needed.
  - **Schedule** (UTC): 04:25, 09:25 and 17:25 daily. The channel uploads between 02:00 and 04:00 UTC (108 of 111
    videos in 2026 at 03:xx), every 1 to 7 days, most often on Sundays. The first run picks up the new video; the
    later ones catch auto-captions that appear late and work through the transcript and summary backlog.
  - **New videos** come from the RSS feed, which has the title, upload time and full description. Chapters are
    read from the description's timestamps, the way YouTube makes them, and the video length comes from Invidious.
    yt-dlp is not used on GitHub (YouTube blocks it there).
  - **Run it by hand**: Actions tab → "Update tools" → Run workflow, or `gh workflow run update.yml`.
  - **Summaries** run on the runner with the local model (see above); the model download is cached between runs.
  - **Time limits**: summaries get 25 minutes a run, the pipeline step 50, the job 75. The commit step runs even
    if the pipeline step fails, so finished work is never lost.
  - **Secrets**: none needed.
- **Laptop (optional)**: `run.bat` runs the same pipeline on Windows and logs to `data/run.log`. Its scheduled task
  ("AI Tool Finder update") is disabled; pull first if you run it by hand, so it does not clash with GitHub.

## Files

```
pipeline/          update.py (stages + CLI), parse.py, sites.py, invidious.py, llm.py, build.py, embed.mjs
site/              index.html, app.js, styles.css, vendor/minisearch.js, llms.txt
site/api/          mcp.js, search.js, _search.js (shared search)
site/data/         tools.json, vectors.bin (built, committed so the site can deploy)
data/videos/       one JSON per video: description, chapters, full transcript, tool mentions, summaries
data/cache/        website info and embeddings (committed); the model download and run.log stay local
.github/workflows/ update.yml, the scheduled update
run.bat            Windows runner for a manual update on the laptop
```
