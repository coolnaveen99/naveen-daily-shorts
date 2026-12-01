# How to use the pipeline

This page covers local setup, tests, manual runs, adding topics, changing caps, refreshing the YouTube token, and the optional Apps Script timer.

## Local setup

You need Python 3.12 (the workflow uses 3.12), ffmpeg, and a clone of this repo. From the repo root:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
ffmpeg -version                    # must be on PATH
```

For a dry render you only need that. For a run that writes a new script, export `GEMINI_API_KEY` in your shell (do not write the value into a file that might be committed). For an actual upload, also export `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, and `YT_REFRESH_TOKEN`. `.gitignore` already ignores `.env`, `.secrets/`, and `client_secret.json`.

## Run the tests

From the repo root, with the venv created:

```bash
.venv/bin/python -m unittest discover -s tests
```

These are unit tests (skip gates, dedup, Gemini failover, tutorials, growth, long-video caps). They do not call YouTube or Gemini and do not need secrets. Run them after any cap, schedule, or picker change.

## Dry run (render only)

`--skip-upload` skips the YouTube call, the 25-minute gap, and the 12-hour block. Daily caps still apply. Nothing is appended to `posted.csv`.

```bash
# Existing sample Short (safe; it is marked not for upload)
.venv/bin/python -m pipeline.run --script tests/sample_short.json --skip-upload

# Let auto mode pick (needs GEMINI_API_KEY; may try a long video after 7 AM IST)
.venv/bin/python -m pipeline.run --skip-upload

# Force a tutorial Short, or a specific backlog id
.venv/bin/python -m pipeline.run --mode tutorial --skip-upload
.venv/bin/python -m pipeline.run --tutorial ollama-quickstart --skip-upload

# Force news, optionally a theme
.venv/bin/python -m pipeline.run --mode news --skip-upload
.venv/bin/python -m pipeline.run --mode news --theme MOBILE --skip-upload

# Force the daily long tutorial, or a specific long topic id
.venv/bin/python -m pipeline.run --mode long --skip-upload
.venv/bin/python -m pipeline.run --mode long --long-topic long-ollama-complete --skip-upload
```

Outputs land in `out/` (gitignored). Intermediate audio and slides land in `work/` (also gitignored).

You can also call the pieces directly:

```bash
.venv/bin/python -m pipeline.pick_story --theme AI --out work/story.json
.venv/bin/python -m pipeline.tutorials --topic ollama-quickstart --out work/tut.json
.venv/bin/python -m pipeline.long_video --topic long-ollama-complete --out work/long.json
.venv/bin/python make_short.py work/tut.json --out-dir out --work-dir work
.venv/bin/python make_long.py work/long.json --out-dir out --work-dir work
```

## Manual run from GitHub Actions

1. Open the repo on GitHub → **Actions** → **Naveen Daily Shorts**.
2. Click **Run workflow**.
3. Optionally set:

   - `mode`: `auto` (default), `tutorial`, `news`, or `long`
   - `theme`: a news theme key, for example `TECH`
   - `tutorial`: an id from `data/tutorials.json`
   - `long_topic`: an id from `data/long_topics.json`
   - `skip_upload`: tick this to render only

4. Run the workflow. Watch the log for `Picked`, `Rendered`, `UPLOAD_OK`, or `SKIP:`.

The job will still try to commit any `data/` changes at the end, including a state-only commit.

## Manual run from the `gh` CLI

You need `gh` authenticated to this repo (`gh auth status`).

```bash
# Auto (same as the timer): one Short or the morning long video
gh workflow run "Naveen Daily Shorts" --repo coolnaveen99/naveen-daily-shorts

# Render only
gh workflow run "Naveen Daily Shorts" --repo coolnaveen99/naveen-daily-shorts \
  -f mode=auto -f skip_upload=true

# Force a long video, optionally a topic
gh workflow run "Naveen Daily Shorts" --repo coolnaveen99/naveen-daily-shorts \
  -f mode=long
gh workflow run "Naveen Daily Shorts" --repo coolnaveen99/naveen-daily-shorts \
  -f mode=long -f long_topic=long-git-essentials

# Force a tutorial Short
gh workflow run "Naveen Daily Shorts" --repo coolnaveen99/naveen-daily-shorts \
  -f mode=tutorial -f tutorial=lm-studio-api

# Force news in one theme
gh workflow run "Naveen Daily Shorts" --repo coolnaveen99/naveen-daily-shorts \
  -f mode=news -f theme=SECURITY
```

Then:

```bash
gh run list --repo coolnaveen99/naveen-daily-shorts --workflow "Naveen Daily Shorts" --limit 5
gh run view <id> --repo coolnaveen99/naveen-daily-shorts --log | rg "SKIP|Today|youtu|UPLOAD_OK|Picked|Rendered"
```

## Add tutorial or long topics

Add new objects at the **end** of the `topics` array. Do not reuse an id that is already in the file. Leave `used` false (or omit it). Topics are marked used only after a successful upload.

### Short tutorials — `data/tutorials.json`

Required and commonly used fields:

| Field | Purpose |
|---|---|
| `id` | Stable slug, for example `android-find-hub`. Used as `--tutorial` / the workflow `tutorial` input. |
| `title` | YouTube title (the growth helper may trim it to 60 characters). |
| `category` | Rotation group: `local-ai`, `ai-tools`, `dev`, `pc`, `phone`, `security`, `career`. The picker avoids the same category twice in a row. |
| `playlist` | Channel playlist title, for example `AI Builds & Tools`. |
| `series` | On-screen series name, for example `AI in 60s`. |
| `sources` | Official doc URLs. Steps are written only from these pages. |
| `brand` | Tool name, used in credits and the logo badge. |
| `logo_file` | Path to a committed official logo under `assets/logos/`. |
| `logo_url` | https URL used only if `logo_file` is missing. |
| `image_urls` | Optional official product screenshots only. |
| `hashtags` | Topic hashtags (the pipeline also adds `#Shorts` and `#naveendaily`). |
| `anchor` | Optional. If set, `docfetch` starts the text window near this phrase. |
| `used` / `used_date` / `video_url` | Filled in after upload. Set `used` to `false` only if you intentionally want the topic reused. |

The file's `_note` field says the same: steps come only from the fetched official source; logos must be unmodified official artwork (see `assets/logos/ATTRIBUTION.md`).

A warning is printed when fewer than 5 unused Short tutorial topics remain.

### Long tutorials — `data/long_topics.json`

| Field | Purpose |
|---|---|
| `id` | Stable slug, for example `long-ollama-complete`. Used as `--long-topic`. |
| `title` | Video title (max 100 characters in the script). |
| `category` | Same idea as Shorts; also `office` is used here. |
| `playlist` | Defaults to `AI Builds & Tools` if omitted. |
| `brand` | Tool name. |
| `logo_file` | Official logo path. |
| `keywords` | Extra search tags and image-search hints. |
| `sources` | Two to four official doc URLs is the usual pattern. |
| `hashtags` | Topic hashtags (**no** `#Shorts`). |
| `used` / `used_date` / `video_url` | Filled in after upload. |

A warning is printed when fewer than 4 unused long topics remain. Prefer a topic that is not a near-duplicate of an existing long video (same sources or a very similar title).

After editing JSON, it is worth running the unit tests and checking that the file still parses:

```bash
.venv/bin/python -c "import json,pathlib; json.loads(pathlib.Path('data/tutorials.json').read_text()); json.loads(pathlib.Path('data/long_topics.json').read_text()); print('ok')"
.venv/bin/python -m unittest discover -s tests
```

## How-To playlist

`data/playlists.json` has a `how_to` section with `"How-To Tutorials": ""`. Until that ID is filled in, tutorial Shorts go to their topic playlist (for example AI Builds & Tools). After you create the playlist on YouTube and paste its ID, tutorials go to How-To Tutorials and also to their topic playlist (`extra_playlists`).

`Ride Diaries` is listed under `excluded` and is never used for auto-posted news.

## Change caps or the schedule

- Caps, the 7 AM long-video slot, the 25-minute gap, and the 12-hour block: edit `pipeline/common.py` (see [configuration.md](configuration.md)).
- GitHub's sparse backup cron (7:17 AM and 6:17 PM IST): edit `.github/workflows/shorts.yml`.
- Then run `.venv/bin/python -m unittest discover -s tests` and push.

## Refresh the YouTube token

The full steps, including Testing vs Production and the last renewal date, are in [youtube-token-renewal.md](youtube-token-renewal.md).

Testing OAuth apps can expire refresh tokens (often after 7 days). The log will say:

`YouTube refresh token expired - re-run tools/get_refresh_token.py`

On your computer, in a clone of this repo:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python tools/get_refresh_token.py /path/to/client_secret.json
```

Sign in with the Google account that owns Naveen Daily and click Allow. Copy the three printed values into the GitHub secrets `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, and `YT_REFRESH_TOKEN`. If no refresh token is printed, remove “Naveen Daily Shorts” at [Google Account permissions](https://myaccount.google.com/permissions) and run the script again.

Never commit the client secret, the printed token, or anything under `.secrets/`.

The one-time Google Cloud / OAuth consent steps are in the root [README](../README.md).

## Apps Script timer

`tools/apps_script_timer.gs` is a **local, uncommitted** helper. Leave it uncommitted. It is the primary timer: it starts the GitHub workflow every 30 minutes between 7:00 AM and 10:00 PM IST. GitHub also has a twice-daily backup cron (7:17 AM and 6:17 PM IST).

What the script does:

- `runShorts()` checks the current hour in `Asia/Kolkata`. If it is before 7 or 22 or later (10:00 PM IST onward), it returns without calling GitHub.
- Otherwise it POSTs a `workflow_dispatch` to this repo's workflow (ref `main`, no inputs, so `mode` stays `auto`).
- `setup()` deletes existing project triggers and creates a time-based trigger that runs `runShorts` every 30 minutes. The exact minute of the hour depends on when `setup()` was run.

One-time setup (in your Google account, not in this repo):

1. Open [Google Apps Script](https://script.google.com/) and create a project (or open the existing one).
2. Paste the contents of `tools/apps_script_timer.gs`.
3. Project Settings → Script properties → add `GH_TOKEN`. This must be a fine-grained GitHub token with access to **this repo only** and **Actions: Read and write**. Store the token in the Script property, not in the source.
4. Run `setup()` once (authorize the script when asked).
5. Confirm executions in the Apps Script log, and confirm new workflow runs on GitHub.

If a backup cron fires close to an Apps Script dispatch, the concurrency group queues the second run instead of cancelling the first. The second run usually exits at the slot check (25-minute gap or daily cap) without installing ffmpeg or pip.
