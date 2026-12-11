/**
 * Class-name audit.
 *
 * The UI uses hand-written CSS, so a typo in a className fails silently in the
 * browser. This cross-checks class names used in JSX against the classes
 * defined in src/index.css and reports both directions:
 *   - used but not defined (a real styling bug)
 *   - defined but never used (dead CSS)
 */
import { readFile, readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { dirname, join, resolve } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const srcDir = resolve(here, "../src");

async function walk(dir) {
  const entries = await readdir(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const full = join(dir, entry.name);
    if (entry.isDirectory()) files.push(...(await walk(full)));
    else if (/\.(jsx?|mjs)$/.test(entry.name)) files.push(full);
  }
  return files;
}

const css = await readFile(join(srcDir, "index.css"), "utf8");
const defined = new Set([...css.matchAll(/\.([a-zA-Z][\w-]*)/g)].map((match) => match[1]));

const used = new Set();
for (const file of await walk(srcDir)) {
  if (file.endsWith("index.css")) continue;
  const source = await readFile(file, "utf8");
  for (const match of source.matchAll(/className=(?:"([^"]*)"|\{`([^`]*)`\}|\{"([^"]*)"\})/g)) {
    const raw = match[1] ?? match[2] ?? match[3] ?? "";
    // Template literals contain ${...} expressions: keep static tokens only.
    for (const token of raw.replace(/\$\{[^}]*\}/g, " ").split(/\s+/)) {
      // A token ending in "--" is a dynamic prefix (chip--${tone}).
      if (token && !token.includes("$") && !token.endsWith("--")) used.add(token);
    }
  }
  for (const match of source.matchAll(/className="([^"]+)"/g)) {
    for (const token of match[1].split(/\s+/)) if (token) used.add(token);
  }
}

// Classes assembled dynamically (chip--${tone}, badge--…) are validated by hand.
const dynamicPrefixes = ["chip--", "badge--", "artifact__thumb--", "diff__line--"];
const missing = [...used].filter(
  (name) =>
    !defined.has(name) &&
    !dynamicPrefixes.some((prefix) => name.startsWith(prefix) && name !== prefix)
);

const unused = [...defined].filter(
  (name) =>
    !used.has(name) &&
    !name.startsWith("log-row") &&
    !name.startsWith("chrom") &&
    !["reduced-motion"].includes(name)
);

if (missing.length) {
  console.error("css audit failed — classes used in JSX but not defined:");
  for (const name of missing.sort()) console.error(`  .${name}`);
  process.exit(1);
}

console.log(`css audit passed — ${used.size} class names used, all defined`);
if (unused.length) {
  console.log(`unused selectors (informational): ${unused.sort().join(", ")}`);
}
