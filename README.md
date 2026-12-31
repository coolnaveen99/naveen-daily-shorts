# Naveen Daily Shorts

A free, scheduled pipeline that posts one YouTube Short at a time to
[Naveen Daily](https://www.youtube.com/@naveendailyofficial)
(`UCi6N4zCZHPny7yLd3TnGTag`).

It runs on GitHub Actions, not on a bot. An Apps Script timer starts a run
twice an hour between **7:10 AM and 9:40 PM IST** (at :10 and :40). A cheap
slot check runs before ffmpeg and pip, so gap/cap/quiet-hour misses do not
install tools. Each IST day it posts up to
**5 long 16:9 tutorials first** (eligible runs from 00:01 IST), then up to
**10 Shorts**, for a total cap of **15**,
with at least **25 minutes** between uploads. Each run picks a fresh official-source story, writes a script,
speaks it with an Indian English voice, renders the branded video, uploads
it, and adds it to the matching playlist. Before each upload the file is
checked (video + audio, sane duration) and the channel's recent uploads are
listed with a cheap `playlistItems` call. If that exact title is already
there, the file is not sent again.

Themes rotate in a round-robin across all 11 news playlists so the same
playlist is never used twice in a row, and every playlist gets Shorts over
the days. **Ride Diaries** is Naveen's personal bike content and is never
used for auto-posted news.

| Theme     | Playlist              | Colours |
|-----------|-----------------------|---------|
| TECH      | Tech & AI News        | Navy `#0A1F44` → `#1565C0`, accent `#FF8F00` |
| CAREER    | Career & Jobs         | Brown `#3E2723` → `#E65100`, accent `#FFD180` |
| AI        | AI Builds & Tools     | Purple `#4A148C` → `#C2185B`, accent `#00E5FF` |
| SECURITY  | Cybersecurity         | `#0B0F1A` → `#1A237E`, accent `#00B8D4` |
| MOBILE    | Mobile & Gadgets      | Teal `#004D40` → `#00C853`, accent `#FFD600` |
| SPACE     | Space & Science       | `#070B1A` → `#2E86AB`, accent `#F4D35E` |
| QUICK     | Quick Takes           | `#111111` → `#37474F`, accent `#FF1744` |
| EV        | EV & Auto Tech        | `#0A192F` → `#00838F`, accent `#FF6D00` |
| GAMING    | Gaming News           | `#B71C1C` → `#311B92`, accent `#76FF03` |
| APPS      | Apps & Social Media   | `#AD1457` → `#FF6F00`, accent `#40C4FF` |
| UPCOMING  | Upcoming Launches     | `#140A2E` → `#F9A825`, accent `#FFF59D` |

Mobile & Gadgets covers phones plus wearables, laptops, audio and smart home.
Upcoming Launches covers upcoming phones, gadgets, laptops, wearables,
consoles and cars/EVs (launch dates, official teasers, confirmed specs).
Leaks and rumours must be labelled **reportedly** in the title and script,
never stated as fact.

Videos are 1080×1920, 30 fps, H.264, about 25–45 seconds (max 60). There is
no music, no logos from other brands, and no game or trailer footage — only
text-led graphics on a brand-navy canvas in Layout A (split-stage command deck). A cartoon presenter (seven characters rotating equally — saree teacher, young tech teacher, and five college women — with Indian English voices) stands in the upper band; there are no background photos. Titles, the terminal/step card and captions sit on the navy canvas. On-screen text stays out of YouTube's overlays (top 15%, right 15%, bottom 25%).

This repository is private. Do not put API keys or tokens in the code.

## Documentation

Granular, code-backed docs live in [`docs/`](docs/README.md):

- [Architecture](docs/architecture.md) — end-to-end flow (timer → script → render → upload)
- [Modules](docs/modules.md) — every file, with functions and inputs/outputs
- [Configuration](docs/configuration.md) — caps, schedule, secret names, workflow inputs
- [Usage](docs/usage.md) — local setup, tests, manual runs, adding topics, token refresh
- [YouTube token renewal](docs/youtube-token-renewal.md) — expired refresh token, Testing vs Production, how to renew
- [Data files](docs/data-files.md) — `posted.csv`, `state.json`, topic backlogs
- [Troubleshooting](docs/troubleshooting.md) — skips, private uploads, how to read logs
- [Changelog](docs/changelog.md) — dated history from git

## One-time setup (about 20 minutes)

Do these steps on your computer. You only need to do them once.

### 1. Get a free Gemini key

1. Open [Google AI Studio](https://aistudio.google.com/apikey).
2. Create an API key and copy it. You will save it as `GEMINI_API_KEY`.

### 2. Create a Google Cloud project and turn on the YouTube API

1. Open [Google Cloud Console](https://console.cloud.google.com/) and sign
   in with `tnavkum@gmail.com`.
2. Create a project, for example `naveen-daily-shorts`.
3. Go to **APIs & Services → Library**, search for **YouTube Data API v3**,
   and click **Enable**.

### 3. Set up the OAuth consent screen

1. Go to **APIs & Services → OAuth consent screen**.
2. Choose **External** and continue.
3. App name: `Naveen Daily Shorts`. Add your email as the support and
   developer contact.
4. You can skip optional scopes and branding for now.
5. Under **Test users**, add `tnavkum@gmail.com`.
6. Save and go back to the dashboard.

Until Google verifies the app (not required for your own test user), only
test users can sign in.

### 4. Create a Desktop OAuth client

1. Go to **APIs & Services → Credentials → Create credentials → OAuth client ID**.
2. Application type: **Desktop app**. Name it `Naveen Daily Shorts desktop`.
3. Download the JSON file. Keep it on your computer; never commit it.

### 5. Get a refresh token

On your computer, in a clone of this repo:

```bash
python3 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python tools/get_refresh_token.py /path/to/client_secret.json
```

A browser window opens. Sign in with the Google account that owns the
**Naveen Daily** channel and click **Allow**. The script prints three
values: `YT_CLIENT_ID`, `YT_CLIENT_SECRET` and `YT_REFRESH_TOKEN`.

If no refresh token is printed, go to
[Google Account permissions](https://myaccount.google.com/permissions),
remove "Naveen Daily Shorts", and run the script again.

### 6. Add four GitHub secrets

In this repo open **Settings → Secrets and variables → Actions → New
repository secret**, and add:

| Secret             | Value                                      |
|--------------------|--------------------------------------------|
| `GEMINI_API_KEY`   | The key from step 1                        |
| `YT_CLIENT_ID`     | Printed by `get_refresh_token.py`          |
| `YT_CLIENT_SECRET` | Printed by `get_refresh_token.py`          |
| `YT_REFRESH_TOKEN` | Printed by `get_refresh_token.py`          |

### 7. Turn the workflow on

Open the **Actions** tab and enable workflows if GitHub asks you to. Click
**Naveen Daily Shorts → Run workflow** to try one Short by hand. After that,
the schedule takes over (at :17 and :47 past the hour, 7:17 AM–10:47 PM IST).

Each successful upload is appended to `data/posted.csv` and committed back
to this repo so the same story is not used twice. If YouTube returns
`uploadLimitExceeded` or `quotaExceeded`, the run exits 0 and writes
`data/state.json` so later runs skip until the block expires (about 12 hours).

## Limits you should know

- **Default YouTube API quota is 10,000 units a day.** Each upload costs
  1,600 units, so you get about **6 uploads a day** until Google raises the
  quota. The workflow will still try up to 10, but later ones will fail once
  the quota is used. Request a higher quota with the
  [YouTube API Services form](https://support.google.com/youtube/contact/yt_api_form)
  (choose a quota increase for YouTube Data API v3). Approval can take days
  or weeks, and is not guaranteed.
- **Unaudited API projects often upload as private.** Until Google completes
  a compliance audit of the project, new videos may be locked as private
  even if the pipeline asked for public. Use the same
  [YouTube API Services form](https://support.google.com/youtube/contact/yt_api_form)
  to request an audit. Until then, open YouTube Studio after a run and set
  the new Short to Public yourself if it landed as private.

## How a run works

1. `pipeline/pick_story.py` reads official RSS feeds for the next theme,
   picks the freshest item from the last 24 hours that is not already in
   `data/posted.csv` (same URL, including tracking-stripped URLs, or a very
   similar title), and asks Gemini (no search tools) to write an original
   script from that item's title, summary and link. It tries
   `gemini-3.8-flash`, then `gemini-3.5-flash`, then `gemini-3.1-flash-lite`,
   two attempts each, then any other free flash model from `list_models()`.
   Upcoming and Career items are keyword-filtered (launches/teasers/leaks,
   or hiring/layoffs). If a feed is empty, it rotates to the next theme.
   If nothing new is found, the run stops cleanly.
2. `make_short.py` speaks the script with the presenter's Indian English
   Edge TTS voice (Neerja or NeerjaExpressive for the women, Prabhat for the young
   teacher) and renders a vertical Short. Presenters rotate equally across all
   seven characters each video; saree and young also rotate outfits. The first line is a punchy hook. When a result line
   is available the first ~2 seconds open on that outcome in the terminal
   card (WATCH THIS); otherwise the hook question is shown. Word-synced
   captions are 2–3 word ALL CAPS. The host stands in the former photo-card
   band; there are no background photos. There is no music.
3. `pipeline/upload.py` uploads it with category "Science & Technology",
   language `en`, not made for kids, a keyword-first title under 60 characters,
   `#Shorts` in the description, the matching playlist, and a top-level comment
   with a question plus the playlist link (pinning is manual). Comments need
   the `youtube.force-ssl` scope; until the next re-auth they soft-skip with
   `needs force-ssl scope`. Then it appends a row to `data/posted.csv`.

To render a sample on your computer without uploading:

```bash
python -m pipeline.run --script tests/sample_short.json --skip-upload
```

## If something breaks

- A run is skipped (exit 0) when the day's cap (10 Shorts / 5 long videos / 15 total) is already in
  `posted.csv`, when a Short was posted in the last 25 minutes, when
  `data/state.json` still has an active YouTube upload/quota block, or when
  no fresh official story is left.
- Two runs never overlap: the workflow uses a concurrency group.
- `uploadLimitExceeded` (the channel's own daily cap) and `quotaExceeded`
  (API quota) are not treated as failures. Later scheduled runs skip until
  the block in `data/state.json` expires.
- If the log says `YouTube refresh token expired - re-run tools/get_refresh_token.py`,
  the OAuth refresh token has lapsed (Testing apps expire after 7 days).
  Follow [docs/youtube-token-renewal.md](docs/youtube-token-renewal.md).
- Other YouTube permission or sign-in errors: check the Actions log, the
  four secrets, and the API quota in Google Cloud Console.

## Tutorial mode (added 2026-11-19)

Each IST day the scheduler now alternates **T, T, N, T, T, N, ...** (about 70%
evergreen how-to tutorials, 30% news), based on what was actually posted today.
News still rotates themes and never repeats the last news theme.

- Backlog: `data/tutorials.json` (topic, playlist, official source URL(s),
  series, brand logo, `used`/`used_date`). Topics are taken in order, never the
  same category twice in a row, and marked used only after a real upload.
  A warning is logged when fewer than 5 remain. Add new topics at the end.
- Grounding: the official source is fetched during the run (`pipeline/docfetch.py`)
  and is the only text Gemini sees. Every on-screen command must appear in that
  text or it is dropped; two invented commands reject the script. If no source
  can be fetched the topic is skipped (up to 3 tried), then the run falls back to news.
- Render: Layout A on the TUTORIAL theme (brand green, no HOW-TO tag). A result-first
  hook when the script has a result line, the alternating cartoon presenter in the
  mid band (no background photos), numbered steps with the exact command in a monospace
  terminal card (or a numbered pill + 1-line action for non-CLI steps), and a short
  spoken subscribe CTA that names Naveen Daily.
- Logos: unmodified official logos in `assets/logos/` (sources in
  `assets/logos/ATTRIBUTION.md`); `logo_url` is downloaded only if the file is
  missing; on any failure the Short renders without a logo. `image_urls` may list
  official product screenshots only.
- Description (tutorials and news): numbered steps/key points, exact commands in
  plain text, official source link(s), logo credit + no-affiliation note,
  10-15 hashtags with `#Shorts` first. Clamped to 4900 chars; tags to 480 chars.
- Playlist: put the ID of a new "How-To Tutorials" playlist under `how_to` in
  `data/playlists.json`. Until then tutorials go to their topic playlist
  (AI Builds & Tools for AI/dev, Quick Takes for Windows, Mobile & Gadgets,
  Cybersecurity, Career & Jobs). Once set, tutorials go to How-To Tutorials and
  also their topic playlist.

Manual runs: `python -m pipeline.run --skip-upload --mode tutorial` or
`--tutorial ollama-quickstart`; the workflow has `mode` and `tutorial` inputs.

## Long videos (added 2026-11-22)

One long-form tutorial (16:9, 1920x1080, ~8-12 min so mid-roll ads are possible
once monetized) goes out per IST day, on the first eligible run after 7 AM IST.
Shorts are capped at 5 a day, so the channel posts about 6 videos a day (it hit
YouTube's new-channel rolling 24h upload limit at 9-10). Both kinds share the
25-minute gap and the `uploadLimitExceeded`/`quotaExceeded` block in `data/state.json`.

- Backlog: `data/long_topics.json` (title, category, 2-4 official doc URLs,
  brand, logo, hashtags). Topics are never reused; a warning is logged when
  fewer than 4 remain. Add new topics at the end.
- Script: `pipeline/long_video.py` fetches all official docs and asks Gemini
  (free flash models, same failover as Shorts) for 5-9 chapters of 2-4 steps,
  common mistakes and a recap (900-1900 spoken words). Commands not found
  verbatim in the docs are dropped; too many drops reject the script.
- Render: `make_long.py` speaks each slide with edge-tts (voice, layout,
  palette, intro and outro lines vary per topic), draws a chapter rail, step
  text and the verified command on a real photo background, burns in
  word-timed captions and a progress bar, and writes a 1280x720 thumbnail.
  An 11-minute video renders in about 2-3 minutes and is ~30 MB.
- Upload: the description gets chapter timestamps (00:00 first, >=10 s each),
  commands, official sources, image credits and hashtags (no #Shorts). The
  custom thumbnail is set with `thumbnails.set`; if YouTube refuses it (channel
  not eligible, rate limit) the run carries on without it.
- Dedup (`pipeline/dedup.py`): same source URL, near-identical title, or high
  keyword overlap blocks a Short for 60 days and a long video forever. A
  tutorial Short on a topic a long video already covered is allowed only as a
  teaser: its description starts with "Full step-by-step video: <link>".

Manual run: **Actions -> Naveen Daily Shorts -> Run workflow**, mode `long`
(optionally `long_topic`), or locally
`python -m pipeline.run --mode long --skip-upload`.
