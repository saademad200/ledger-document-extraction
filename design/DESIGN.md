# Design contract

Ledger's visual assets so far: the plugin icon. Each new visual adds its tokens here.

## Principle

Show what Ledger does, not what it promises. Ledger reads a value off a page and records
where it read it, so the icon shows a ledger page with one value framed by a bounding box.
No visual claims verification or certification: no check marks, seals or badges.

## Colour

One accent. Hex is what the SVG uses; OKLCH is for deriving ramps later.

| Token | Hex | OKLCH | Use |
|---|---|---|---|
| ground | `#1F4A3A` | oklch(0.373 0.056 167) | Ledger-paper green, full bleed behind the page |
| paper | `#F4F7EF` | oklch(0.972 0.011 123) | The page |
| ink | `#173B2F` | oklch(0.322 0.047 169) | The bounding box's corner marks |
| header | `#2E5A49` | oklch(0.430 0.057 167) | The page's header line |
| rows | `#9DB4A6` | oklch(0.748 0.032 159) | Ledger rows, descriptions and amounts |
| amber | `#D98E1F` | oklch(0.707 0.145 70) | The one value that was read; the only accent |

Contrast, WCAG formula: ink on paper 11.39:1, paper on ground 9.24:1, header on paper
7.25:1. Amber on paper (2.47:1) and rows on paper (2.04:1) are fills, not text; the corner
marks carry the meaning.

## Shape

- The page: a portrait rectangle, corner radius 28 on a 1024 grid.
- Rows: pill bars 52 high, on a 136 pitch, in two columns (description, amount).
- The bounding box: four square-capped corner marks, stroke 24, with a gap on every side so
  they read as a box around a value rather than as brackets.
- Everything on the ground is scaled 1.1 about the centre. The page stays inside a rounded
  tile mask of 22% radius.

## Files

- `design/icon/icon.svg`: the source.
- `design/icon/render.py`: renders `plugin/.claude-plugin/icon.png` (1024 px) and, with
  `--preview`, a review sheet at 256 to 32 px on light and dark grounds.
- `design/design-notes.md`: what was tried and why it changed.
