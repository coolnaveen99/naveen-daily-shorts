# Changelog

- **Keep long-video title and recap text out of the presenter column.** Intro and recap cards always reserved the right side, but `sidebar-right` places the host on the left, so the clip covered the headline in the first seconds (and the recap at the end). Both cards now use the same content column as the chapter slides. Shorts Layout A is unchanged (title already sits above the presenter band). Daily caps and the named CTA are unchanged.


- **Fix poisoned static ffmpeg cache.** The v1 cache could store a tiny, dynamically linked apt binary without `libavdevice.so.62`, which broke TTS and stopped all uploads after 1 Dec 2026, 9:52 AM IST. The cache key is now `ffmpeg-static-amd64-v2`. Only a verified johnvansickle static build (ffmpeg larger than 10 MB and `ffmpeg -version` succeeds) is copied into the cache; apt fallback is not cached.

- **Cut wasted GitHub Actions minutes on no-op slots.** Auto runs now call `python3 -m pipeline.check_slot` (stdlib only, after checkout) and skip ffmpeg, pip and the renderer when the 25-minute gap, daily cap, 7 AM long-video hold, or YouTube block means nothing can upload. The twice-hourly GitHub cron was replaced with a twice-daily backup (7:17 AM and 6:17 PM IST); the Apps Script timer remains the primary 30-minute dispatcher. Static ffmpeg is cached, and the job timeout is 45 minutes. Queued runs now refresh `data/` from `main` before the slot check, so they see the previous upload's gap and cap. Long-first ordering, caps and the named CTA are unchanged.

- **Add five college-woman presenters and rotate equally across all seven characters.** Each new host has one outfit, Indian English female voice (Neerja and NeerjaExpressive alternating; those are the only two en-IN female edge-tts voices), and a clip pack (talking, idle, wave; pointing too except the denim-jacket woman, whose source pointing clip does not point and falls back to talking). Saree and young keep their five-outfit rotation. Missing idles for the striped-tee and teal-sweatshirt women are a closed-mouth hold from talking. Long-video hands stay in frame with the existing padded soft-edge mask. Daily caps and the named CTA are unchanged.

- **Stop repeated phrases such as “Here is how, here is how” in narration.** Hooks and first steps (or hook plus the long intro/recap line) are trimmed so a model-written lead-in is not spoken twice, and a final guard collapses adjacent duplicate sentences or phrases in Shorts and long-video narration, case- and punctuation-insensitive. Daily caps and the named CTA are unchanged.

- **Mux long-video presenter overlays in short chunks and keep gesture hands in frame.** The presenter track is composited in ~20-second segments and concatenated with stream copy, so a 10+ minute long no longer holds a gigabyte-scale qtrle file in RAM (which OOM-killed the mux on a 7 GB runner). Alpha stays in qtrle ARGB, so the plate does not go black. The reserved host column is a little wider and the soft-edge mask is padded on long clips, so waving and pointing hands stay fully visible. Shorts are unchanged. Daily caps and the named CTA are unchanged.

- **Ship the full 40-clip gesture library and return to normal five-outfit rotation.** Every outfit now has talking, pointing, idle and wave clips, looped and crossfaded on the navy canvas. Hook/title and recap/outro use wave, spoken steps with a command use pointing, other speech uses talking, and silences drop to idle. Outfit assignment again rotates across all five outfits per character (no clip-backed preference). A soft edge mask blends the opaque clip plate into the canvas; the still + bob remains the fallback if a pack or kind is missing. Shorts end cards stay presenter-free. Daily caps and the named CTA are unchanged.

- **Play pre-recorded talking and gesture clips for the original outfits, looped and crossfaded on the navy canvas.** Hook/title and recap/outro use the wave clip, spoken steps with a command use pointing, other speech uses talking, and silences drop to idle. Clip-backed outfits are preferred when assigning a presenter; other outfits still use the cutout and amplitude bob. Shorts end cards stay presenter-free. Daily caps and the named CTA are unchanged.

- **Present Shorts and long 16:9 tutorials with alternating cartoon hosts, no background photos.** Two Pixar-style presenters (saree teacher, young tech teacher) take turns, each with five outfits. Voices are Indian English only: en-IN-NeerjaNeural for her, en-IN-PrabhatNeural for him. A simple talking pulse follows TTS amplitude. Layout A (progress, title, terminal, captions, Naveen Daily end card) and the long-form chapter slides stay in the safe zone with 7:1 contrast. Daily caps, backoff and the named CTA are unchanged.

- **Ship Layout A on Shorts: split-stage command deck, result-first hook, bundled fonts.** The live Shorts renderer now matches the picked Layout A mockup: a progress bar, header (ND logo + 2-line title with the key word in brand green and a step-counter pill), an upper photo card and a lower terminal/step card (mac dots, mono command, green prompt; non-CLI steps use a numbered pill + 1-line action). When a script includes a result line the hook opens on that outcome with a WATCH THIS badge; otherwise it shows the hook question. Captions are 2–3 word ALL CAPS with the active word in green. The end card uses a 140px logo + NAVEEN DAILY wordmark and a static FOLLOW DAILY caption. Montserrat, Inter and JetBrains Mono (SIL OFL) are bundled under `fonts/`. Safe zones, 7:1 contrast, the named CTA, daily caps/backoff and text-heavy image rejection are unchanged. Long-video layout is unchanged.

- **Lock Shorts to a strict navy template so titles never sit on a photo.** The canvas is brand navy with a subtle gradient. The topic image lives only inside a framed rounded card in the middle band; text sits on a solid dark plate (max 2 title lines, 3–4 word captions) in the safe zone (top 15%, right 15%, bottom 25%). Credits are one grey line under the card. Title/caption contrast against the plate is at least 7:1.

- **Make Shorts endings and typography readable: one Naveen Daily CTA, no hook-loop filler, and reject text-heavy backgrounds.** The spoken close is a single line that names the channel (no “The first second has the answer” or hook echo). A sanitizer strips leaked hook/answer/timing phrases from scripts. On-screen text stays in the YouTube Shorts safe zone (top 15%, right 15%, bottom 25%) on a dark plate, and Wikipedia/document backgrounds are rejected or softened.

- **Pause all gaming topics behind `data/settings.json` (`gaming_enabled: false`) and steer that share to open-source LLM and practical AI tutorials.** The GAMING theme and game news in other feeds (including GTA 6) stay off until the flag is set back to `true`. The GAMING rotation slot goes to the AI theme, and Shorts/long pickers prefer `local-ai` / `ai-tools`. Daily caps and the upload-block backoff are unchanged.

- **Raise the daily target to 5 long tutorials + 10 Shorts (cap 15), prioritise longs after 7 AM IST, cap GTA 6 at one Short per week, and expand `data/long_topics.json` to 60+ how-to topics.** Auto mode holds Shorts until today's long cap is filled. Gaming news is ranked so one title or platform does not dominate. The `uploadLimitExceeded` / `quotaExceeded` block in `data/state.json` is unchanged. A 15/day target may re-hit YouTube's new-channel rolling cap.

Dated history taken from `git log` on `main` (author dates in Asia/Kolkata, UTC+5:30). Routine commits titled “Record uploaded Short” or “Record pipeline state” are the Actions bot writing `data/posted.csv` / `data/state.json` after a run; they are summarised, not listed one by one.

## 2026-11-22

- **Move daily long video slot to first run after 7 AM IST** (`a31ef87`). `LONG_SLOT_HOUR_IST` is 7. Auto mode can publish the day's long tutorial on the first eligible morning run instead of waiting until evening.
- **Cap total uploads at 6/day so no long video goes out after a 10-Short day** (`a1194d8`). `TOTAL_DAILY_CAP` is `SHORTS_DAILY_CAP + LONG_DAILY_CAP` (5 + 1).
- **Add daily long-form 16:9 tutorial mode, shared upload caps (5 Shorts + 1 long) and topic dedup** (`065fbb5`). New modules: `pipeline/long_video.py`, `pipeline/dedup.py`, `make_long.py`, `data/long_topics.json`, `tests/test_long.py`. Shorts stay at 5 a day; both kinds share the 25-minute gap and the 12-hour `uploadLimitExceeded` / `quotaExceeded` block. A Short on a topic already covered by a long video is allowed only as a teaser that links to the long video.
- The pipeline recorded ten Shorts this IST day (bot commits on `main`).

## 2026-11-21

- Pipeline state and one Short were recorded. An `uploadLimitExceeded` block was written to `data/state.json` during the day (see the state file's `upload_blocked_at`).

## 2026-11-20

- Two Shorts and a pipeline-state commit were recorded.

## 2026-11-19

- **Improve Shorts growth: photo backgrounds, hooks, comments** (`8176963`). Official or CC-licensed photos, punchy hooks, looping CTAs, rotating edge-tts voices, and a top-level engagement comment. New files: `pipeline/images.py`, `pipeline/growth.py`, `tests/test_growth.py`.
- **Add 30 more tutorial topics** (`b6c04c2`) and **Fix Docker tutorial source** (`36f3f42`).
- **Install static ffmpeg instead of apt to avoid mirror failures** (`e439d1e`).
- **Add tutorial mode: ~70% grounded how-to Shorts, official logos, richer descriptions** (`c62e8d3`). New backlog `data/tutorials.json`, `pipeline/tutorials.py`, `pipeline/docfetch.py`, official logos under `assets/logos/`, T / T / N mix in `next_mode()`, `tests/test_tutorials.py`. Commands must appear in the fetched official docs.
- **Raise job timeout to 40 min (slow apt runners)** (`f4ec323`). The timeout is now 50 minutes in the workflow file (raised again with long-video support).
- **Make the Shorts pipeline skip YouTube caps and fail over Gemini faster** (`4b8d1c0`). Soft-skip on `uploadLimitExceeded` / `quotaExceeded` with a 12-hour marker in `data/state.json`. Gemini tries each flash model twice, then other free flash models.
- **Move schedule to off-peak minutes so GitHub runs it reliably** (`b007c2e`). Cron became `17,47 1-16 * * *`.
- Several tutorial and news Shorts were recorded through the afternoon and evening.

## 2026-11-18

- **Add news playlists, themes, feeds and fair Shorts rotation** (`d688fcd`). Eleven news playlists, `themes.json` colours, `data/playlists.json`, and `next_theme()` so the same playlist is not used twice in a row.
- **Use RSS feeds instead of Google Search grounding** (`e8cf0d2`). `pipeline/pick_story.py` reads official RSS, then asks Gemini to write a script from the item's title, summary and link only.
- **Use gemini-3.8-flash** (`f56d29f`).
- **Ignore secrets** (`4e3403e`). `.gitignore` covers `.venv/`, `out/`, `work/`, `.env`, client secrets, and `.secrets/`.
- **Add Naveen Daily Shorts pipeline for GitHub Actions** (`df4c3db`). First tracked version: scheduled workflow, `pipeline/run.py`, `make_short.py`, `pipeline/upload.py`, `tools/get_refresh_token.py`.
- The first Shorts were recorded the same afternoon.

## Documentation (this change)

- Added the `docs/` folder: index, architecture, modules, configuration, usage, data files, troubleshooting, and this changelog. Linked from the root README.
