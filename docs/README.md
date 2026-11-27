# Naveen Daily Shorts documentation

This folder describes how the pipeline in [coolnaveen99/naveen-daily-shorts](https://github.com/coolnaveen99/naveen-daily-shorts) actually works. It was written from the code, not from memory. If a constant or step below disagrees with a file, trust the file.

The pipeline posts to [Naveen Daily](https://www.youtube.com/@naveendailyofficial) (`UCi6N4zCZHPny7yLd3TnGTag`). It runs on GitHub Actions. Each run tries to publish **one** video: either a vertical Short or the day's long 16:9 tutorial.

## Start here

| If you want to… | Read |
|---|---|
| See the end-to-end flow | [architecture.md](architecture.md) |
| Look up a file or function | [modules.md](modules.md) |
| Change a cap, schedule, or secret name | [configuration.md](configuration.md) |
| Run a job, add topics, or set up a machine | [usage.md](usage.md) |
| Understand `posted.csv`, state, and topic JSON | [data-files.md](data-files.md) |
| Fix a skip, a private upload, or a confusing log | [troubleshooting.md](troubleshooting.md) |
| Renew an expired YouTube refresh token | [youtube-token-renewal.md](youtube-token-renewal.md) |
| See what changed, by date | [changelog.md](changelog.md) |

The root [README](../README.md) still has the one-time YouTube / Gemini setup and a short overview.

## What a typical IST day looks like

1. After **7:00 AM IST**, eligible runs upload up to **5 long tutorials first** (about 7–14 minutes, 1920×1080). Shorts wait until those are done.
2. Then runs can upload up to **10 Shorts** (tutorials and news, mixed about 70 / 30). The daily total cap is 15.
3. The hard total is **6 uploads per IST day**. Uploads must be at least **25 minutes** apart.
4. If YouTube returns `uploadLimitExceeded`, `quotaExceeded`, or `dailyLimitExceeded`, later runs skip for about **12 hours**.

## Rules worth remembering

- Do not put API keys or tokens in the repo. Secret **names** are listed in [configuration.md](configuration.md); never commit values.
- Leave `tools/apps_script_timer.gs` uncommitted if it is sitting in your clone. It is a local helper, not part of the tracked tree.
- Topics in `data/tutorials.json` and `data/long_topics.json` are the backlog. Add new ones at the end. They are marked used only after a real upload.
- Tutorial and long-video steps come only from official docs fetched during the run. Commands that are not in those docs are dropped.
