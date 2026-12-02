# Troubleshooting

Most “quiet” outcomes are intentional skips (exit 0), not failures. Start by reading the run log, then match the message below.

## How to read a run log

```bash
gh run list --repo coolnaveen99/naveen-daily-shorts --workflow "Naveen Daily Shorts" --limit 10
gh run view <id> --repo coolnaveen99/naveen-daily-shorts --log | rg "SKIP|Today|youtu|UPLOAD_OK|Picked|Rendered|WARNING|ERROR"
```

Useful lines:

- `Naveen Daily Shorts run at … IST` — when the job started (Asia/Kolkata).
- `Today (YYYY-MM-DD IST): n/5 long videos logged` or `n/10 Shorts already logged` — cap counters.
- `SKIP:` / `SKIP long:` — the run chose not to upload, and exited 0.
- `Picked LONG:` / `Picked TUTORIAL:` / `Picked <theme>:` / `Auto mix picked:` — what was selected.
- `UPLOAD_OK https://…` — upload succeeded.
- `Uploaded <id> (public|private): <url>` — note the privacy in parentheses.
- `SKIP thumbnail:` / `SKIP comment:` — the video still went up; only that extra step failed.

## `ERROR: could not push after 3 attempts` is often not a failure

The workflow file itself contains this exact string in the commit step:

```bash
echo "ERROR: could not push after 3 attempts"
```

When you open `gh run view <id> --log`, GitHub often **prints the script source** as well as the live output. Seeing that line in the log does not by itself mean the push failed.

Treat it as a real failure only if the **Commit posted.csv…** step actually failed (red, exit 1) and the log also shows three `Push failed (attempt n/3); retrying...` lines followed by that error as live output. If the step is green and `data/` was updated on `main`, ignore the echoed source line.

## `uploadLimitExceeded`

YouTube's channel upload cap (for a new, even phone-verified, channel this has been a rolling 24-hour window; bursts of about 9–10 videos a day have already tripped it).

The pipeline does **not** fail the job. It writes `upload_blocked_until` (now + 12 hours) and `upload_block_reason` to `data/state.json`, prints `SKIP: YouTube uploadLimitExceeded. Later runs will skip until …`, and exits 0. Later runs print `SKIP: YouTube uploadLimitExceeded; uploads blocked until …` until that time.

What you can do:

- Wait for the time printed in the log / `data/state.json` (convert the UTC timestamp to IST; the log already prints both).
- Avoid extra manual Studio uploads in the same 24-hour window; they share the cap with the pipeline.
- The daily target is now 15 (5 long videos + 10 Shorts). YouTube's new-channel rolling cap has blocked the channel before at around 9–10 uploads in 24 hours, so 15/day may hit `uploadLimitExceeded` again. When it does, leave the 12-hour `upload_blocked_until` backoff in place; do not retry early.

## `quotaExceeded` or `dailyLimitExceeded`

This is the **YouTube Data API** quota (default 10,000 units a day; each `videos.insert` costs 1,600 units, so roughly 6 uploads). It is handled the same way as `uploadLimitExceeded`: a 12-hour soft block in `data/state.json`, exit 0.

Check the quota graph in Google Cloud Console for the project that owns the OAuth client. A higher quota needs the [YouTube API Services form](https://support.google.com/youtube/contact/yt_api_form).

## Video landed as Private

`upload.py` requests `privacyStatus: public`, but unaudited API projects are often forced to private. The log will look like `Uploaded <id> (private): <url>`.

Open YouTube Studio and set the new video to **Public** yourself. To stop this happening, request a compliance audit with the same YouTube API Services form. Until that is approved, assume you may need to flip each new upload.

## `SKIP thumbnail:`

Long videos try `thumbnails.set` after upload. YouTube can refuse this if the channel is not eligible for custom thumbnails, or if a rate limit is hit. The run **continues**; the video is already up, with YouTube's auto thumbnail. You can upload `out/<slug>-thumb.jpg` in Studio by hand if you still have the file.

## `SKIP comment:` / `needs force-ssl scope`

Posting a top-level comment needs the `youtube.force-ssl` scope. `tools/get_refresh_token.py` requests it; the upload client itself only uses `youtube.upload` and `youtube`. If the stored refresh token was minted without force-ssl, comments soft-skip. Re-run `tools/get_refresh_token.py` and update `YT_REFRESH_TOKEN` to enable them. Pinning the comment in Studio is always manual.

## `YouTube refresh token expired - re-run tools/get_refresh_token.py`

The refresh token is expired or revoked (`invalid_grant`). This **is** a hard failure (exit 1). Follow [youtube-token-renewal.md](youtube-token-renewal.md). Testing OAuth apps often expire tokens after 7 days.

## Daily cap or 25-minute gap skips

Examples:

- `SKIP: daily cap of 10 Shorts already reached`
- `SKIP long: daily cap of 5 long videos already reached`
- `SKIP: daily total of 15 uploads already reached`
- `SKIP: only N min since last upload; need a 25-minute gap`
- `Waiting for 7 AM IST long-video slot; Shorts wait until today's long videos are done`

These are working as designed. Auto mode posts up to 5 long videos first after 7:00 AM IST; Shorts wait until that cap is filled (or no long topic can be made). Wait for the next IST day, or the remaining gap.

## No story / empty backlog

- `SKIP: No fresh unused official stories in the last 24 hours (tried …)` — every theme's RSS items were already used, too old, or filtered out. Try again later, or run with `--mode tutorial`.
- `SKIP: Tutorial backlog is empty` / `No tutorial this run (…); falling back to news` — add topics to `data/tutorials.json`, or let auto mode post news.
- `No long video this run (long-video backlog is empty …)` — add topics to `data/long_topics.json`. In auto mode the run falls back to a Short.
- `SKIP topic …: official source unavailable` / `docs not enough` / `commands were not in the official docs` — the official page could not be fetched, or Gemini invented steps. The picker tries another topic (3 for Shorts, 2 for long videos).

`WARNING: tutorial backlog low` or `WARNING: long-video backlog low` means add more topics soon, but the current run can still proceed.

## Overlapping runs

The concurrency group `naveen-daily-shorts` queues a second start instead of cancelling the first. If the Apps Script timer and the backup cron fire close together, the later run will usually exit at the slot check on the 25-minute gap, without installing tools. That is expected.

## Renderer or ffmpeg problems

- `make_short.py failed` / `make_long.py failed` / `ffmpeg failed` — the job exits 1. The workflow restores a verified johnvansickle static build from cache key `ffmpeg-static-amd64-v2` (ffmpeg must be larger than 10 MB and `ffmpeg -version` must succeed), or downloads that build and caches it only after the same check. If verification fails it falls back to `apt` ffmpeg and does not cache that copy. A `libavdevice.so.62: cannot open shared object file` error means a bad cached binary; bump the cache key rather than re-running. Locally, confirm `ffmpeg` is on PATH.
- `edge-tts … failed` — Shorts fall back to piper if a voice model is present; otherwise the renderer exits. Long videos retry the slide a few times, then fail that scene.
- Missing `script` or `scenes` in the JSON — the renderer exits immediately. Do not upload `tests/sample_short.json`; it is a layout fixture only.

## Missing secrets

- `Missing YouTube secrets: YT_CLIENT_ID, …` — one of the three `YT_*` Actions secrets is unset.
- `GEMINI_API_KEY is not set` — the Gemini secret is unset (news/tutorial). Long mode reports this as a skip.

Names only; do not print values into logs or this repo. See [configuration.md](configuration.md#github-secrets-names-only).

## Playlist warnings

`WARNING: playlist not found on the channel: …` or `could not add to playlist` means the video is up but not in that playlist. Check the title and ID in `data/playlists.json`, and that the OAuth user owns the channel.
