// GET /api/search?q=lip+sync&category=Video&access=free&since_days=30&limit=10
// GET /api/search?id=123        one tool with full quotes
// GET /api/search?overview=1    counts and categories
import { search, getTool, overview, siteOf } from "./_search.js";

export default function handler(req, res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Cache-Control", "public, max-age=300");
  const p = new URL(req.url, "http://x").searchParams;
  try {
    if (p.has("overview")) return res.status(200).json(overview());
    if (p.has("id") || p.has("name")) {
      const t = getTool(p.get("id") ?? p.get("name"), siteOf(req));
      return t ? res.status(200).json(t) : res.status(404).json({ error: "No tool with that id or name." });
    }
    return res.status(200).json(search({
      query: p.get("q") || "",
      category: p.get("category"),
      access: p.get("access"),
      since_days: p.get("since_days"),
      limit: p.get("limit"),
      site: siteOf(req),
    }));
  } catch (e) {
    return res.status(500).json({ error: String(e?.message || e) });
  }
}
