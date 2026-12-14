import MiniSearch from "./vendor/minisearch.js";

const MODEL = "Xenova/bge-small-en-v1.5"; // must match pipeline/embed.mjs
const DIM = 384;
const QUERY_PREFIX = "Represent this sentence for searching relevant passages: ";
const TRANSFORMERS = "https://cdn.jsdelivr.net/npm/@huggingface/transformers@4.3.2/dist/transformers.min.js";
const PAGE = 30;
const VIDEO_PAGE = 5;
const ACCESS_LABEL = {
  "open-source": "Open source", free: "Free", freemium: "Freemium", paid: "Paid",
  waitlist: "Waitlist", "research-only": "Research only",
};
const PRESETS = [
  { id: "", label: "All tools", test: () => true },
  { id: "oss", label: "Open source", test: (t) => t.acc === "open-source" },
  { id: "free", label: "Free to use", test: (t) => ["free", "freemium", "open-source"].includes(t.acc) },
  { id: "recent", label: "Last 30 days", test: (t) => t._date >= isoDaysAgo(30) },
];

// words that say nothing about which tool you mean
const STOP = new Set(("a an and are as at be by can do for from get how i in into is it me my of on or so that the this to " +
  "with without want need tool tools ai app model new make makes making use using way thing something some any your").split(" "));
const $ = (s) => document.querySelector(s);
const els = {
  q: $("#q"), counts: $("#counts"), cats: $("#cats"), status: $("#status"), results: $("#results"),
  more: $("#more"), detail: $("#detail"),
  copybar: $("#copybar"), copy: $("#copy"), copyClear: $("#copy-clear"), fmt: $("#fmt"), sub: $("#sub"), built: $("#built"), theme: $("#theme"), bar: document.querySelector(".bar"),
};

let TOOLS = [], VIDEOS = {}, mini, built = 0;
let vectors = null, embedder = null, semanticState = "off"; // off | loading | ready | failed
const state = { q: "", cat: "", preset: "", limit: PAGE, vlimit: VIDEO_PAGE, sel: null, expanded: new Set(), picked: new Set(), list: [] };
let seq = 0;

/* ── small helpers ─────────────────────────────────────── */
function isoDaysAgo(n) { return new Date(Date.now() - n * 864e5).toISOString().slice(0, 10); }
const fmtTime = (s) => {
  if (s == null) return "";
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = Math.floor(s % 60);
  return (h ? `${h}:${String(m).padStart(2, "0")}` : `${m}`) + `:${String(sec).padStart(2, "0")}`;
};
const fmtDate = (d) => d ? new Date(d + "T00:00:00").toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "";
const fmtMins = (s) => s ? `${Math.round(s / 60)} min` : "";
const ytUrl = (v, t) => `https://www.youtube.com/watch?v=${v}${t ? `&t=${t}s` : ""}`;
const plural = (n, w) => `${n.toLocaleString()} ${w}${n === 1 ? "" : "s"}`;
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}
const playIcon = () => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 16 16"); s.setAttribute("width", "12"); s.setAttribute("height", "12"); s.setAttribute("aria-hidden", "true");
  s.innerHTML = '<path d="M4 2.5v11l9-5.5z" fill="currentColor"/>';
  return s;
};
function store(k, v) { try { localStorage.setItem(k, v); } catch {} }
function read(k) { try { return localStorage.getItem(k); } catch { return null; } }

/* ── theme ─────────────────────────────────────────────── */
function currentTheme() {
  return document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark");
}
function labelTheme() { els.theme.setAttribute("aria-label", `Switch to ${currentTheme() === "dark" ? "light" : "dark"} theme`); }
if (read("theme")) document.documentElement.dataset.theme = read("theme");
labelTheme();
els.theme.addEventListener("click", () => {
  const next = currentTheme() === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  store("theme", next);
  labelTheme();
});
addEventListener("scroll", () => els.bar.classList.toggle("scrolled", scrollY > 4), { passive: true });

/* ── data ──────────────────────────────────────────────── */
function showLoading() {
  const panel = h("div", { class: "panel", "aria-hidden": "true" });
  for (let i = 0; i < 4; i++) {
    panel.append(h("div", { class: "skel-row" }, h("div", { class: "t" }),
      h("div", {}, h("div", { class: "skel", style: "width:30%" }), h("div", { class: "skel", style: "width:85%;margin-top:10px" }),
        h("div", { class: "skel", style: "width:60%;margin-top:8px" }))));
  }
  els.results.replaceChildren(panel);
}

async function load() {
  const res = await fetch("data/tools.json", { cache: "no-cache" });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  const data = await res.json();
  TOOLS = data.tools; VIDEOS = data.videos; built = data.built;
  for (const t of TOOLS) t._date = t.m.map((m) => VIDEOS[m.v]?.d || "").sort().at(-1) || "";
  mini = new MiniSearch({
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
  mini.addAll(TOOLS);
  const withTools = new Set(TOOLS.flatMap((t) => t.m.map((m) => m.v)));
  const vids = Object.entries(VIDEOS).filter(([id]) => withTools.has(id)).map(([, v]) => v.d).sort();
  els.sub.textContent = `${plural(TOOLS.length, "tool")} from ${plural(vids.length, "video")}, ${fmtDate(vids[0])} to ${fmtDate(vids.at(-1))}.`;
  els.built.textContent = `Index built ${new Date(built * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}.`;
}

/* ── meaning search, loaded on first use ───────────────── */
async function loadSemantic() {
  if (semanticState !== "off" || !TOOLS.length) return;
  semanticState = "loading";
  if (state.q) setStatus("Searching… the meaning model is loading (about 30 MB, only the first time).");
  try {
    const [vecRes, tf] = await Promise.all([fetch("data/vectors.bin", { cache: "no-cache" }), import(TRANSFORMERS)]);
    if (!vecRes.ok) throw new Error("no vectors");
    const buf = new Int8Array(await vecRes.arrayBuffer());
    if (buf.length !== TOOLS.length * DIM) throw new Error("vectors do not match tools.json");
    embedder = await tf.pipeline("feature-extraction", MODEL, { dtype: "q8" });
    vectors = buf;
    semanticState = "ready";
  } catch (e) {
    console.warn("Meaning search unavailable:", e);
    semanticState = "failed";
  }
  if (state.q) run();
}

async function semanticRank(q) {
  const qv = (await embedder([QUERY_PREFIX + q], { pooling: "cls", normalize: true })).data;
  const scores = new Float32Array(TOOLS.length);
  for (let i = 0; i < TOOLS.length; i++) {
    let s = 0;
    const o = i * DIM;
    for (let k = 0; k < DIM; k++) s += qv[k] * vectors[o + k];
    scores[i] = s / 127;
  }
  return [...scores.keys()].sort((a, b) => scores[b] - scores[a]).slice(0, 80).map((i) => ({ id: TOOLS[i].id, score: scores[i] }));
}

const cache = { q: null, list: null };
async function matches(q) {
  if (!q) return TOOLS;
  if (cache.q === q + semanticState) return cache.list;
  const score = new Map();
  const kw = mini.search(q);
  const best = kw[0]?.score || 0;
  kw.filter((r) => r.score >= best * 0.15).slice(0, 120).forEach((r, i) => score.set(r.id, (score.get(r.id) || 0) + 1 / (20 + i)));
  if (semanticState === "ready") {
    const sem = await semanticRank(q);
    const top = sem[0]?.score ?? 0;
    sem.forEach((r, i) => {
      if (r.score >= Math.max(0.48, top - 0.14)) score.set(r.id, (score.get(r.id) || 0) + 1 / (20 + i));
    });
  }
  const list = [...score.entries()].sort((a, b) => b[1] - a[1]).map(([id]) => TOOLS[id]);
  cache.q = q + semanticState; cache.list = list;
  return list;
}

/* ── filters ───────────────────────────────────────────── */
function renderFilters(base) {
  const inCat = base.filter((t) => !state.cat || t.cat === state.cat);
  const hasAccess = TOOLS.some((t) => t.acc && t.acc !== "unknown");
  const presets = PRESETS.filter((p) => hasAccess || (p.id !== "oss" && p.id !== "free"));
  els.counts.style.setProperty("--n", presets.length);
  els.counts.replaceChildren(...presets.map((p) => h("button", {
    type: "button", class: "count", "aria-pressed": String(state.preset === p.id),
    onclick: () => { state.preset = p.id; resetPaging(); sync(); },
  }, h("span", { class: "l" }, p.label), h("span", { class: "v" }, inCat.filter(p.test).length.toLocaleString()))));

  const preset = PRESETS.find((p) => p.id === state.preset) || PRESETS[0];
  const inPreset = base.filter(preset.test);
  const counts = {};
  for (const t of inPreset) counts[t.cat] = (counts[t.cat] || 0) + 1;
  const allCats = [...new Set(TOOLS.map((t) => t.cat))].sort((a, b) => (counts[b] || 0) - (counts[a] || 0) || a.localeCompare(b));
  els.cats.replaceChildren(
    h("button", { type: "button", class: "cat", "aria-pressed": String(!state.cat), onclick: () => { state.cat = ""; resetPaging(); sync(); } },
      "All categories"),
    ...allCats.filter((c) => counts[c] || c === state.cat).map((c) => h("button", {
      type: "button", class: "cat", "aria-pressed": String(state.cat === c),
      onclick: () => { state.cat = state.cat === c ? "" : c; resetPaging(); sync(); },
    }, c, h("span", { class: "n" }, String(counts[c] || 0)))),
  );
  return inPreset.filter((t) => !state.cat || t.cat === state.cat);
}

/* ── rows: compact, two lines; choosing one fills the detail pane ── */
const NO_PREVIEW = /(^|\.)(x\.com|twitter\.com)$/;
function monogram(name) {
  const letters = name.replace(/[^A-Za-z0-9 ]/g, " ").trim().split(/\s+/).slice(0, 2).map((w) => w[0]).join("").toUpperCase();
  return h("span", { class: "mono", "aria-hidden": "true" }, letters || "?");
}
function preview(t, cls) {
  const box = h("span", { class: cls, "aria-hidden": "true" });
  if (t.img && !NO_PREVIEW.test(t.dom)) {
    const img = h("img", { alt: "", loading: "lazy", src: t.img, referrerpolicy: "no-referrer" });
    img.addEventListener("error", () => img.replaceWith(monogram(t.name)));
    img.addEventListener("load", () => { if (img.naturalWidth < 80) img.replaceWith(monogram(t.name)); });
    box.append(img);
  } else box.append(monogram(t.name));
  return box;
}
const clip = (s, n) => s.length <= n ? s : s.slice(0, n).replace(/[\s,:;]+\S*$/, "") + "…";
const mentionFor = (t, vid) => (vid && t.m.find((x) => x.v === vid)) || t.m[0];

function toolRow(t, { vid = null, onHover = null } = {}) {
  const m = mentionFor(t, vid);
  const v = VIDEOS[m.v] || {};
  const selected = state.sel?.id === t.id && state.sel?.v === m.v;
  const li = h("li", { class: "row" + (selected ? " sel" : ""), "data-id": t.id });
  const pick = () => select(t, m.v, true);
  const main = h("button", { type: "button", class: "row-main", "aria-pressed": String(selected), onclick: pick },
    preview(t, "thumb"),
    h("span", { class: "row-text" },
      h("span", { class: "thead" },
        h("span", { class: "tname" }, t.name),
        t.dom ? h("span", { class: "dom" }, t.dom) : null,
        ACCESS_LABEL[t.acc] ? h("span", { class: "pill" }, ACCESS_LABEL[t.acc]) : null),
      t.does ? h("span", { class: "does" }, t.does) : null,
      vid ? null : h("span", { class: "from" }, `${clip(v.t || "Video", 58)}, ${fmtDate(v.d)}${t.m.length > 1 ? `, and ${plural(t.m.length - 1, "more video")}` : ""}`)),
    h("span", { class: "time" }, m.t != null ? fmtTime(m.t) : "Video"));
  const box = h("input", { type: "checkbox", class: "pick", "aria-label": `Select ${t.name} to copy`, title: "Select to copy" });
  box.checked = state.picked.has(t.id);
  box.addEventListener("change", () => {
    box.checked ? state.picked.add(t.id) : state.picked.delete(t.id);
    document.querySelectorAll(`.row[data-id="${t.id}"] .pick`).forEach((b) => { b.checked = box.checked; });
    document.body.classList.toggle("picking", state.picked.size > 0);
    updateCopybar();
  });
  li.append(box, main);
  if (onHover) {
    li.addEventListener("mouseenter", () => onHover(t.id));
    li.addEventListener("mouseleave", () => onHover(null));
    li.addEventListener("focusin", () => onHover(t.id));
    li.addEventListener("focusout", () => onHover(null));
  }
  return li;
}

/* ── detail pane: the clip, the summary, his words, links ── */
const wide = matchMedia("(min-width: 1100px)");
function select(t, vid, user = false) {
  state.sel = { id: t.id, v: vid };
  document.querySelectorAll(".row.sel").forEach((r) => { r.classList.remove("sel"); r.querySelector(".row-main")?.setAttribute("aria-pressed", "false"); });
  document.querySelectorAll(`.row[data-id="${t.id}"]`).forEach((r) => { r.classList.add("sel"); r.querySelector(".row-main")?.setAttribute("aria-pressed", "true"); });
  document.querySelectorAll(".vstrip i").forEach((s) => s.classList.toggle("on", s.dataset.id === String(t.id) && s.dataset.v === vid));
  renderDetail(t, vid, user);
  if (user && !wide.matches) { els.detail.classList.add("open"); document.body.classList.add("sheet-open"); els.detail.querySelector(".close")?.focus(); }
}
function closeSheet() {
  els.detail.classList.remove("open"); document.body.classList.remove("sheet-open");
  document.querySelector(".row.sel .row-main")?.focus();
}

function renderDetail(t, vid, autoplay) {
  const m = mentionFor(t, vid);
  const v = VIDEOS[m.v] || {};
  const start = m.t || 0;
  const player = h("div", { class: "player" });
  const frame = () => h("iframe", {
    src: `https://www.youtube-nocookie.com/embed/${m.v}?start=${start}&rel=0&modestbranding=1${autoplay && wide.matches ? "&autoplay=1" : ""}`,
    title: `${v.t || "Video"}, from ${fmtTime(start)}`, allow: "autoplay; encrypted-media; picture-in-picture; fullscreen", allowfullscreen: true, loading: "lazy",
  });
  if (autoplay) player.append(frame());
  else player.append(h("button", { type: "button", class: "poster", onclick: () => player.replaceChildren(frame()), "aria-label": `Play from ${fmtTime(start)}` },
    h("img", { alt: "", src: `https://i.ytimg.com/vi/${m.v}/hqdefault.jpg` }),
    h("span", { class: "poster-play" }, playIcon(), m.t != null ? `Play from ${fmtTime(start)}` : "Play")));

  const span = m.t != null ? `${fmtTime(m.t)}${m.e ? `–${fmtTime(m.e)}` : ""}` : "";
  const segBar = h("span", { class: "mbar wide" });
  if (m.t != null && v.du) {
    const seg = h("i");
    seg.style.left = `${(m.t / v.du) * 100}%`;
    seg.style.width = `${(Math.max((m.e ?? m.t + 60) - m.t, 1) / v.du) * 100}%`;
    segBar.append(seg);
  }
  const others = t.m.filter((x) => x.v !== m.v);
  els.detail.replaceChildren(h("div", { class: "detail-in" },
    h("div", { class: "detail-top" },
      h("button", { type: "button", class: "close icon-btn", "aria-label": "Back to the list", onclick: closeSheet },
        h("span", { "aria-hidden": "true" }, "←")),
      h("span", { class: "dom" }, `${fmtDate(v.d)}, at ${fmtTime(start) || "0:00"}`)),
    player,
    h("div", { class: "where" }, segBar, h("span", {}, span ? `Discussed ${span} of ${fmtTime(v.du)}` : `${fmtMins(v.du)} video`)),
    h("div", { class: "dhead" },
      h("h2", {}, t.name),
      h("div", { class: "dmeta" },
        t.dom ? h("span", { class: "dom" }, t.dom) : null,
        ACCESS_LABEL[t.acc] ? h("span", { class: "pill" }, ACCESS_LABEL[t.acc]) : null,
        t.cat ? h("span", { class: "pill quiet" }, t.cat) : null)),
    t.does ? h("p", { class: "ddoes" }, t.does) : null,
    m.s ? h("p", { class: "dsaid" }, h("b", {}, "In the video: "), m.s) : null,
    h("div", { class: "dactions" },
      t.url ? h("a", { class: "btn primary", href: t.url, target: "_blank", rel: "noopener" }, "Open website") : null,
      h("a", { class: "btn", href: ytUrl(m.v, m.t), target: "_blank", rel: "noopener" }, "Watch on YouTube"),
      copyButton("Copy name", () => [t], "btn")),
    m.x ? quoteBlock(m.x) : null,
    t.sd && t.sd !== t.does ? h("section", { class: "dsec" }, h("h3", {}, "From the website"), h("p", {}, t.sd)) : null,
    others.length ? h("section", { class: "dsec" }, h("h3", {}, `Also in ${plural(others.length, "other video")}`),
      others.map((o) => h("button", { type: "button", class: "other", onclick: () => select(t, o.v, true) },
        h("span", { class: "time" }, o.t != null ? fmtTime(o.t) : "Video"),
        h("span", {}, `${VIDEOS[o.v]?.t || ""}, ${fmtDate(VIDEOS[o.v]?.d)}`)))) : null,
    t.links.length > 1 || t.tags.length ? h("section", { class: "dsec" }, h("h3", {}, "Links and tags"),
      t.links.length > 1 ? h("ul", { class: "links" }, t.links.map((l) => h("li", {}, h("a", { href: l, target: "_blank", rel: "noopener" }, l)))) : null,
      t.tags.length ? h("div", { class: "tags" }, t.tags.map((tag) => h("button", { type: "button",
        onclick: () => { closeSheet(); els.q.value = tag; state.q = tag; resetPaging(); sync(); scrollTo({ top: 0 }); } }, tag))) : null) : null,
  ));
  els.detail.scrollTop = 0;
}

function quoteBlock(raw) {
  const text = raw.replace(/\s*>>\s*/g, " ").replace(/\s+/g, " ").trim();
  const sents = text.match(/[^.!?]+[.!?]+["”’]?\s*/g) || [text];
  let short = "";
  for (const x of sents) { if ((short + x).length > 360 && short) break; short += x; }
  short = short.trim();
  const q = h("blockquote", {}, `“${short}${short.length < text.length ? "…" : ""}”`);
  const sec = h("section", { class: "dsec" }, h("h3", {}, "What he said"), q);
  if (short.length < text.length) {
    const more = h("button", { type: "button", class: "linkish" }, "Show the full quote");
    more.addEventListener("click", () => { q.textContent = `“${text}”`; more.remove(); });
    sec.append(more);
  }
  return sec;
}

/* ── copying names: one tool, the ticked ones, or every result ── */
function formatTools(tools) {
  const f = els.fmt.value;
  return tools.map((t) => f === "names" ? t.name
    : f === "links" ? `${t.name}${t.url ? ` - ${t.url}` : ""}`
    : `- ${t.url ? `[${t.name}](${t.url})` : t.name}${t.does ? `: ${t.does}` : ""}`).join("\n");
}
async function writeClipboard(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch {}
  const ta = h("textarea", { style: "position:fixed;opacity:0", "aria-hidden": "true" });
  ta.value = text; document.body.append(ta); ta.select();
  let ok = false; try { ok = document.execCommand("copy"); } catch {}
  ta.remove(); return ok;
}
async function copyTools(tools, btn) {
  if (!tools.length) return;
  const ok = await writeClipboard(formatTools(tools));
  const label = btn.textContent;
  btn.textContent = ok ? `Copied ${plural(tools.length, "name")}` : "Copy failed, select the text manually";
  btn.classList.add("done");
  setTimeout(() => { btn.textContent = label; btn.classList.remove("done"); }, 1600);
}
function copyButton(label, getTools, cls) {
  const b = h("button", { type: "button", class: cls }, label);
  b.addEventListener("click", () => copyTools(getTools(), b));
  return b;
}
function updateCopybar() {
  const picked = TOOLS.filter((t) => state.picked.has(t.id));
  const filtered = state.q.trim() || state.cat || state.preset;
  els.copyClear.hidden = !picked.length;
  if (picked.length) els.copy.textContent = `Copy ${plural(picked.length, "selected name")}`;
  else els.copy.textContent = `Copy all ${plural(state.list.length, "name")}`;
  els.copybar.hidden = !(picked.length || (filtered && state.list.length));
}
els.copy.addEventListener("click", () => {
  const picked = TOOLS.filter((t) => state.picked.has(t.id));
  copyTools(picked.length ? picked : state.list, els.copy);
});
els.copyClear.addEventListener("click", () => {
  state.picked.clear();
  document.querySelectorAll(".pick").forEach((b) => { b.checked = false; });
  document.body.classList.remove("picking");
  updateCopybar();
});
els.fmt.addEventListener("change", () => store("copyFormat", els.fmt.value));
if (read("copyFormat")) els.fmt.value = read("copyFormat");

function emptyDetail(text) {
  els.detail.replaceChildren(h("div", { class: "detail-in empty-detail" }, h("p", {}, text)));
}

/* ── browse: one panel per video, newest first, five tools each ── */
const ROWS_PER_VIDEO = 5;
function renderBrowse(list) {
  const byVideo = new Map();
  for (const t of list) for (const m of t.m) {
    if (!byVideo.has(m.v)) byVideo.set(m.v, []);
    byVideo.get(m.v).push(t);
  }
  const vids = [...byVideo.keys()].sort((a, b) => (VIDEOS[b]?.d || "").localeCompare(VIDEOS[a]?.d || ""));
  els.results.replaceChildren(...vids.slice(0, state.vlimit).map((vid) => videoPanel(vid, byVideo.get(vid))));
  els.more.hidden = vids.length <= state.vlimit;
  els.more.textContent = "Show older videos";
  setStatus(list.length ? `${plural(list.length, "tool")} in ${plural(vids.length, "video")}, newest first.` : "");
  if (!vids.length) { emptyState(); emptyDetail("Nothing to show with these filters."); return; }
  keepSelection(list, () => { const v0 = vids[0]; const first = byVideo.get(v0).sort((a, b) => (mentionFor(a, v0).t ?? 1e9) - (mentionFor(b, v0).t ?? 1e9))[0]; return [first, v0]; });
}

function videoPanel(vid, tools) {
  const v = VIDEOS[vid] || {};
  const at = (t) => mentionFor(t, vid).t ?? 1e9;
  tools = [...new Set(tools)].sort((a, b) => at(a) - at(b));
  const open = state.expanded.has(vid);

  const strip = h("div", { class: "vstrip", role: "img", "aria-label": `Where each tool is discussed in the ${fmtMins(v.du)} video` });
  const segs = new Map();
  if (v.du) for (const t of tools) {
    const m = mentionFor(t, vid);
    if (m.t == null || m.v !== vid) continue;
    const seg = h("i", { title: `${t.name}, ${fmtTime(m.t)}`, "data-id": t.id, "data-v": vid });
    seg.style.left = `${(m.t / v.du) * 100}%`;
    seg.style.width = `${(Math.max((m.e ?? m.t + 60) - m.t, 1) / v.du) * 100}%`;
    strip.append(seg);
    segs.set(t.id, seg);
  }
  const onHover = (id) => segs.forEach((s, k) => s.classList.toggle("on", k === id || (id == null && k === state.sel?.id && state.sel?.v === vid)));
  if (state.sel?.v === vid) segs.get(state.sel.id)?.classList.add("on");
  const shown = open ? tools : tools.slice(0, ROWS_PER_VIDEO);

  return h("section", { class: "panel", "aria-label": v.t },
    h("div", { class: "vhead" },
      h("a", { href: ytUrl(vid), target: "_blank", rel: "noopener", tabindex: "-1", "aria-hidden": "true" },
        h("img", { class: "vthumb", alt: "", loading: "lazy", src: `https://i.ytimg.com/vi/${vid}/mqdefault.jpg` })),
      h("div", {},
        h("h2", {}, h("a", { href: ytUrl(vid), target: "_blank", rel: "noopener" }, v.t || vid)),
        h("div", { class: "vmeta" }, [fmtDate(v.d), fmtMins(v.du), plural(tools.length, "tool")].filter(Boolean).join(", ")))),
    segs.size ? [strip, h("div", { class: "vtimes", "aria-hidden": "true" }, h("span", {}, "0:00"), h("span", {}, fmtTime(v.du)))] : null,
    h("ol", { class: "rows" }, shown.map((t) => toolRow(t, { vid, onHover }))),
    tools.length > ROWS_PER_VIDEO ? h("button", { type: "button", class: "expand",
      onclick: () => { open ? state.expanded.delete(vid) : state.expanded.add(vid); run(); } },
      open ? "Show fewer" : `Show all ${tools.length} tools`) : null,
  );
}

/* ── search: one ranked panel ──────────────────────────── */
function renderSearch(list) {
  if (!list.length) {
    els.results.replaceChildren(); emptyState(); els.more.hidden = true; setStatus(hint("No tools found"));
    emptyDetail("No tool matches yet. Try other words, or clear the filters."); return;
  }
  els.results.replaceChildren(h("section", { class: "panel flat", "aria-label": "Search results" },
    h("ol", { class: "rows" }, list.slice(0, state.limit).map((t) => toolRow(t)))));
  els.more.hidden = list.length <= state.limit;
  els.more.textContent = "Show more tools";
  setStatus(hint(`${plural(list.length, "tool")} found, best match first`));
  keepSelection(list, () => [list[0], list[0].m[0].v]);
}

function keepSelection(list, fallback) {
  const cur = state.sel && list.find((t) => t.id === state.sel.id);
  if (cur) { if (els.detail.dataset.shown !== `${cur.id}:${state.sel.v}`) select(cur, state.sel.v); }
  else { const [t, v] = fallback(); select(t, v); }
  els.detail.dataset.shown = `${state.sel.id}:${state.sel.v}`;
}

function hint(s) {
  if (semanticState === "loading") return `${s}. Meaning search is still loading; results will improve in a moment.`;
  if (semanticState === "failed") return `${s}. Matching on words only.`;
  return `${s}.`;
}

function emptyState() {
  const filtered = state.cat || state.preset;
  els.results.append(h("div", { class: "empty" },
    h("b", {}, "No tools match. "),
    filtered ? "Try All tools and All categories, or other words." : "Try describing the job differently, like “remove the background from a video”."));
}
function setStatus(t) { els.status.textContent = t; }

/* ── state ─────────────────────────────────────────────── */
function resetPaging() { state.limit = PAGE; state.vlimit = VIDEO_PAGE; }
function sync() {
  const p = new URLSearchParams();
  if (state.q) p.set("q", state.q);
  if (state.cat) p.set("cat", state.cat);
  if (state.preset) p.set("show", state.preset);
  history.replaceState(null, "", p.toString() ? `?${p}` : location.pathname);
  run();
}
async function run() {
  const my = ++seq;
  const q = state.q.trim();
  const base = await matches(q);
  if (my !== seq) return;
  const list = renderFilters(base);
  state.list = list;
  q ? renderSearch(list) : renderBrowse(list);
  updateCopybar();
}

let timer;
els.q.addEventListener("input", () => {
  clearTimeout(timer);
  timer = setTimeout(() => { state.q = els.q.value; resetPaging(); sync(); }, 160);
});
els.q.addEventListener("focus", loadSemantic);
els.more.addEventListener("click", () => { state.limit += PAGE; state.vlimit += VIDEO_PAGE; run(); });
document.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName);
  if (e.key === "/" && !typing) { e.preventDefault(); els.q.focus(); }
  if (e.key === "Escape" && els.detail.classList.contains("open")) { closeSheet(); return; }
  if (e.key === "Escape" && document.activeElement === els.q && els.q.value) { els.q.value = ""; state.q = ""; resetPaging(); sync(); }
});

const params = new URLSearchParams(location.search);
state.q = params.get("q") || "";
state.cat = params.get("cat") || "";
state.preset = params.get("show") || "";
els.q.value = state.q;
showLoading();
load().then(() => { run(); if (state.q) loadSemantic(); }).catch((e) => {
  console.error(e);
  els.sub.textContent = "The tool index could not be loaded.";
  els.results.replaceChildren(h("div", { class: "empty" }, h("b", {}, "Couldn't load data/tools.json. "),
    "Run the pipeline to build it, then reload. ", h("button", { type: "button", class: "btn", onclick: () => location.reload() }, "Retry")));
});
