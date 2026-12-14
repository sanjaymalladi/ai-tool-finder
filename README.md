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
| Summaries | A free OpenRouter model writes *what it does*, *what was said*, category, tags and access (open source, free, paid…) | `pipeline/llm.py` |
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
These are the methods we use and tested, in the order the pipeline should try them:

| Method | Free | Works from | Status | Notes |
|---|---|---|---|---|
| `youtube-transcript-api`, direct | Yes | Home IP | **In use** | First try. A home IP gets blocked (429 / `IpBlocked`) after roughly 20 videos in a row, for hours. |
| `yt-dlp` subtitles (`--sub-langs en-orig,en`, json3) | Yes | Home IP | **In use** (fallback) | Blocked by the same rate limit as above. |
| Public **Invidious** server, `/api/v1/captions/` + video id | Yes | Anywhere | Tested, planned for GitHub Actions | The Invidious server fetches from YouTube, so our IP does not matter. Matched our stored transcripts 100% (2 videos, 1,350 lines). Pick live servers from `api.invidious.io` (only one had captions working when tested). Keep volume low: these are volunteer servers. |
| Free public proxies, rotated | Yes | Anywhere | Tested, optional | About 1 in 100 proxies works (2 of 3 test videos fetched from 300 proxies in 2.5 min). Lists go stale quickly. TLS is still verified. |
| `yt-dlp` + PO token (`bgutil-ytdlp-pot-provider`, `player_client=web`) | Yes | Home IP | Tested, **not used** | The token is generated, but subtitles still return 429: the block is on the IP, not the token. |
| Piped servers | Yes | — | Tested, **not used** | All 15 public servers were dead or blocked by YouTube's bot check. |
| Rotating residential proxies | No (paid) | Anywhere | Not used | The only reliable fix at volume. |
| Cookies / signed-in session | Yes | — | **Avoid** | Can get the Google account banned. |

The pipeline throttles itself: a gap between requests (`--transcript-gap`, default 25 s), and it stops at the first
block and leaves the rest for the next run. It gives up on a video after 6 failed tries.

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
| `--summaries N` | 25 | Max videos to summarise this run (the free OpenRouter tier allows about 50 requests a day) |
| `--no-youtube` | off | Skip discover and transcripts |
| `--build-only` | off | Only rebuild `site/data` |

### OpenRouter key (optional)

Summaries use free OpenRouter models. Get a key at [openrouter.ai/keys](https://openrouter.ai/keys), then:

- **Locally**: create a `.env` file in the project root with one line, `OPENROUTER_API_KEY=` followed by the key.
  `.env` is in `.gitignore` and never committed.
- **GitHub Actions**: the same key is stored as the repository secret `OPENROUTER_API_KEY`
  (set with `gh secret set OPENROUTER_API_KEY`, which reads it without printing).

Vercel needs no environment variables.

Without the key, descriptions and categories come from the transcript and the tool's website. With it, a free model
is picked at run time from OpenRouter's `:free` list; if the daily limit is hit, summaries wait for the next run.

To preview the site: `cd site && python3 -m http.server`, then open http://localhost:8000.

## Deploy

- **Vercel** ([ai-tool-finder-site.vercel.app](https://ai-tool-finder-site.vercel.app)): project imported from this repo with root directory `site`, framework
  "Other", no build command and no environment variables. Every push to `main` redeploys. `site/api/` becomes
  the agent functions; everything else is served as static files.
- **Updates**: on the Windows laptop, `run.bat` runs the pipeline and logs to `data/run.log`, and a scheduled task
  ("AI Tool Finder update") runs it hourly. It rebuilds `site/data` locally; the live site changes when that is
  pushed to `main`. Next step: a GitHub Actions job that does the whole update and push without the laptop,
  using Invidious for transcripts.

## Files

```
pipeline/          update.py (stages + CLI), parse.py, sites.py, llm.py, build.py, embed.mjs
site/              index.html, app.js, styles.css, vendor/minisearch.js, llms.txt
site/api/          mcp.js, search.js, _search.js (shared search)
site/data/         tools.json, vectors.bin (built, committed so the site can deploy)
data/              videos/ (one JSON per video, with the full transcript), cache/, run.log (local only, not committed)
run.bat            Windows runner for the scheduled task
```
