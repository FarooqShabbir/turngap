# turngap for developers

Everything behind [the turngap website](https://farooqshabbir.github.io/turngap/): the Python command-line tool, the website build, optional accounts on Supabase, and the tests. If you only want to measure a call, use the website; nothing here is needed.

- [Command-line tool](#command-line-tool)
- [Build and host the website](#build-and-host-the-website)
- [Accounts and the admin console](#accounts-and-the-admin-console-optional)
- [How it works](#how-it-works)
- [Development](#development)

## Command-line tool

The same analysis as the website, for batch runs and CI.

### Install

```bash
pip install "git+https://github.com/FarooqShabbir/turngap"            # core: numpy only
pip install "turngap[plot] @ git+https://github.com/FarooqShabbir/turngap"   # + timeline images
```

Reads PCM WAV out of the box. For MP3 and other formats, have `ffmpeg` on your PATH (or install `turngap[audio]`).

### Use

```bash
# Stereo recording, caller on channel 0 (the default)
turngap call.wav

# Caller is on channel 1 instead
turngap call.wav --caller-channel 1

# Every turn, plus a timeline image and a CSV
turngap call.wav --turns --plot timeline.png --csv turns.csv

# Two separate recordings that start at the same moment
turngap --caller caller.wav --agent agent.wav

# Rank several agents by median gap
turngap calls/*.wav --summary

# Machine-readable output
turngap call.wav --json
```

No recording handy? Generate a synthetic call with known gaps and check the tool against it:

```bash
turngap demo demo.wav --gaps 600,900,1400
turngap demo.wav --turns
```

With `--plot`, the tool draws the call as a timeline, with every gap labelled:

![Timeline image from the command-line tool: caller and agent speech in two lanes, each gap labelled in milliseconds](demo-timeline.png)

## Build and host the website

`web/dist/` is the whole tool as a static site: drop in a recording and get the same report, timeline and per-turn table. Analysis runs in JavaScript on the visitor's device; recordings are never uploaded. Build it with `python web/build.py` (it inlines `web/src/core.js` and `web/src/account.js` into `web/src/page.html`).

Host it anywhere that serves static files. The CI workflow deploys it to GitHub Pages on every push to `main` once the tests pass (enable Pages with "GitHub Actions" as the source in the repo settings). To use your own domain, add it under Settings → Pages and point a CNAME record at `<user>.github.io`.

The JavaScript port is checked against this Python package in CI: `web/test/crosscheck.mjs` analyses the same 40 recordings with both and fails if any turn differs by more than 2 ms.

## Accounts and the admin console (optional)

With a Supabase project connected, visitors can create an account, save reports and open them later. The audio still never leaves the device; only the computed results are stored, and only when someone presses **Save report**. Anyone can still measure without signing in.

The admin signs in on the same form as everyone else. There is no admin URL: the database checks whether the signed-in, confirmed email is on the admin list, and if so the page shows the console instead of the tool (usage figures, daily activity, verdict mix, the people table with disable and delete, and the latest saved reports). The admin list lives in a table that browsers can't read, so there is no admin email or password anywhere in the page.

### Set it up

1. **Create a Supabase project** at supabase.com. Pick a region near your users.
2. **Run the migration.** In the SQL editor, paste and run `supabase/migrations/20261123000000_accounts.sql` (or `supabase db push` with the Supabase CLI).
3. **Name the admin.** In the SQL editor:
   ```sql
   insert into private.admin_emails (email) values ('you@yourdomain.com');
   ```
   Then create that account: either sign up on the site and confirm the email, or add it under Authentication → Users → Add user with "Auto confirm" ticked. An email on the list only becomes admin once it's confirmed.
4. **Set up email.** In the dashboard's Authentication settings, enable custom SMTP with any provider (Resend, Brevo, Postmark, Amazon SES, Gmail with an app password). Without it, Supabase only delivers auth emails to your own team, so confirmation and reset emails won't reach real users. Custom SMTP starts at 30 emails an hour; raise it under Authentication → Rate Limits if you expect more sign-ups.
5. **Point Supabase at your site.** Under Authentication → URL configuration, set Site URL to your site's address (`https://farooqshabbir.github.io/turngap/`, or your own domain) and add the same address to the redirect URLs (add `http://127.0.0.1:54321/` too if you test locally against the real project). Keep "Confirm email" on under Authentication → Sign In / Providers → Email, and set the minimum password length to 8.
6. **Give the build your project.** In the GitHub repo, Settings → Secrets and variables → Actions → Variables, add `SUPABASE_URL` (the Project URL from Project Settings → API) and `SUPABASE_ANON_KEY` (the `anon` public key, or the newer publishable key). The anon key is meant to be public; all access is enforced by row-level security. Never put the `service_role` key anywhere in this repo. Push to `main` and the deploy job builds with accounts on.

To build locally with accounts: `SUPABASE_URL=... SUPABASE_ANON_KEY=... python web/build.py`. Without both variables the site builds as the plain tool.

### What's stored

| Table | Contents | Who can read it |
|---|---|---|
| `profiles` | email, joined, last seen, disabled | the user (own row), the admin |
| `reports` | saved results: file name, turns, speech timings, stats, verdict, settings | the user (own rows), the admin (summary) |
| `usage_events` | one row per measurement: source, length, turns, median, verdict, random browser id; no file name | the admin, as totals |
| `private.admin_emails` | admin email(s) | nobody through the API |

Disabling an account from the console also bans it in Supabase Auth, so sign-in and token refresh are refused. Deleting removes the account and its reports; its anonymous measurement counts stay in the totals.

### Run it locally

`dev/serve.sh` starts local Postgres with a Supabase-compatible `auth` schema, applies the migration, makes `admin@turngap.test` the admin and serves the site with a small stand-in for Supabase Auth and the RPC API at http://127.0.0.1:54321. Confirmation and reset emails print in the terminal and at `/dev/mail`. It's for development only; production talks to Supabase.

Tests: `pytest supabase/tests` checks row-level security, privilege escalation, the admin gate, bans and rate caps against real Postgres (`dev/db.sh reset` first). `python web/test/accounts_e2e.py` drives the real supabase-js in Chromium through guest use, sign-up and email confirmation, saving and deleting reports, password reset, the admin console, disabling and deleting a user, and a file name built to inject HTML.

## How it works

1. Each channel is cut into 20 ms windows, stepped every 10 ms, and the loudness of each window is measured.
2. The channel's noise floor is estimated (10th-percentile loudness). Windows more than 15 dB above it are speech.
3. Speech windows become utterances. Pauses shorter than 250 ms stay inside one utterance; blips shorter than 80 ms are dropped.
4. Every agent utterance that follows a caller utterance (with no agent speech in between) is one turn. The gap is the agent's start minus the caller's end.

All of it is plain numpy: no model downloads, no cloud calls, and your recordings never leave your machine.

On noisy lines, where speech is less than 30 dB above the noise, the threshold moves to halfway between the noise floor and the speech level, so quieter syllables aren't lost.

### Accuracy

Measured on 240 synthetic turns per row (30 calls × 8 turns, gaps from 300 to 2,500 ms):

| Background noise | Turns found | Median error | 95th percentile error |
| --- | --- | --- | --- |
| -60 dBFS (clean line) | 240 / 240 | 4 ms | 11 ms |
| -45 dBFS | 240 / 240 | 5 ms | 12 ms |
| -40 dBFS | 240 / 240 | 8 ms | 16 ms |
| -35 dBFS (noisy line) | 240 / 240 | 12 ms | 19 ms |

At -30 dBFS and noisier, loudness alone stops separating speech from noise. Use `--vad webrtc` (`pip install "turngap[webrtc] @ git+https://github.com/FarooqShabbir/turngap"`) or clean the audio first. Synthetic speech is simpler than real voices, so treat these as best-case figures and spot-check real recordings with `--plot`.

## Development

```bash
pip install -e ".[dev]"
pytest
```

Web and accounts checks:

```bash
python web/test/make_fixtures.py /tmp/fixtures && node web/test/crosscheck.mjs /tmp/fixtures   # JS matches Python
dev/db.sh reset && pytest supabase/tests                                                   # database rules
dev/serve.sh &  python web/test/accounts_e2e.py                                            # browser flows
```
