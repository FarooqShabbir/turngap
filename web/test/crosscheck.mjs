// Cross-check: the JS port must match the Python reference on identical WAV files.
// Usage: node web/test/crosscheck.mjs <dir with *.wav and *.json written by Python>
import { readFileSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { join } from "node:path";

const require = createRequire(import.meta.url);
const TG = require("../src/core.js");

function readWav16(path) {
  const b = readFileSync(path);
  let off = 12, fmt = null, data = null;
  while (off < b.length) {
    const id = b.toString("ascii", off, off + 4), size = b.readUInt32LE(off + 4);
    if (id === "fmt ") fmt = { ch: b.readUInt16LE(off + 10), sr: b.readUInt32LE(off + 12), bits: b.readUInt16LE(off + 22) };
    if (id === "data") data = b.subarray(off + 8, off + 8 + size);
    off += 8 + size + (size % 2);
  }
  if (!fmt || fmt.bits !== 16) throw new Error(`${path}: need 16-bit PCM`);
  const n = data.length / 2 / fmt.ch, chans = Array.from({ length: fmt.ch }, () => new Float32Array(n));
  for (let i = 0; i < n; i++) for (let c = 0; c < fmt.ch; c++) chans[c][i] = data.readInt16LE((i * fmt.ch + c) * 2) / 32768;
  return { chans, sr: fmt.sr };
}

const dir = process.argv[2];
let worst = 0, files = 0, failures = 0;
for (const f of readdirSync(dir).filter(f => f.endsWith(".wav"))) {
  const ref = JSON.parse(readFileSync(join(dir, f.replace(/\.wav$/, ".json")), "utf8"));
  const { chans, sr } = readWav16(join(dir, f));
  const r = TG.analyze(chans[0], chans[1], sr);
  const py = ref.turns.map(t => t.gap_ms);
  const js = r.turns.map(t => t.gapMs);
  files++;
  if (py.length !== js.length) { failures++; console.log(`FAIL ${f}: python ${py.length} turns, js ${js.length}`); continue; }
  const d = Math.max(0, ...py.map((v, i) => Math.abs(v - js[i])));
  worst = Math.max(worst, d);
  if (d > 2) { failures++; console.log(`FAIL ${f}: max diff ${d.toFixed(2)} ms`); }
}
// Synthetic call made in JS: check against its own known gaps.
const call = TG.makeCall([640, 1180, 890, 1520, 760, 1310, 980], { seed: 11 });
const s = TG.analyze(call.caller, call.agent, call.sr);
const synthErr = Math.max(...s.turns.map((t, i) => Math.abs(t.gapMs - call.gapsMs[i])));
console.log(`files=${files} worst_js_vs_python=${worst.toFixed(2)}ms failures=${failures}`);
console.log(`js_sample_call turns=${s.turns.length}/7 worst_error=${synthErr.toFixed(1)}ms median=${s.stats.medianMs}`);
if (failures || s.turns.length !== 7 || synthErr > 25) process.exit(1);
