# Presenters

Pixar-style 3D hosts who present every Short and every long 16:9 tutorial.
Background photos are not used.

| Id | Character | Voice |
|---|---|---|
| `saree` | Saree teacher (female) | `en-IN-NeerjaNeural` (fallback `en-IN-NeerjaExpressiveNeural`) |
| `young` | Young tech teacher (male) | `en-IN-PrabhatNeural` (fallback `en-IN-GurpreetNeural`) |

Each character has the original outfit plus four colour/style variants. PNG
cutouts (transparent) are what the renderer composites; the matching JPG is the
source still (plain navy `#0B1A3A`, 3:4, waist-up).

The pipeline alternates the two presenters equally (`data/state.json`
`last_presenter`) and rotates outfits so a character does not wear the same
outfit as last time (`last_outfit`).

Every outfit has a small library of loopable gesture clips under
`assets/presenters/clips/{presenter}/{outfit}/` (`talking`, `pointing`,
`idle`, `wave`). Audio is stripped; a short crossfade is pre-baked so each
file loops cleanly. Outfit rotation walks all five outfits per character
and skips the one worn last; each assignment uses that outfit's own clips.
The renderer plays mouth-moving clips while TTS is active, switches to
`idle` during silences longer than ~250 ms, uses `pointing` while a command
or terminal card is on screen, and uses `wave` on the hook/title and the
long-video recap/outro. Shorts end cards stay presenter-free. If a pack or
kind is missing, the still cutout + amplitude bob is used instead.

Clips are opaque H.264 (no alpha). At composite time a soft rectangular
edge mask fades the plate into the navy canvas so a hard boxed rectangle
does not show. A colour-key of the clip navy is not used, because it would
eat the young teacher's navy hoodie and the royal-blue saree.

