/* turngap core: a dependency-free port of src/turngap/{vad,analyze,synth}.py.
   Pure functions only (no DOM), so the same file runs in the page and in Node tests. */
(function (root) {
  "use strict";

  const DEFAULTS = {
    frameMs: 20, hopMs: 10, marginDb: 15, minLevelDb: -50, floorPercentile: 10,
    minSpeechS: 0.08, minSilenceS: 0.25, maxGapS: 8,
  };

  // numpy.percentile with the default linear interpolation
  function percentile(sorted, p) {
    if (!sorted.length) return NaN;
    const idx = (p / 100) * (sorted.length - 1);
    const lo = Math.floor(idx), hi = Math.ceil(idx);
    return sorted[lo] + (sorted[hi] - sorted[lo]) * (idx - lo);
  }

  function framesDb(x, frame, hop) {
    const len = Math.max(x.length, frame);
    const n = 1 + Math.floor((len - frame) / hop);
    const out = new Float64Array(n);
    for (let f = 0; f < n; f++) {
      let s = 0;
      const start = f * hop;
      for (let i = start; i < start + frame; i++) {
        const v = i < x.length ? x[i] : 0;
        s += v * v;
      }
      const rms = Math.sqrt(s / frame + 1e-12);
      out[f] = 20 * Math.log10(rms + 1e-12);
    }
    return out;
  }

  function energyMask(x, sr, s) {
    const frame = Math.max(1, Math.floor(sr * s.frameMs / 1000));
    const hop = Math.max(1, Math.floor(sr * s.hopMs / 1000));
    const db = framesDb(x, frame, hop);
    const sorted = Float64Array.from(db).sort();
    const floor = percentile(sorted, s.floorPercentile);
    const loud = percentile(sorted, 95);
    const spread = loud - floor;
    // Same rule as the Python version: full margin on clean lines; halfway between
    // noise and speech on noisy ones; no clear speech below 10 dB of spread.
    const margin = (spread >= 2 * s.marginDb || spread < 10) ? s.marginDb : Math.max(6, spread / 2);
    const threshold = Math.max(floor + margin, s.minLevelDb);
    const mask = new Uint8Array(db.length);
    for (let i = 0; i < db.length; i++) mask[i] = db[i] > threshold ? 1 : 0;
    return { mask, step: hop / sr, floor, threshold };
  }

  function maskToSegments(mask, step, frameS) {
    const c = frameS / 2;  // time each frame at its centre
    const segs = [];
    let start = -1;
    for (let i = 0; i < mask.length; i++) {
      if (mask[i] && start < 0) start = i;
      else if (!mask[i] && start >= 0) { segs.push({ start: start * step + c, end: (i - 1) * step + c }); start = -1; }
    }
    if (start >= 0) segs.push({ start: start * step + c, end: (mask.length - 1) * step + c });
    return segs;
  }

  function merge(segs, minSilence, minSpeech) {
    const out = [];
    for (const g of segs) {
      const last = out[out.length - 1];
      if (last && g.start - last.end < minSilence) last.end = Math.max(last.end, g.end);
      else out.push({ start: g.start, end: g.end });
    }
    return out.filter(g => g.end - g.start >= minSpeech);
  }

  function detectSpeech(x, sr, settings) {
    const s = Object.assign({}, DEFAULTS, settings || {});
    const m = energyMask(x, sr, s);
    return merge(maskToSegments(m.mask, m.step, s.frameMs / 1000), s.minSilenceS, s.minSpeechS);
  }

  function findTurns(caller, agent, maxGapS) {
    const turns = [], overlaps = [];
    let noReply = 0, prevAgentEnd = -Infinity, idx = 0;
    for (const a of agent) {
      let last = null;
      for (const c of caller) if (c.start < a.start && (!last || c.end > last.end)) last = c;
      if (last && last.end > prevAgentEnd) {
        const gap = a.start - last.end;
        const t = { index: ++idx, callerEnd: last.end, agentStart: a.start, gapMs: gap * 1000 };
        if (gap < 0) overlaps.push(t);
        else if (gap <= maxGapS) turns.push(t);
        else noReply++;
      }
      prevAgentEnd = Math.max(prevAgentEnd, a.end);
    }
    return { turns, overlaps, noReply };
  }

  function findInterruptions(caller, agent) {
    const out = [];
    for (const c of caller) {
      for (const a of agent) {
        if (a.start + 0.2 < c.start && c.start < a.end) { out.push({ callerStart: c.start, agentEnd: a.end, yieldMs: (a.end - c.start) * 1000 }); break; }
      }
    }
    return out;
  }

  function median(arr) {
    const s = [...arr].sort((a, b) => a - b);
    return percentile(s, 50);
  }

  function stats(r) {
    const g = r.turns.map(t => t.gapMs);
    const y = r.interruptions.map(i => i.yieldMs);
    const round = v => (v == null || Number.isNaN(v)) ? null : Math.round(v * 10) / 10;
    const out = {
      turns: g.length, overlaps: r.overlaps.length, noReply: r.noReply, interruptions: y.length,
      medianMs: null, meanMs: null, p90Ms: null, p95Ms: null, minMs: null, maxMs: null, jitterMs: null,
      interruptYieldMedianMs: y.length ? round(median(y)) : null,
    };
    if (g.length) {
      const s = [...g].sort((a, b) => a - b);
      const mean = g.reduce((a, b) => a + b, 0) / g.length;
      const sd = g.length > 1 ? Math.sqrt(g.reduce((a, b) => a + (b - mean) ** 2, 0) / (g.length - 1)) : 0;
      Object.assign(out, {
        medianMs: round(percentile(s, 50)), meanMs: round(mean), p90Ms: round(percentile(s, 90)),
        p95Ms: round(percentile(s, 95)), minMs: round(s[0]), maxMs: round(s[s.length - 1]), jitterMs: round(sd),
      });
    }
    return out;
  }

  // Rough guide only; people hand over turns in about 200 ms (Stivers et al., PNAS 2009).
  const BANDS = [
    [700, "Snappy", "Feels close to a human conversation."],
    [1200, "Noticeable", "Most callers will notice the pause."],
    [2000, "Slow", "Callers start wondering if anyone is there."],
    [Infinity, "Broken", "Callers will talk over it or hang up."],
  ];
  function verdict(medianMs) {
    if (medianMs == null) return { label: "No turns", meaning: "No caller-to-agent hand-overs were found." };
    for (const [limit, label, meaning] of BANDS) if (medianMs < limit) return { label, meaning };
  }

  function analyze(caller, agent, sr, settings) {
    const s = Object.assign({}, DEFAULTS, settings || {});
    const callerSegments = detectSpeech(caller, sr, s);
    const agentSegments = detectSpeech(agent, sr, s);
    const { turns, overlaps, noReply } = findTurns(callerSegments, agentSegments, s.maxGapS);
    const r = {
      duration: Math.max(caller.length, agent.length) / sr,
      callerSegments, agentSegments, turns, overlaps, noReply,
      interruptions: findInterruptions(callerSegments, agentSegments),
    };
    r.stats = stats(r);
    r.verdict = verdict(r.stats.medianMs);
    return r;
  }

  // ---- synthetic sample call (same recipe as synth.py; different random numbers) ----
  function rng(seed) {
    let a = seed >>> 0;
    const uni = () => { a = (a + 0x6D2B79F5) >>> 0; let t = a; t = Math.imul(t ^ (t >>> 15), t | 1); t ^= t + Math.imul(t ^ (t >>> 7), t | 61); return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
    const normal = () => { let u = 0; while (u === 0) u = uni(); return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * uni()); };
    return { uni, normal, range: (lo, hi) => lo + (hi - lo) * uni() };
  }

  function utterance(R, seconds, sr, level) {
    const n = Math.floor(seconds * sr), k = Math.max(1, Math.floor(sr / 4000));
    const raw = new Float32Array(n), out = new Float32Array(n);
    for (let i = 0; i < n; i++) raw[i] = R.normal();
    const phase = R.range(0, Math.PI), fade = Math.min(Math.floor(n / 2), Math.floor(0.01 * sr));
    let peak = 1e-9;
    for (let i = 0; i < n; i++) {
      let s = 0, cnt = 0;
      for (let j = i - Math.floor(k / 2); j < i - Math.floor(k / 2) + k; j++) if (j >= 0 && j < n) { s += raw[j]; cnt++; }
      let env = 0.6 + 0.4 * Math.abs(Math.sin(2 * Math.PI * 4 * (i / sr) + phase));
      if (i < fade) env *= i / fade; else if (i >= n - fade) env *= (n - 1 - i) / fade;
      out[i] = (s / k) * env;
      peak = Math.max(peak, Math.abs(out[i]));
    }
    for (let i = 0; i < n; i++) out[i] = out[i] / peak * level;
    return out;
  }

  function makeCall(gapsMs, opts) {
    const o = Object.assign({ sr: 16000, seed: 7, noiseDb: -60, leadIn: 0.5 }, opts || {});
    const R = rng(o.seed), events = [];
    let t = o.leadIn;
    const greet = R.range(1.2, 2.0);
    events.push([1, t, greet]); t += greet + R.range(0.6, 1.0);
    for (const gap of gapsMs) {
      const c = R.range(1.0, 3.0); events.push([0, t, c]); t += c + gap / 1000;
      const a = R.range(1.5, 4.0); events.push([1, t, a]); t += a + R.range(0.5, 1.2);
    }
    const n = Math.floor((t + 0.5) * o.sr), amp = 10 ** (o.noiseDb / 20);
    const ch = [new Float32Array(n), new Float32Array(n)];
    for (let i = 0; i < n; i++) { ch[0][i] = R.normal() * amp; ch[1][i] = R.normal() * amp; }
    for (const [c, start, dur] of events) {
      const u = utterance(R, dur, o.sr, c === 1 ? 0.5 : 0.35), i0 = Math.round(start * o.sr);
      for (let i = 0; i < u.length && i0 + i < n; i++) ch[c][i0 + i] = Math.max(-1, Math.min(1, ch[c][i0 + i] + u[i]));
    }
    return { caller: ch[0], agent: ch[1], sr: o.sr, gapsMs: gapsMs.slice() };
  }

  function toCsv(r) {
    const rows = [["index", "caller_end_s", "agent_start_s", "gap_ms", "kind"]];
    for (const t of r.turns) rows.push([t.index, t.callerEnd.toFixed(3), t.agentStart.toFixed(3), t.gapMs.toFixed(1), "turn"]);
    for (const t of r.overlaps) rows.push([t.index, t.callerEnd.toFixed(3), t.agentStart.toFixed(3), t.gapMs.toFixed(1), "overlap"]);
    return rows.map(r => r.join(",")).join("\n") + "\n";
  }

  function toJson(r, source) {
    const r3 = v => Math.round(v * 1000) / 1000, r1 = v => Math.round(v * 10) / 10;
    return JSON.stringify({
      source, duration_s: r3(r.duration), stats: r.stats, verdict: r.verdict,
      turns: r.turns.map(t => ({ index: t.index, caller_end_s: r3(t.callerEnd), agent_start_s: r3(t.agentStart), gap_ms: r1(t.gapMs) })),
      overlaps: r.overlaps.map(t => ({ caller_end_s: r3(t.callerEnd), agent_start_s: r3(t.agentStart), gap_ms: r1(t.gapMs) })),
      interruptions: r.interruptions.map(i => ({ caller_start_s: r3(i.callerStart), agent_end_s: r3(i.agentEnd), yield_ms: r1(i.yieldMs) })),
    }, null, 2);
  }

  const api = { DEFAULTS, analyze, detectSpeech, findTurns, findInterruptions, stats, verdict, makeCall, toCsv, toJson, percentile };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.TG = api;
})(typeof self !== "undefined" ? self : this);
