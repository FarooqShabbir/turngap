<div align="center">

# turngap

**Measure how long your voice AI agent leaves callers in silence.**

[![CI](https://github.com/FarooqShabbir/turngap/actions/workflows/ci.yml/badge.svg)](https://github.com/FarooqShabbir/turngap/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](pyproject.toml)

[**Open turngap**](https://farooqshabbir.github.io/turngap/) &nbsp;·&nbsp; Free &nbsp;·&nbsp; Nothing to install &nbsp;·&nbsp; Recordings never leave your device

</div>

![turngap measuring a call: the report slip shows a median turn gap of 980 ms, stamped Noticeable](docs/screenshot.png)

Every time a caller stops talking, they wait for your agent to answer. That wait decides whether the call feels like a conversation or a bad phone line. Model benchmarks and vendor dashboards each measure one piece of it. turngap measures the whole silence, end to end, from a real call recording.

## How to use it

1. **[Open turngap](https://farooqshabbir.github.io/turngap/).** It works in any modern browser on desktop or phone.
2. **Drop in a call recording** with the caller on one channel and the agent on the other. If your platform records each side separately, tick *Caller and agent are in separate files* and add both.
3. **Read the report.** You get the median silence, the worst cases, a verdict, a timeline of the whole call and a turn-by-turn table.
4. **Share or keep it.** Copy a one-line summary, JSON or CSV. With a free account you can save reports and come back to them.

No recording to hand? Press **Measure the sample call** to see a full report on a synthetic call with known gaps.

## What you get

![Timeline of a call: caller and agent speech in two lanes, with every silence before the agent answers marked in orange and labelled](docs/trace.png)

| Figure | What it tells you |
| --- | --- |
| **Median turn gap** | The silence a typical caller hears before your agent answers |
| **p90 / p95** | What your unluckiest 1 in 10 and 1 in 20 callers hear |
| **Fastest and slowest turn** | The range across the call |
| **Jitter** | How much the silence varies. Uneven timing feels worse than steady but slow |
| **Overlaps** | Turns where the agent started talking before the caller finished |
| **No reply** | Turns where the agent didn't answer within 8 seconds |
| **Yields** | When the caller interrupts, how quickly the agent stops talking |

Each report is stamped with a verdict:

| Verdict | Median silence | What it means |
| --- | --- | --- |
| **Snappy** | under 700 ms | Feels close to a human conversation |
| **Noticeable** | 700 to 1,200 ms | Most callers notice the pause |
| **Slow** | 1,200 to 2,000 ms | Callers start wondering if anyone is there |
| **Broken** | 2,000 ms and over | Callers talk over it or hang up |

The bands are a practical guide rather than a standard. For comparison, people hand over turns in about 200 ms in natural conversation (Stivers et al., PNAS 2009).

## Getting a two-channel recording

turngap needs each side of the call on its own channel. A mono recording mixes both voices, so turngap won't guess.

- **Twilio:** turn on dual-channel recording. Each call leg gets its own channel.
- **LiveKit, Daily, Vapi, Retell and similar:** look for stereo, dual-channel or per-participant recording, or export each participant's track and use separate files.
- **Your own SIP or WebRTC stack:** write the inbound audio to the left channel and the outbound audio to the right.
- **Testing by hand:** call your agent from a softphone that records each side separately.

Supported formats: WAV, MP3, M4A, OGG, WebM and FLAC (whatever your browser can decode), up to 300 MB. If your caller is on the right channel, switch it in *Measurement settings* or press **Swap caller and agent**.

## How accurate it is

Tested on synthetic calls with known gaps: 30 calls of 8 turns per row, gaps from 300 to 2,500 ms.

| Background noise | Turns found | Median error | 95% of turns within |
| --- | --- | --- | --- |
| Clean line (−60 dB) | 240 of 240 | 4 ms | 11 ms |
| −45 dB | 240 of 240 | 5 ms | 12 ms |
| −40 dB | 240 of 240 | 8 ms | 16 ms |
| Noisy line (−35 dB) | 240 of 240 | 12 ms | 19 ms |

Real voices are messier than synthetic ones, so treat these as best-case figures and check the timeline against what you hear.

## Privacy

- **Your recordings never leave your device.** The browser decodes and analyses the audio itself. Nothing is uploaded, with or without an account.
- **Accounts are optional.** Anyone can measure a call without signing in.
- **Only what you save is stored.** With an account, pressing **Save report** stores the results (file name, turn timings, figures, verdict and settings), never the audio. You can delete any report, or your whole account, at any time.
- **Usage is counted anonymously.** Each measurement adds an anonymous count (call length, number of turns, median and verdict, with a random browser ID) so we know how the tool is used. No file names, no audio.

## What it can't see

- **It hears what the recording heard.** Recorded at your server, the network delay to the caller isn't included. Record on the caller's side for the full figure.
- **Deciding the caller has finished takes time.** That delay is real silence callers hear, so it's counted.
- **Hold music and fillers** such as "one moment" count as the agent speaking.
- **Very noisy lines**, with noise within about 30 dB of the voice, can split or merge utterances. Raise the speech threshold in *Measurement settings*, then check the timeline.

## Questions

**Is it free?** Yes. turngap is free to use and open source.

**Do I need an account?** No. An account only lets you save reports and open them later.

**Can I use it on my phone?** Yes. The whole tool works in a mobile browser.

**Can I measure many calls at once?** The website measures one call at a time. For batch runs and CI there's a command-line version; see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

**My report says no turns were found.** The caller is probably on the other channel. Press **Swap caller and agent**, or lower the speech threshold for quiet recordings.

## Architecture

turngap is a static page. All audio analysis runs in the browser. The optional Supabase backend only ever receives the results you choose to save, plus an anonymous usage count. The Python CLI runs the same algorithm, and CI checks that the two give identical results.

```mermaid
flowchart LR
    subgraph Browser["Your browser · static page on GitHub Pages"]
        direction TB
        A["Call recording<br/>WAV · MP3 · M4A · OGG · WebM · FLAC"] --> B["Decode audio<br/>Web Audio API"]
        B --> C["Split caller and agent<br/>stereo channels or two files"]
        C --> D["Speech detection<br/>20 ms frames · adaptive noise floor"]
        D --> E["Turn analysis<br/>gaps · p90/p95 · jitter · overlaps · yields"]
        E --> F["Report<br/>verdict · timeline · turn table<br/>copy / export JSON · CSV"]
    end

    subgraph Supabase["Supabase · optional"]
        direction TB
        G["Auth<br/>email + password · SMTP reset"]
        H[("Postgres<br/>saved reports · usage counts<br/>row-level security")]
        I["Admin console<br/>is_admin() checked in Postgres"]
        G --> H --> I
    end

    subgraph Tooling["Developer tooling"]
        direction TB
        J["Python CLI · src/turngap<br/>same algorithm · numpy"]
        K["GitHub Actions<br/>pytest · JS-vs-Python crosscheck<br/>RLS + browser e2e tests"]
        L["GitHub Pages deploy"]
        J --> K --> L
    end

    F -- "Save report (signed in)<br/>results only, never audio" --> H
    E -. "anonymous count" .-> H
    L -. "serves" .-> Browser
```

| Part | Where | What it does |
| --- | --- | --- |
| `web/src/core.js` | Browser | Speech detection, turn finding, statistics and verdict |
| `web/src/page.html` | Browser | The interface: upload, settings, report, timeline |
| `web/src/account.js` | Browser | Optional sign-in, saved reports and admin console, through `supabase-js` |
| `supabase/migrations/` | Supabase | Tables, row-level security policies and the RPC functions the page calls |
| `src/turngap/` | Your machine | The reference Python implementation and CLI for batch runs and CI |
| `web/build.py` | CI | Inlines the JS into a single `index.html` and injects Supabase config when it is set |
| `.github/workflows/ci.yml` | GitHub | Tests on Python 3.10 to 3.13, cross-checks JS against Python, builds and deploys |

## For developers

The command-line tool, how the analysis works, building and hosting the site, connecting accounts and running the tests are in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Licence

turngap is open source under the [MIT licence](LICENSE).

Built by [Farooq Shabbir](https://www.linkedin.com/in/farooqshabbir). [Portfolio](https://farooqshabbir.online)
