// MCP server (Streamable HTTP, stateless, JSON responses) at /api/mcp
// Add to Claude Code:  claude mcp add --transport http ai-tool-finder https://ai-tool-finder-site.vercel.app/api/mcp
import { search, getTool, overview, ACCESS, siteOf } from "./_search.js";

const PROTOCOLS = ["2025-06-18", "2025-03-26", "2024-11-05"];
const INFO = { name: "ai-tool-finder", version: "1.0.0" };

const TOOLS = [
  {
    name: "search_tools",
    title: "Search AI tools",
    description:
      "Search every AI tool shown on the AI Search YouTube channel (@theAIsearch), 2026 videos. " +
      "Matches tool names, what the tool does, tags, and what was said in the video. Keyword search with " +
      "typo tolerance: use short concrete words (e.g. 'lip sync', 'text to 3d', 'music from humming'), " +
      "and try synonyms if results are thin. Leave query empty to list the newest tools. " +
      "Each result has the tool's link, a one-line description, access (open-source/free/paid...), and the " +
      "video(s) with a timestamped YouTube link.",
    inputSchema: {
      type: "object",
      properties: {
        query: { type: "string", description: "What to look for. Empty = newest tools." },
        category: { type: "string", description: "Exact category name; see get_overview for the list." },
        access: { type: "string", enum: ACCESS, description: "'free' also includes freemium and open-source." },
        since_days: { type: "integer", minimum: 1, description: "Only tools shown in the last N days." },
        limit: { type: "integer", minimum: 1, maximum: 50, default: 10 },
      },
    },
    annotations: { readOnlyHint: true, openWorldHint: false },
  },
  {
    name: "get_tool",
    title: "Get one AI tool",
    description: "Full details for one tool: all links, website text, and the full quote of what was said in each video. " +
      "Pass the id from search_tools, or a tool name.",
    inputSchema: {
      type: "object",
      properties: { id: { type: "string", description: "Tool id (number) or name." } },
      required: ["id"],
    },
    annotations: { readOnlyHint: true, openWorldHint: false },
  },
  {
    name: "get_overview",
    title: "Index overview",
    description: "How many tools and videos are indexed, the date range, when it was last updated, and the categories with counts.",
    inputSchema: { type: "object", properties: {} },
    annotations: { readOnlyHint: true, openWorldHint: false },
  },
];

const ok = (id, result) => ({ jsonrpc: "2.0", id, result });
const fail = (id, code, message) => ({ jsonrpc: "2.0", id: id ?? null, error: { code, message } });
const text = (data, isError = false) => ({
  content: [{ type: "text", text: JSON.stringify(data) }],
  ...(isError ? { isError: true } : { structuredContent: data }),
});

function callTool(name, args = {}, site) {
  if (name === "search_tools") return text(search({ ...args, site }));
  if (name === "get_tool") {
    const t = getTool(args.id, site);
    return t ? text(t) : text({ error: `No tool matches "${args.id}". Use search_tools first.` }, true);
  }
  if (name === "get_overview") return text(overview());
  return null;
}

function handle(msg, site) {
  if (!msg || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") return fail(msg?.id, -32600, "Invalid request");
  const { id, method, params = {} } = msg;
  if (id === undefined) return null; // notification (e.g. notifications/initialized): no reply
  switch (method) {
    case "initialize": {
      const v = PROTOCOLS.includes(params.protocolVersion) ? params.protocolVersion : PROTOCOLS[0];
      return ok(id, {
        protocolVersion: v,
        capabilities: { tools: { listChanged: false } },
        serverInfo: INFO,
        instructions: "Search the AI tools shown on the AI Search YouTube channel. Start with search_tools; use get_tool for full quotes.",
      });
    }
    case "ping": return ok(id, {});
    case "tools/list": return ok(id, { tools: TOOLS });
    case "tools/call": {
      try {
        const r = callTool(params.name, params.arguments || {}, site);
        return r ? ok(id, r) : fail(id, -32602, `Unknown tool: ${params.name}`);
      } catch (e) {
        return ok(id, text({ error: String(e?.message || e) }, true));
      }
    }
    default: return fail(id, -32601, `Method not found: ${method}`);
  }
}

export default async function handler(req, res) {
  res.setHeader("Access-Control-Allow-Origin", "*");
  res.setHeader("Access-Control-Allow-Headers", "Content-Type, Accept, Mcp-Session-Id, Mcp-Protocol-Version");
  res.setHeader("Access-Control-Allow-Methods", "POST, GET, OPTIONS");
  if (req.method === "OPTIONS") return res.status(204).end();
  if (req.method !== "POST") {
    res.setHeader("Allow", "POST");
    return res.status(405).json({ error: "This is an MCP endpoint. Send JSON-RPC over POST, or add it to your agent as an HTTP MCP server." });
  }
  let body = req.body;
  if (typeof body === "string") { try { body = JSON.parse(body); } catch { return res.status(400).json(fail(null, -32700, "Parse error")); } }
  if (body == null) return res.status(400).json(fail(null, -32700, "Parse error"));
  const site = siteOf(req);
  if (Array.isArray(body)) {
    const out = body.map((m) => handle(m, site)).filter(Boolean);
    return out.length ? res.status(200).json(out) : res.status(202).end();
  }
  const out = handle(body, site);
  return out ? res.status(200).json(out) : res.status(202).end();
}
