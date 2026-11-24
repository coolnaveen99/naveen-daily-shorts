# Data files

The pipeline records what it posted and which topics are still free in `data/`. GitHub Actions commits these files after a run so the next run sees the same history.

## `data/settings.json`

Small on/off switches for the pipeline. Commit a change here (no code edit needed) and the next GitHub Actions run picks it up.

| Key | Current | Meaning |
|---|---|---|
| `gaming_enabled` | `false` | Set `true` to resume the GAMING theme and any game-news stories, including GTA 6. While `false`, that news slot is given to the AI theme, game stories are dropped from every feed (including Quick Takes), and Shorts / long-video pickers prefer `local-ai` and `ai-tools` topics (open-source LLMs and practical AI tutorials). |

Keys that start with `_` are comments and are ignored.

## `data/posted.csv`

One row per successful upload. This is the source of truth for daily caps, the 25-minute gap (together with `state.json`), theme rotation, and de-duplication.

### Columns

`pipeline.common.POSTED_FIELDS` is:

| Column | Meaning |
|---|---|
| `date` | IST calendar day (`YYYY-MM-DD`) when the video was logged. Daily caps use this, not UTC. |
| `headline` | Story or tutorial headline (usually the title without `#Shorts`). |
| `source_url` | Official source. For tutorials and long videos this is the first URL in `sources`. |
| `video_url` | `https://youtube.com/shorts/<id>` for Shorts, `https://www.youtube.com/watch?v=<id>` for long videos. |
| `music_track` | Always `none` (the pipeline never adds music). |
| `topic` | News theme key (`TECH`, `AI`, …), `TUTORIAL` for how-to Shorts, or `LONG_TUTORIAL` for long videos. |
| `posted_at` | UTC ISO timestamp, for example `2026-11-22T08:44:33.191544+00:00`. Used for the 25-minute gap. Older rows may leave this blank. |
| `kind` | `short` or `long`. |

The upload function also builds `video_id`, `privacy`, and `playlist` in memory, but **those are not written** to the CSV. Only `POSTED_FIELDS` are appended.

### Older rows and the `kind` column

Rows logged before long-video support were written without a `kind` column (and some early rows also lack `posted_at`). That is normal.

On the next `append_posted()`, `_migrate_posted_rows()` rewrites the file to the current header and fills missing fields with an empty string. `row_kind()` treats a missing or empty `kind` as `short`, so historical Shorts still count toward `SHORTS_DAILY_CAP`.

Do not hand-edit `posted.csv` unless you are fixing a known mistake; a bad URL or date will confuse caps and dedup.

## `data/state.json`

Small JSON written by `save_state()`. Keys currently used:

| Key | Meaning |
|---|---|
| `last_posted_at` | UTC ISO time of the last successful upload. `last_posted_at()` also looks at the last `posted_at` in the CSV and uses the later of the two. |
| `upload_blocked_until` | UTC ISO time when the soft block expires. After this instant, `upload_blocked_until()` returns `None` and runs may upload again. |
| `upload_block_reason` | Usually `uploadLimitExceeded`, `quotaExceeded`, or `dailyLimitExceeded`. |
| `upload_blocked_at` | UTC ISO time the block was written. |

The file is also updated when a cap/quota error happens **without** a successful upload, so a later run can skip without calling YouTube again. A block that has already expired is ignored even if the keys are still in the file.

Example shape (values will differ):

```json
{
  "last_posted_at": "2026-11-22T08:44:33.191544+00:00",
  "upload_blocked_until": "2026-11-22T02:46:52.427701+00:00",
  "upload_block_reason": "uploadLimitExceeded",
  "upload_blocked_at": "2026-11-21T14:46:52.427701+00:00"
}
```

## `data/tutorials.json`

Curated evergreen Short backlog. Top-level keys: `_note` (human reminder) and `topics` (array).

Each topic is documented in [usage.md](usage.md#short-tutorials--datatutorialsjson). After a successful tutorial upload, `mark_used()` sets:

- `used`: `true`
- `used_date`: IST day
- `video_url`: the Short URL

Unused topics stay in the file so you can see the queue. Add new topics at the end. The picker walks unused topics in order, skipping those whose source URL already appears on a Short or that `short_conflict` with a Short from the last 60 days.

## `data/long_topics.json`

Curated long-video backlog. Top-level key: `topics`.

Each topic is documented in [usage.md](usage.md#long-tutorials--datalong_topicsjson). After a successful long upload, `mark_long_used()` sets `used`, `used_date`, and `video_url` the same way. Long topics are never reused, and `long_conflict` also blocks a new topic that is too close to an earlier long video.

## `data/playlists.json`

Maps playlist titles to YouTube playlist IDs.

| Section | Role |
|---|---|
| `news` | The 11 news playlists, one per theme. |
| `how_to` | Intended “How-To Tutorials” playlist. The ID is empty until you create the playlist and paste it in. |
| `_how_to_note` | Reminder of that last point. |
| `excluded` | `Ride Diaries` — personal bike content, never used for auto-posted news. |

`load_playlist_ids()` reads `news` and `how_to` only, and ignores empty IDs. `how_to_playlist()` returns the how-to title only once its ID is filled in.

## Other files the pipeline reads

| Path | Role |
|---|---|
| `themes.json` | Default voice plus colour gradients, accent colours, tags, and playlist names for each theme, including `TUTORIAL`. |
| `assets/logos/` | Official logos referenced by `logo_file`. Attribution is in `assets/logos/ATTRIBUTION.md`. |
| `work/` and `out/` | Run-time caches and renders. Gitignored. Safe to delete if a render looks stuck; the next run will rebuild them. |

## What gets committed after a run

The workflow stages `data/posted.csv`, `data/state.json`, `data/tutorials.json`, and `data/long_topics.json` when those files exist and have changes. It does not commit `work/`, `out/`, or secrets.
