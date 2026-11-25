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

Original outfits (`saree/green-gold`, `young/green-hoodie`) also have a small
library of loopable gesture clips under `assets/presenters/clips/` (`talking`,
`pointing`, `idle`, `wave`). Audio is stripped; a short crossfade is pre-baked
so each file loops cleanly. The renderer prefers a clip-backed outfit when
assigning a presenter, plays mouth-moving clips while TTS is active, switches
to `idle` during silences, and falls back to the still cutout + talk pulse
when no clips exist for that outfit.

