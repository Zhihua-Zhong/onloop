// After `vite build`: write the build's stamp, the sha256 of the sources it was built from, into the built UI
// (src/onloop/ui/build.json). onloopd compares it with the sources beside it and says when the UI it serves is older
// than them (a hub restarted on new code once served the old UI). The same hash is computed in Python:
// onloop/daemon/ui.py sources_hash(), kept equal by tests/test_ui_build.py.
import { createHash } from "node:crypto";
import { readdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const web = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
export const SOURCES = ["src", "public", "index.html", "package.json", "package-lock.json", "vite.config.ts", "tailwind.config.ts", "postcss.config.js", "tsconfig.json"];

function files(rel) {
  const abs = path.join(web, rel);
  let st;
  try {
    st = statSync(abs);
  } catch {
    return [];
  }
  if (st.isFile()) return [rel];
  return readdirSync(abs).flatMap((n) => files(path.posix.join(rel, n)));
}

export function sourcesHash() {
  const h = createHash("sha256");
  for (const rel of SOURCES.flatMap(files).sort()) {
    h.update(rel);
    h.update("\0");
    h.update(readFileSync(path.join(web, rel)));
    h.update("\0");
  }
  return h.digest("hex");
}

const out = path.resolve(web, "..", "src", "onloop", "ui", "build.json");
writeFileSync(out, JSON.stringify({ sources: sourcesHash(), built_at: new Date().toISOString() }) + "\n");
console.log(`stamped ${out}`);
