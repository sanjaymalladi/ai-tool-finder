// Shared search for /api/search and /api/mcp (Vercel functions; files starting with _ are not routes).
// Same index and ranking as the page's keyword search; the meaning model stays in the browser.
import { readFileSync } from "node:fs";
import MiniSearch from "../vendor/minisearch.js";

const STOP = new Set(("a an and are as at be by can do for from get how i in into is it me my of on or so that the this to " +
  "with without want need tool tools ai app model new make makes making use using way thing something some any your").split(" "));
const FREE = new Set(["free", "freemium", "open-source"]);
export const ACCESS = ["open-source", "free", "freemium", "paid", "waitlist", "research-only", "unknown"];

let db = null;
function load() {
  if (db) return db;
  const data = JSON.parse(readFileSync(new URL("../data/tools.json", import.meta.url), "utf8"));
  const tools = data.tools;
  for (const t of tools) t._date = t.m.map((m) => data.videos[m.v]?.d || "").sort().at(-1) || "";
  const mini = new MiniSearch({
    idField: "id",
    fields: ["name", "tags", "does", "said", "sd", "st", "x", "cat", "dom", "acc"],
    extractField: (doc, f) => f === "tags" ? doc.tags.join(" ")
      : f === "said" ? doc.m.map((m) => m.s).join(" ")
      : f === "x" ? doc.m.map((m) => m.x).join(" ")
      : f === "acc" ? (doc.acc || "").replace("-", " ")
      : doc[f] ?? "",
    processTerm: (term) => { const t = term.toLowerCase(); return STOP.has(t) ? null : t; },
    searchOptions: {
      boost: { name: 5, tags: 3, does: 2, cat: 1.5, said: 1.5, sd: 1, st: 1, x: 0.6, dom: 1, acc: 2 },
      fuzzy: (term) => (term.length > 4 ? 0.2 : false),
      prefix: (term) => term.length > 2,
      combineWith: "OR",
    },
  });
  mini.addAll(tools);
  db = { tools, videos: data.videos, built: data.built, mini };
  return db;
}

const clip = (s, n) => (!s || s.length <= n ? s || "" : s.slice(0, n).replace(/\s+\S*$/, "") + "…");
const fmtTime = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

function shape(t, full, site) {
  const { videos } = load();
  const out = {
    id: t.id,
    name: t.name,
    url: t.url,
    what_it_does: t.does || t.sd || "",
    category: t.cat,
    access: t.acc || "unknown",
    tags: t.tags,
    last_shown: t._date,
    page: site ? `${site}/?q=${encodeURIComponent(t.name)}` : undefined,
    videos: t.m.map((m) => ({
      title: videos[m.v]?.t || "",
      date: videos[m.v]?.d || "",
      at: m.t != null ? fmtTime(m.t) : null,
      watch: `https://www.youtube.com/watch?v=${m.v}${m.t ? `&t=${m.t}s` : ""}`,
      what_he_said: m.s || undefined,
      quote: full ? m.x || undefined : clip(m.x, 280) || undefined,
    })),
  };
  if (full) {
    out.other_links = t.links.filter((l) => l !== t.url);
    out.website_title = t.st || undefined;
    out.website_description = t.sd || undefined;
  }
  return out;
}

function filters({ category, access, since_days }) {
  const cat = category ? String(category).toLowerCase() : "";
  const acc = access ? String(access).toLowerCase() : "";
  const since = since_days ? new Date(Date.now() - Number(since_days) * 864e5).toISOString().slice(0, 10) : "";
  return (t) => (!cat || t.cat.toLowerCase() === cat)
    && (!acc || (acc === "free" ? FREE.has(t.acc) : t.acc === acc))
    && (!since || t._date >= since);
}

// query optional: without one, newest tools first.
export function search({ query = "", category, access, since_days, limit = 10, site } = {}) {
  const { tools, mini } = load();
  const n = Math.max(1, Math.min(50, Number(limit) || 10));
  const keep = filters({ category, access, since_days });
  let list;
  const q = String(query || "").trim();
  if (q) {
    const hits = mini.search(q);
    const best = hits[0]?.score || 0;
    list = hits.filter((r) => r.score >= best * 0.15).map((r) => tools[r.id]);
  } else {
    list = [...tools].sort((a, b) => b._date.localeCompare(a._date));
  }
  list = list.filter(keep);
  return { query: q, total_matches: list.length, results: list.slice(0, n).map((t) => shape(t, false, site)) };
}

export function getTool(idOrName, site) {
  const { tools } = load();
  const key = String(idOrName ?? "").trim();
  if (/^\d+$/.test(key) && tools[Number(key)]) return shape(tools[Number(key)], true, site);
  const low = key.toLowerCase();
  const t = tools.find((x) => x.name.toLowerCase() === low) || tools.find((x) => x.name.toLowerCase().includes(low));
  return t ? shape(t, true, site) : null;
}

export function overview() {
  const { tools, videos, built } = load();
  const cats = {};
  for (const t of tools) cats[t.cat] = (cats[t.cat] || 0) + 1;
  const dates = Object.values(videos).map((v) => v.d).sort();
  return {
    tools: tools.length,
    videos: Object.keys(videos).length,
    videos_from: dates[0],
    videos_to: dates.at(-1),
    index_built: new Date(built * 1000).toISOString(),
    categories: Object.entries(cats).sort((a, b) => b[1] - a[1]).map(([name, count]) => ({ name, count })),
    access_values: ACCESS,
  };
}

export const siteOf = (req) => {
  const host = req.headers["x-forwarded-host"] || req.headers.host;
  return host ? `${/^(localhost|127\.0\.0\.1)/.test(host) ? "http" : "https"}://${host}` : "";
};
