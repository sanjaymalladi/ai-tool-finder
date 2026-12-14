// Embed each tool's search text with the same model the browser uses, so meaning-search works offline.
// Output: site/data/vectors.bin (int8, DIM per tool, same order as tools.json). Cached by text hash.
import { pipeline, env } from "@huggingface/transformers";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync, existsSync, mkdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

export const MODEL = "Xenova/bge-small-en-v1.5";
const DIM = 384;
const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
env.cacheDir = join(ROOT, "data", "cache", "models");

const lines = JSON.parse(readFileSync(join(ROOT, "data", "embed_input.json"), "utf8"));
const cacheFile = join(ROOT, "data", "cache", "embeddings.json");
const cache = existsSync(cacheFile) ? JSON.parse(readFileSync(cacheFile, "utf8")) : {};
const hash = (s) => createHash("sha1").update(MODEL + "\n" + s).digest("hex").slice(0, 20);

const todo = [...new Set(lines.filter((l) => !cache[hash(l)]))];
console.log(`embed: ${lines.length} tools, ${todo.length} new`);
if (todo.length) {
  const extract = await pipeline("feature-extraction", MODEL, { dtype: "q8" });
  for (let i = 0; i < todo.length; i += 32) {
    const batch = todo.slice(i, i + 32);
    const out = await extract(batch, { pooling: "cls", normalize: true });
    const data = out.data;
    batch.forEach((text, j) => {
      const q = new Int8Array(DIM);
      for (let k = 0; k < DIM; k++) q[k] = Math.max(-127, Math.min(127, Math.round(data[j * DIM + k] * 127)));
      cache[hash(text)] = Buffer.from(q.buffer).toString("base64");
    });
  }
  // drop entries for texts that no longer exist
  const live = new Set(lines.map(hash));
  for (const k of Object.keys(cache)) if (!live.has(k)) delete cache[k];
  writeFileSync(cacheFile, JSON.stringify(cache));
}

const buf = Buffer.alloc(lines.length * DIM);
lines.forEach((l, i) => Buffer.from(cache[hash(l)], "base64").copy(buf, i * DIM));
mkdirSync(join(ROOT, "site", "data"), { recursive: true });
writeFileSync(join(ROOT, "site", "data", "vectors.bin"), buf);
console.log(`embed: wrote site/data/vectors.bin (${(buf.length / 1024).toFixed(0)} KB)`);
