# Configuration

All caps and knobs live in code or workflow YAML. Change them in the file named here, then run the tests and commit. This page lists **names** only for secrets — never paste values into the repo.

## Daily caps and timing

Defined in `pipeline/common.py`:

| Constant | Value | Meaning |
|---|---|---|
| `SHORTS_DAILY_CAP` | `10` | Maximum Shorts logged in `posted.csv` for the current IST day. Also exported as `DAILY_CAP` for older callers and tests. |
| `LONG_DAILY_CAP` | `5` | Maximum long videos per IST day. Auto mode posts these first after 7 AM IST. |
| `TOTAL_DAILY_CAP` | `15` | `SHORTS_DAILY_CAP + LONG_DAILY_CAP`. Even if one kind is under its cap, a 16th upload in the same IST day is blocked. |
| `LONG_SLOT_HOUR_IST` | `7` | In `--mode auto`, long videos are eligible on runs where the IST hour is ≥ 7 and today's long count is still under `LONG_DAILY_CAP`. Shorts wait until those longs are done. |
| `MIN_GAP_MINUTES` | `25` | Minimum time between **any** two uploads (Short or long). Shared. Skipped when `--skip-upload` is set. |
| `UPLOAD_BLOCK_HOURS` | `12` | How long later runs skip after `uploadLimitExceeded`, `quotaExceeded`, or `dailyLimitExceeded`. Written to `data/state.json`. |
| `DEDUP_DAYS` | `60` | Default de-duplication window (Short vs Short, and the default for `find_duplicate`). Long videos check **all time**. |
| `IST` | `Asia/Kolkata` | Time zone for “today”, the long-video slot, and log timestamps. |

`can_publish()` applies, in order: the per-kind cap, the total cap of 15, then (unless this is a dry run) the 12-hour block and the 25-minute gap.

The 25-minute gap and the upload block are shared by Shorts and long videos. YouTube's own new-channel rolling 24-hour upload limit is also shared. Bursts of 9–10 a day have already tripped that limit, so a 15/day target may be blocked again; when it is, the 12-hour `upload_blocked_until` backoff still applies.

## Dedup thresholds

In `pipeline/dedup.py` (see also `titles_similar` in `pipeline/common.py`):

| Check | Window | Kinds | Jaccard threshold | Minimum shared stems |
|---|---|---|---|---|
| `short_conflict` | 60 days | Shorts only | 0.6 | 3 |
| `long_conflict` | all time | long only | 0.5 | 2 (default) |
| `long_teaser_of` | all time | long only | 0.5 | 2 |
| News `find_duplicate` in `pick_story` | 60 days | all kinds | 0.6 | 3 |
| `already_posted` (news) | all time | all rows | title similarity 0.75 and ≥ 4 tokens, or a long substring; plus exact URL | — |

Tutorial backlog entries are also skipped forever if any of their `sources` URLs already appear on a Short in `posted.csv`. A Short on a topic a long video already covered is allowed only as a teaser: the description must start with `Full step-by-step video: <link>`.

Same-category tutorials (or long topics) are not used twice in a row when another category is still free.

## Channel and description limits

In `pipeline/common.py` and `pipeline/upload.py`:

| Name | Value |
|---|---|
| `CHANNEL_ID` | `UCi6N4zCZHPny7yLd3TnGTag` |
| `CHANNEL_HANDLE` | `@naveendailyofficial` |
| `CHANNEL_URL` | `https://www.youtube.com/@naveendailyofficial` |
| `MAX_DESCRIPTION` | 4900 characters (YouTube's limit is 5000) |
| `MAX_TAGS_CHARS` | 480 (YouTube's limit is 500) |
| `MAX_HASHTAGS` | 15 (YouTube ignores every hashtag if there are more than 15) |
| `CATEGORY_SCIENCE_TECH` | `"28"` |
| `PRIVACY_STATUS` | `"public"` (unaudited API projects may still be forced to private) |
| `TUTORIAL_TOPIC` | `"TUTORIAL"` (the `topic` column for how-to Shorts) |
| `LONG_TOPIC` | `"LONG_TUTORIAL"` (in `pipeline/long_video.py`) |
| `EXCLUDED_PLAYLISTS` | `{"Ride Diaries"}` — never used for auto-posted news |

Short hashtag helpers: `BROAD_HASHTAGS` and `NEWS_HASHTAGS` (both start with `#Shorts`). Long videos use `long_hashtags()`, which **drops** `#Shorts`.

`THEME_ORDER` (news rotation): TECH, CAREER, AI, SECURITY, MOBILE, SPACE, QUICK, EV, GAMING, APPS, UPCOMING. `GAMING` is skipped while `gaming_enabled` is `false` in `data/settings.json`; that slot goes to `AI`. Flip the flag to `true` to resume gaming news (GTA 6 stays capped at one Short per week).

## Script and render limits

| Area | File | Limits |
|---|---|---|
| Tutorial Short | `pipeline/tutorials.py` | 3–5 steps; hook ≤ 12 spoken words; 45–140 spoken words after finalize; up to 3 topic tries; warn below 5 unused topics |
| News Short | `pipeline/pick_story.py` | RSS items from the last 24 hours; script 55–130 words after finalize |
| Long video | `pipeline/long_video.py` | 5–9 chapters, 2–4 steps each; 900–1900 spoken words; up to 2 topic tries; warn below 4 unused topics |
| Short images | `pipeline/images.py` | 2–4 photos |
| Long images | `pipeline/long_video.py` via `attach_backgrounds` | 5–8 photos |
| Short video | `make_short.py` | 1080×1920, 30 fps |
| Long video | `make_long.py` | 1920×1080, 30 fps; thumbnail 1280×720; 0.45 s gap after each slide |
| Gemini news/tutorials | `pipeline/pick_story.py` | Default models `gemini-3.8-flash`, `gemini-3.5-flash`, `gemini-3.1-flash-lite`; 2 tries each; 45 s timeout |
| Gemini long | `pipeline/long_video.py` | Same models; 180 s timeout |
| YouTube upload retries | `pipeline/upload.py` | Up to 8 retries on HTTP 500/502/503/504 or network errors |
| Job timeout | `.github/workflows/shorts.yml` | `timeout-minutes: 50` |

Optional env `GEMINI_MODELS` (comma-separated) overrides the default Gemini list. Optional `PEXELS_API_KEY` and `PIXABAY_API_KEY` unlock extra stock photo fallbacks; they are not required and are not GitHub secrets in this repo today.

## GitHub secrets (names only)

Set under **Settings → Secrets and variables → Actions**. The workflow passes them as environment variables. Do not put values in code, issues, or this documentation.

| Secret name | Used as | Purpose |
|---|---|---|
| `GEMINI_API_KEY` | `GEMINI_API_KEY` | Google AI Studio key for script writing |
| `YT_CLIENT_ID` | `YT_CLIENT_ID` | OAuth Desktop client id |
| `YT_CLIENT_SECRET` | `YT_CLIENT_SECRET` | OAuth Desktop client secret |
| `YT_REFRESH_TOKEN` | `YT_REFRESH_TOKEN` | Refresh token from `tools/get_refresh_token.py` |

If any of the three `YT_*` names is missing, `youtube_credentials()` exits with `Missing YouTube secrets: …`. If `GEMINI_API_KEY` is missing, news and tutorial picks exit; a long pick raises `SkipLong`.

## Workflow inputs

From `.github/workflows/shorts.yml` `workflow_dispatch`:

| Input | Type | Default | Passed to `pipeline.run` as |
|---|---|---|---|
| `theme` | string | empty | `--theme` (TECH, CAREER, AI, SECURITY, MOBILE, SPACE, QUICK, EV, GAMING, APPS, UPCOMING) |
| `mode` | choice: `auto`, `tutorial`, `news`, `long` | `auto` | `--mode` |
| `tutorial` | string | empty | `--tutorial` (an id from `data/tutorials.json`) |
| `long_topic` | string | empty | `--long-topic` (an id from `data/long_topics.json`) |
| `skip_upload` | boolean | `false` | `--skip-upload` when the value is the string `true` |

Scheduled runs and the Apps Script dispatcher send no inputs, so `mode` is `auto`.


## Schedule

```yaml
on:
  schedule:
    - cron: "31 18 * * *"
    - cron: "47 1,12 * * *"
```

That is 00:01 AM, 7:17 AM and 6:17 PM IST, a backup if the Apps Script timer has stopped. The primary cadence is the Apps Script dispatcher every 30 minutes from 7:00 AM to 10:00 PM IST. To change the backup times, edit this cron, not `LONG_SLOT_HOUR_IST` (that only controls when long videos become eligible).

## How to change caps or the long-video hour

1. Edit the constant in `pipeline/common.py`.
2. Run `.venv/bin/python -m unittest discover -s tests`.
3. Commit and push. The next Actions run picks up the new values. No secret change is needed.

To change the GitHub backup cron, edit `.github/workflows/shorts.yml`. To change the Apps Script window, edit the hour check in the local `tools/apps_script_timer.gs` (hour `< 7` or `>= 22`) and do not commit that file unless you have decided to track it.
