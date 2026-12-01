# Architecture

This page is the end-to-end path of one GitHub Actions run, from the timer that starts it to the commit that records the result.

## Who starts a run

Two triggers can start the workflow named **Naveen Daily Shorts** (`.github/workflows/shorts.yml`):

1. **`workflow_dispatch`.** The primary timer is a local (uncommitted) Google Apps Script at `tools/apps_script_timer.gs`, which dispatches the workflow every 30 minutes between 7:00 AM and 10:00 PM IST (in practice :10 and :40). Manual runs from the Actions UI or `gh` use the same event. See [usage.md](usage.md#apps-script-timer).
2. **GitHub `schedule`.** A sparse backup cron `47 1,12 * * *` (UTC), which is **7:17 AM and 6:17 PM IST**, in case the Apps Script timer has stopped. The old twice-hourly cron was removed because delayed runs still billed a full minute after installing tools for a no-op.

Both paths run the same job. After checkout, the job refreshes `data/posted.csv`, `data/state.json`, `data/tutorials.json` and `data/long_topics.json` from `origin/main` (so a run that was queued behind a long upload still sees that upload). Then `python3 -m pipeline.check_slot` decides whether an upload is possible (cap, 25-minute gap, 7 AM long-video hold, YouTube block). If not, the job exits without ffmpeg or pip. A concurrency group named `naveen-daily-shorts` with `cancel-in-progress: false` means a second run waits; it does not cancel the one already going. The job has a 45-minute timeout and `contents: write` so it can commit `data/` updates.

## End-to-end flow

```mermaid
flowchart TD
  A[Apps Script timer<br/>every 30 min, 7 AM–10 PM IST] -->|workflow_dispatch on main| C[Workflow: Naveen Daily Shorts]
  B[GitHub backup cron<br/>7:17 AM and 6:17 PM IST] -->|schedule| C
  M[Manual Actions UI or gh CLI] -->|workflow_dispatch<br/>optional mode / theme / topic| C

  C --> D0[Checkout]
  D0 --> D1{check_slot: can this slot upload?}
  D1 -->|no| S0[Exit without ffmpeg or pip]
  D1 -->|yes| D[Install ffmpeg and Python 3.12]
  D --> E["python -m pipeline.run"]

  E --> F{can_publish?<br/>daily cap, total cap 15,<br/>25-min gap, 12h block}
  F -->|no| S[Print SKIP and exit 0]
  F -->|yes, long due or mode=long| G[pick_long / existing --script]
  F -->|yes, Short| H[choose_script: auto T,T,N / tutorial / news]

  G --> G1[Dedup long topics forever]
  G1 --> G2[Fetch official docs]
  G2 --> G3[Gemini writes chapters]
  G3 --> G4[Validate; drop unverified commands]
  G4 --> G5[attach_backgrounds: 5–8 photos]
  G5 --> L[make_long.py: TTS, slides, captions, thumbnail]
  L --> U

  H --> H1[Tutorial: unused backlog + 60-day Short dedup]
  H --> H2[News: RSS last 24h + URL / title dedup]
  H1 --> H3[Fetch official docs]
  H2 --> H4[Gemini writes Short script]
  H3 --> H4
  H4 --> H5[attach_backgrounds: 2–4 photos]
  H5 --> R[make_short.py: TTS, 1080x1920 render]
  R --> U

  U[upload.py: YouTube Data API v3] --> P[Append data/posted.csv]
  U --> ST[Update data/state.json last_posted_at]
  U --> BK[Mark topic used in tutorials.json or long_topics.json]
  P --> CMT[Commit changed data files and push]
  ST --> CMT
  BK --> CMT
```

If `--skip-upload` is set (or the workflow input `skip_upload` is true), the run still picks and renders, but it does not call YouTube, does not append `posted.csv`, and skips the 25-minute gap and the upload-block check. The daily caps still apply so a dry run cannot burn through the backlog unnoticed.

## What `pipeline/run.py` decides

`main()` always prints `Naveen Daily Shorts run at <IST timestamp>`.

**Long video first**, when any of these is true:

- `--mode long`
- `--long-topic` is set
- `--script` points at a JSON whose `kind` is `long`
- `--mode auto` with no `--theme`, `--tutorial`, or `--script`, and `long_due()` is true (current IST hour is at least `LONG_SLOT_HOUR_IST` (7), and no long video is in today's `posted.csv`)

It then calls `can_publish(..., kind="long")`. If that is allowed, `run_long()` picks or loads the script, writes it under `work/<slug>.json`, renders with `make_long.py`, rebuilds the description with chapter timestamps, and uploads. If picking fails with `SkipLong`, auto mode falls back to a Short. Forced long mode (`--mode long`, `--long-topic`, or a long `--script`) stops there with exit 0.

**Then a Short**, unless a forced long run already returned. `can_publish(..., kind="short")` is checked. `choose_script()` picks:

- `--tutorial` forces tutorial mode.
- `--theme` with `--mode auto` forces news (so a theme request is honoured).
- `--mode auto` otherwise uses `next_mode()`: about 70% tutorials, 30% news, as the pattern T, T, N, T, T, N based on what was actually posted today. If the tutorial backlog is empty, it picks news.
- A failed tutorial pick (empty backlog or sources down) falls back to news, unless a specific `--tutorial` id was requested.

The Short script is written to `work/<slug>.json`, rendered with `make_short.py`, then uploaded.

## Script, images, voice, render

| Stage | Short (tutorial or news) | Long tutorial |
|---|---|---|
| Writer | Gemini flash models via `pipeline/pick_story.generate_script` | Same failover, 180 s timeout |
| Grounding | Tutorial: official docs from `docfetch`. News: RSS title, summary and link only (no search tools) | Official docs, up to 24,000 characters |
| Images | No background photos; cartoon presenter in the mid band | No background photos; presenter overlay in a reserved side column |
| Voice | edge-tts en-IN from the presenter (Neerja / Prabhat); piper only if edge-tts fails | edge-tts en-IN from the presenter, rate `+5%` |
| Renderer | `make_short.py`: 1080×1920, 30 fps, talking presenter, word-timed captions | `make_long.py`: 1920×1080, 30 fps, navy slides + presenter overlay, libass captions, progress bar, 1280×720 thumbnail |
| Output | `out/<slug>.mp4` plus contact sheet and JSON | `out/<slug>.mp4`, `out/<slug>-thumb.jpg`, `out/<slug>.json` |

## Upload and record

`pipeline/upload.py` uses the YouTube Data API v3 (`videos.insert`, resumable). It asks for `privacyStatus: public`, category Science & Technology (`28`), `selfDeclaredMadeForKids: false`. Unaudited Google Cloud projects are often forced to **private** anyway; if that happens, set the video to Public in YouTube Studio (see [troubleshooting.md](troubleshooting.md)).

After a successful insert:

- A Short URL is `https://youtube.com/shorts/<id>`. A long video URL is `https://www.youtube.com/watch?v=<id>`.
- The video is added to the script's playlist (and any `extra_playlists`).
- If `thumbnail_path` is set (long videos), `thumbnails.set` is tried. Failure is a soft `SKIP thumbnail`, and the upload still counts.
- A top-level engagement comment is posted if the token has the `youtube.force-ssl` scope; otherwise it soft-skips.
- A row is appended to `data/posted.csv` and `last_posted_at` is written to `data/state.json`.
- The topic id is marked used in `data/tutorials.json` or `data/long_topics.json`.

The workflow's last step always runs (`if: always()`). It stages those four data files if they exist, commits when something changed, then `git pull --rebase --autostash` and `git push`, up to three times. Commit messages are:

- `Record uploaded long video` if `posted.csv` and `long_topics.json` both changed
- `Record uploaded Short` if `posted.csv` changed otherwise
- `Record pipeline state` if only state (or a backlog file without a new posted row) changed

## Skip vs error

A skip prints `SKIP: …` (or `SKIP long: …`) and exits **0**. That includes daily caps, the 25-minute gap, an active upload block, no fresh story, and `UploadTemporarilyBlocked` from YouTube.

A hard failure (renderer crash, missing secrets, expired refresh token, unexpected exception) exits **1**. Token expiry raises `YouTube refresh token expired - re-run tools/get_refresh_token.py`.
