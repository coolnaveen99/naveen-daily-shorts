# Modules and files

Purpose, important functions, and inputs/outputs for every tracked module. Paths are relative to the repo root.

## Entry points

### `pipeline/run.py`

Orchestrator used by GitHub Actions. One run, one video (or a clean skip).

| Function | What it does |
|---|---|
| `main()` | Parses CLI flags, decides long vs Short, enforces `can_publish`, writes the script JSON, renders, uploads. |
| `choose_script(mode, theme, tutorial_id)` | Resolves auto / tutorial / news and returns a Short script dict. |
| `run_long(args, rows)` | Picks or loads a long script, renders, rebuilds the description, uploads. Returns `None` so auto mode can fall back to a Short. |
| `render_short(script_path, slug)` | Subprocess: `make_short.py <script> --out-dir out --work-dir work --output-name <slug>`. Returns the MP4 path. |
| `render_long(script_path, slug)` | Subprocess: `make_long.py`. Returns the info dict from `out/<slug>.json`. |
| `upload_short(mp4, script_path)` | Calls `pipeline.upload.upload_short` and prints `UPLOAD_OK <url>`. Used for both Shorts and long videos. |

CLI: `--theme`, `--mode {auto,tutorial,news,long}`, `--tutorial`, `--long-topic`, `--script`, `--skip-upload`. See [usage.md](usage.md).

Exit 0 on success or skip; exit 1 on unexpected errors.

### `make_short.py`

Renders a vertical YouTube Short from a script JSON.

- **Input:** a JSON file with at least `script` (spoken text) and `scenes`. Optional `topic` selects colours from `themes.json` (default TECH). Optional `tts` overrides the voice.
- **Output:** `out/<slug>.mp4`, `out/<slug>-contact.png`, `out/<slug>.json`. Work files go under `work/<slug>/` (WAV, word timings, cache stamp).
- **Format:** 1080×1920, 30 fps, H.264. Layout A split-stage deck on a brand-navy canvas (#0A1128): progress bar, header (ND logo + 2-line title, key word green, step pill N/M), talking presenter in the former photo-card band, lower terminal/step card. Result-first hook when a `result` line is present. Captions are 2–3 word ALL CAPS with the active word in green. Contrast ≥ 7:1. Text stays out of YouTube overlay zones (top 15%, right 15%, bottom 25%). Cross-fade 0.35 s; 0.40 s hold after the last word. No music. The end card names Naveen Daily and does not show a presenter.
- **Voice:** assigned from the presenter. Saree teacher and three of the college women use `en-IN-NeerjaNeural` (fallback `en-IN-NeerjaExpressiveNeural`); the other two college women use `en-IN-NeerjaExpressiveNeural` (fallback `en-IN-NeerjaNeural`); the young teacher uses `en-IN-PrabhatNeural` (fallback `en-IN-GurpreetNeural`). edge-tts first; piper-tts if a voice file is present. Captions use edge-tts WordBoundary timings, or faster-whisper if piper was used. `pick_presentation()` may still name Jenny for motion/CTA seed stability; spoken TTS is overwritten by `assign_presenter`.
- **Pictures:** background photos are not fetched or drawn. The host stands in the mid band: a pre-recorded gesture clip for the assigned outfit (soft-edged into the navy canvas), otherwise the PNG cutout with a gentle amplitude-driven bob/scale/tilt. A small official logo badge can still be drawn when `logo_path` is set.

CLI: `python make_short.py <script.json> [--out-dir] [--work-dir] [--output-name] [--themes] [--voice] [--logo] [--skip-tts] [--piper-voice] [--presenter] [--outfit]`.

### `make_long.py`

Renders a 16:9 long tutorial from a long script JSON (`kind` is `long`, with `scenes` and `presentation`).

| Function | What it does |
|---|---|
| `synth_scene(idx, text, voice, work)` | Speaks one slide with edge-tts; caches WAV and word JSON by a hash of text + voice. |
| `concat_wavs(paths, dest)` | Joins per-slide WAVs (0.45 s gap already padded on each slide). |
| `render_slide(...)` | Draws one 1920×1080 still on brand navy (no photos): chapter rail, step text, verified command, logo. A right (or left) column is reserved for the talking presenter overlay. Title and recap typography use the same reserved column (`typography_panel`) so the host never covers the intro headline. Layout comes from `presentation.layout` (`sidebar-left`, `sidebar-right`, or `card-bottom`). |
| `render_thumbnail(...)` | Writes a 1280×720 JPEG (`FULL GUIDE` badge + `thumb_text` + presenter on the right). |
| `render_long(script, out_dir, work_dir, name)` | Full render. Speaks slides in a 4-worker pool, builds an ffmpeg concat of stills, composites a qtrle presenter overlay in ~20s chunks (stream-copy concat) from TTS amplitude, burns libass captions and a progress bar, writes the thumbnail and `out/<name>.json`. |
| `main()` | CLI wrapper. |

CLI: `python make_long.py <script.json> [--out-dir] [--work-dir] [--output-name] [--presenter] [--outfit]`.

**Output info JSON:** `mp4`, `thumbnail`, `duration` (seconds), `size_mb`, `scenes` (with start/end, no word arrays).

Uses `libx264 -preset veryfast -tune stillimage -crf 22`, AAC 160 kbps.

## Pipeline package (`pipeline/`)

### `pipeline/__init__.py`

Package marker. Docstring only: `Naveen Daily Shorts pipeline.`

### `pipeline/common.py`

Shared paths, caps, `posted.csv` / `state.json` helpers, hashtags, and the publish gate.

**Constants** (also listed in [configuration.md](configuration.md)): `SHORTS_DAILY_CAP`, `LONG_DAILY_CAP`, `TOTAL_DAILY_CAP`, `LONG_SLOT_HOUR_IST`, `SHORTS_FALLBACK_HOUR_IST`, `DEDUP_DAYS`, `MIN_GAP_MINUTES`, `UPLOAD_BLOCK_HOURS`, `CHANNEL_ID`, `CHANNEL_HANDLE`, `CHANNEL_URL`, `POSTED_FIELDS`, `KIND_SHORT`, `KIND_LONG`, `THEME_ORDER`, `TUTORIAL_TOPIC`, `EXCLUDED_PLAYLISTS`, description/tag/hashtag limits.

| Function | Inputs / outputs |
|---|---|
| `can_publish(rows, skip_upload, now, state_path, kind)` | Returns `(ok, reason, info)`. Checks the per-kind daily cap, the total cap of 15, then (unless `skip_upload`) the 12-hour YouTube block and the 25-minute gap. |
| `should_spend_slot(...)` | Returns `(run, reason)`. Same auto-mode gates as `pipeline.run`, used to skip ffmpeg/pip when a slot cannot upload. |
| `longs_today(rows, now)` | Count of long-video rows already logged for the IST day of `now`. |
| `gaming_enabled(path)` | Reads `gaming_enabled` from `data/settings.json` (default true if the key is missing). |
| `prefer_open_llm_topics(topics)` | While gaming is paused, moves `local-ai` / `ai-tools` topics to the front. |
| `long_due(rows, now)` | True when IST hour ≥ 7 and `longs_today` is still under `LONG_DAILY_CAP` (5). |
| `hold_shorts_for_longs(rows, now)` | True while today's long cap is not yet filled, including before 7 AM IST. Auto mode skips Shorts in that window. |
| `next_mode(rows, day, tutorials_left)` | `"TUTORIAL"` or `"NEWS"` so the day follows T, T, N, … Falls back to news if the backlog is empty. |
| `next_theme(rows, day)` | Next news theme: never repeats the last posted news topic; prefers the least-used theme today, then overall. |
| `under_daily_cap(rows, kind)` | `(count < cap, count, IST day)`. |
| `read_posted` / `append_posted` / `posted_today` / `row_kind` / `rows_of_kind` | CSV helpers. Missing `kind` is treated as `short`. `append_posted` migrates old headers to `POSTED_FIELDS`. |
| `load_state` / `save_state` / `set_upload_blocked` / `upload_blocked_until` / `record_last_post` / `last_posted_at` | State file. Block expiry is `now + 12 hours`. |
| `normalize_url` / `titles_similar` / `already_posted` | URL tracking-param strip + title similarity (Jaccard ≥ 0.75 and ≥ 4 shared tokens, or a long substring). `already_posted` is all-time. |
| `load_themes` / `load_playlist_ids` / `how_to_playlist` | Theme table and playlist ID map. Empty how-to IDs are ignored. |
| `build_hashtags` / `fit_tags` / `clamp_description` / `slugify` / `format_utc_ist` / `today_ist` / `now_ist_iso` | Formatting. |

### `pipeline/check_slot.py`

Stdlib-only CLI (`python3 -m pipeline.check_slot`) used by the workflow after checkout. Prints `RUN` or `SKIP` and, when `GITHUB_OUTPUT` is set, writes `run=true` or `run=false`. Imports only `pipeline.common`.

### `pipeline/dedup.py`

Topic de-duplication shared by Shorts and long videos.

A candidate matches an earlier row when, inside the window: a source URL matches (after `normalize_url`), or titles are near-identical (`titles_similar`), or keyword overlap is high (Jaccard and a minimum of shared stems, after dropping filler such as “how to”, “guide”, “beginners”).

| Function | Rule |
|---|---|
| `find_duplicate(...)` | Generic scan. Default window `DEDUP_DAYS` (60), threshold 0.5, `min_shared` 2. `days=None` means all time. |
| `short_conflict(title, urls, rows)` | Short vs earlier Shorts, 60 days, threshold 0.6, at least 3 shared stems. |
| `long_conflict(title, urls, rows)` | Long vs earlier longs, **all time**, threshold 0.5. |
| `long_teaser_of(title, urls, rows)` | Finds a long video this Short would tease (all time). The Short is allowed if it links to that video. |
| `topic_tokens` / `keyword_overlap` | Stemming and Jaccard helpers. |

### `pipeline/docfetch.py`

Fetches an official doc page and reduces it to plain text. Stdlib only. Keeps `<pre>` / `<code>` so exact commands survive.

| Name | Notes |
|---|---|
| `DocFetchError` | Raised on HTTP errors, fetch failures, fewer than 400 characters, or a missing `anchor`. |
| `html_to_text(raw)` | Strips script/style/nav/footer, keeps headings and lists. |
| `fetch_doc_text(url, max_chars=12000, opener=None, anchor=None)` | 20 s timeout, 3 MB cap. Markdown/plain text (for example a raw GitHub README) is kept as-is. With `anchor`, the window starts 300 characters before the first match. |

### `pipeline/pick_story.py`

News Shorts: pick one fresh official RSS item, then script it with Gemini. Also owns the shared Gemini failover used by tutorials and long videos.

| Name | Notes |
|---|---|
| `FEEDS` | Per-theme RSS URLs. `QUICK` is the union of AI, TECH, MOBILE and GAMING feeds. CAREER and UPCOMING items are keyword-filtered. |
| `MAX_AGE` | 24 hours. Future dates more than 15 minutes ahead are dropped. |
| `SkipStory` | Nothing new this run, or Gemini returned `skip`. |
| `fetch_feed` / `pick_feed_item` | Fresh unused items, newest first. Skips `already_posted` and `find_duplicate` (threshold 0.6, min 3 shared). While `gaming_enabled` is false, the GAMING theme and any game-news story (including GTA 6) are skipped in every feed; that slot goes to AI. When gaming is on, GTA 6 / GTA VI stories are capped at 1 Short per rolling 7 IST days, and GAMING items are ranked so one title or platform does not dominate. If the chosen theme is empty, rotates through the active themes. |
| `build_prompt` / `_validate` / `build_news_description` | Script must be 50–140 words before finalize, 55–130 after. Description gets key points, official source, follow line, hashtags. |
| `configured_models()` | `GEMINI_MODELS` (comma-separated) or `DEFAULT_MODELS`: `gemini-3.8-flash`, `gemini-3.5-flash`, `gemini-3.1-flash-lite`. |
| `generate_script(client, prompt, ...)` | Two attempts per model, then other free flash models from `list_models()`. No search grounding. Default timeout 45 s (long videos pass 180 s). Temperature 0.3. |
| `pick_story(...)` | Needs `GEMINI_API_KEY`. Returns a script with backgrounds attached. |
| `main()` | CLI: `--theme`, `--out`. |

### `pipeline/tutorials.py`

Evergreen how-to Shorts from `data/tutorials.json`.

| Name | Notes |
|---|---|
| `SkipTutorial` | Backlog empty or sources down. |
| `load_backlog` / `save_backlog` / `unused_topics` / `tutorials_left` | Unused topics whose URLs are not already in Shorts, and that do not `short_conflict` in 60 days. Long videos do not block a Short (see `link_long_teaser`). |
| `candidate_topics` / `pick_tutorial_topic` | Backlog order, but not the same category twice in a row. `--tutorial` / `--topic` selects by id. |
| `mark_used(topic_id, video_url)` | Sets `used`, `used_date`, `video_url`. Warns when fewer than 5 unused topics remain (`LOW_BACKLOG`). |
| `fetch_sources` | Fetches every official URL (about 9,000 characters split across sources). Raises if none work. |
| `resolve_logo` / `resolve_images` | Committed `logo_file` first, then `logo_url` (https only). `image_urls` are official screenshots only. Failures are skipped. |
| `command_in_source` | Command must appear in the doc, ignoring whitespace, case, and a leading `$` / `>` / `#`. |
| `build_tutorial_prompt` / `validate_tutorial` | 3–5 steps. A hook of at most 12 spoken words. More than one unverified command rejects the script. Word count after finalize: 45–140. |
| `link_long_teaser` | If a long video already covers the topic, prepends `Full step-by-step video: <url>` to the description and appends the link to the comment. |
| `pick_tutorial(...)` | Tries up to 3 topics (`MAX_TOPIC_TRIES`). Then logo, backgrounds, teaser link. |
| `main()` | CLI: `--topic`, `--out`. |

### `pipeline/long_video.py`

Daily long-form 16:9 tutorial from `data/long_topics.json`.

| Name | Notes |
|---|---|
| `SkipLong` | No topic could be made this run. |
| `load_long_backlog` / `save_long_backlog` / `long_candidates` | Unused topics that do not `long_conflict` with posted longs or other used backlog titles. Avoids repeating the last used category. |
| `mark_long_used` | Same pattern as tutorials. Warns when fewer than 4 remain. |
| `presentation(seed)` | Stable per topic id: voice, intro line, outro line, layout, palette. Stops every long video looking the same. |
| `build_long_prompt` / `validate_long` | 5–9 chapters, 2–4 steps each, mistakes + recap. Spoken words must land in 900–1900. Too many dropped commands (`> max(2, total_cmds/4)`) rejects the script. Hashtags never include `#Shorts`. |
| `fmt_ts` / `chapter_marks` | Chapter timestamps; first mark is 00:00; chapters shorter than 10 s are merged (YouTube's minimum). |
| `build_long_description` | Intro, chapter list, commands, official docs, trademark and synthetic-voice notes, image credits, hashtags. |
| `pick_long(...)` | Tries up to 2 topics. Fetches up to 24,000 characters of docs. Assigns a presenter (photos are no longer attached). Description is filled in after render, when times are known. |
| `main()` | CLI: `--topic`, `--out`. |

### `pipeline/images.py`

Background photo fetching is disabled for Shorts and long videos. `attach_backgrounds` is a no-op that calls `strip_backgrounds` so existing call sites keep working. `collect_backgrounds` remains for tests and unused `_legacy_attach_backgrounds`.

| Function | Notes |
|---|---|
| `collect_backgrounds(...)` | Downloads 2–4 photos by default (`MIN_BACKGROUNDS`, `MAX_BACKGROUNDS`). Rejects tiny, extreme-aspect, or text-heavy images (Wikipedia pages, document scans, typographic covers). Cache: `work/backgrounds/`. |
| `is_text_heavy_image` / `looks_text_metadata` | Detects document, wiki, and typographic backgrounds so they can be skipped or softened. |
| `assign_backgrounds(scenes, images)` | Gives adjacent scenes different photos when possible. |
| `attach_backgrounds(script, min_count, max_count)` | Collects, assigns, and appends `Image: …` credits to the description. Long videos pass `min_count=5, max_count=8`. |
| `append_image_credits` / `credit_label` | Description helpers. |
| `prepare_cover(im, width, height)` | Scale-and-crop used by both renderers. |
| `search_commons` / `search_openverse` / `search_stock` | Fallback search. |

### `pipeline/growth.py`

Hooks, titles, a single named CTA, rotating voices, and the engagement-comment draft for Shorts.

| Name | Notes |
|---|---|
| `VOICES` | `en-IN-NeerjaExpressiveNeural`, `en-IN-PrabhatNeural`, `en-US-JennyNeural`, each with a fallback and separate tutorial/news rates. |
| `normalize_hook` | Strips weak intros (“hey guys”, “in this video”, …). |
| `sanitize_spoken_text` / `has_meta_phrase` | Strips or rejects leaked hook/answer/timing phrases such as “the first second has the answer”. |
| `named_cta` / `loop_ending` | Exactly one spoken close that names Naveen Daily. |
| `format_short_title` | At most 60 characters; `#Shorts` is removed (it belongs in the description). |
| `pick_presentation(seed, tutorial)` | Stable voice, CTA, and Ken Burns motions for a seed. |
| `finalize_script(script, tutorial, seed, max_words)` | Applies hook, title cap, one Naveen Daily CTA, `tts`, `defaultAudioLanguage`, and `comment`. Sanitizes leaked hook/answer/timing phrases. |
| `build_engagement_comment` | Question + playlist link + follow line. |
| `needs_force_ssl_scope` / `COMMENT_SCOPE_HINT` | Detects a missing `youtube.force-ssl` scope so comments can soft-skip. |
| `series_line` / `playlist_watch_url` | “More in this series:” link when the playlist ID is known. |

### `pipeline/upload.py`

Uploads the rendered file with the YouTube Data API v3 and records the result. Despite the name `upload_short`, long videos use the same function; `script["kind"]` chooses the URL shape.

| Name | Notes |
|---|---|
| `SCOPES` | `youtube.upload` and `youtube`. Comments also need `youtube.force-ssl` (requested by `tools/get_refresh_token.py`, not by this client). |
| `PRIVACY_STATUS` | `"public"`. Unaudited API projects may still be forced to private. |
| `BLOCKED_REASONS` | `uploadLimitExceeded`, `quotaExceeded`, `dailyLimitExceeded`. These write a 12-hour block and raise `UploadTemporarilyBlocked` (soft skip). |
| `youtube_credentials` / `youtube_client` | Reads `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN`. Missing names exit; `invalid_grant` becomes `TokenExpiredError`. |
| `_resumable_upload` | Retries HTTP 500/502/503/504 and network errors up to 8 times with backoff. Does not retry cap/quota errors. |
| `set_custom_thumbnail` | Soft-skips on any failure (prints `SKIP thumbnail: …`). |
| `post_engagement_comment` | Soft-skips if the token lacks force-ssl. Pinning in Studio is manual. |
| `resolve_playlist_id` / `add_to_playlist` / `find_playlist_id` | Prefer `data/playlists.json`, then list the channel's playlists by title. |
| `upload_short(youtube, mp4, script)` | Inserts the video, playlists, thumbnail, comment; appends `posted.csv`; records `last_posted_at`. |
| `main()` | CLI: `python -m pipeline.upload <mp4> <script.json>`. |

## Tools

### `tools/get_refresh_token.py`

Run **once on your own computer**, not in Actions. Opens a browser, signs in as the channel owner, and prints values to paste into GitHub secrets `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, and `YT_REFRESH_TOKEN`.

```bash
python tools/get_refresh_token.py /path/to/client_secret.json
```

The OAuth client must be a Desktop app. Scopes requested: `youtube.upload`, `youtube`, and `youtube.force-ssl`. If no refresh token is returned, remove the app at [Google Account permissions](https://myaccount.google.com/permissions) and run it again. Keep the printed values private; do not commit them.

### `tools/apps_script_timer.gs`

Local helper that dispatches the workflow every 30 minutes. **It is not tracked in git.** Do not commit it. Setup is in [usage.md](usage.md#apps-script-timer).

## Workflow, data, assets, tests

| Path | Purpose |
|---|---|
| `.github/workflows/shorts.yml` | Workflow **Naveen Daily Shorts**. Schedule + `workflow_dispatch` inputs (`theme`, `mode`, `tutorial`, `long_topic`, `skip_upload`). Installs a static ffmpeg build (apt fallback), Python 3.12, `requirements.txt`, runs `python -m pipeline.run`, then commits data files. |
| `themes.json` | Default edge-tts voice plus colour/playlist table for TECH, CAREER, AI, SECURITY, MOBILE, SPACE, QUICK, EV, GAMING, APPS, UPCOMING, and TUTORIAL (`tag` HOW-TO, green accent). |
| `data/` | See [data-files.md](data-files.md). |
| `assets/logo.jpg` | Channel mark used on Shorts. |
| `assets/presenters/` | Stills + cutouts (five outfits each for saree and young, one each for the five college women) and loopable gesture clips under `clips/`. |
| `pipeline/presenters.py` | Rotate seven presenters equally (and outfits for saree/young), en-IN voices, talking clips or still motion, strip photo backgrounds. |
| `assets/logos/` | Unmodified official product logos. Sources are listed in `assets/logos/ATTRIBUTION.md`. |
| `fonts/` | Shorts type: Montserrat, Inter, JetBrains Mono (each with `OFL.txt`). Poppins is kept for long-form slides and as a fallback. |
| `requirements.txt` | `google-genai`, `edge-tts`, `Pillow`, `numpy`, `feedparser`, `google-api-python-client`, `google-auth`, `google-auth-oauthlib`, `google-auth-httplib2`. |
| `.gitignore` | Ignores `.venv/`, `out/`, `work/`, `.env*`, `client_secret.json`, `token.json`, media, and `.secrets/`. |
| `tests/test_reliability.py` | Skip gates, title dedupe, Gemini failover, YouTube backoff. |
| `tests/test_tutorials.py` | Tutorial/news mix, picker, description limits. |
| `tests/test_growth.py` | Hooks, titles, CTAs, comments, photo backgrounds. |
| `tests/test_layout.py` | Layout A bands, 7:1 contrast, 2-line titles, 2–3 word captions, result-first hook, bundled fonts, safe zones. |
| `tests/test_long.py` | Long-video caps, slot, dedup, description, chapter marks. |
| `tests/sample_short.json` | Local renderer fixture. It is not a news story and must not be uploaded. |
