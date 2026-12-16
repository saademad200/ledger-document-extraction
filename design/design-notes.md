# Design notes

## Plugin icon, 2026-12-16

Brief: an icon for the plugin directory. It must be a square PNG of 512 to 2048 px, under
2 MB, and, in the validator's words, it "may become the listing icon only once: the first
time the plugin is saved or submitted in the developer portal". It has to read at tile
sizes (about 48 to 64 px) on light and dark grounds, and it must claim nothing: no
"certified" or "verified" mark, and no Anthropic, Claude or third-party marks.

Direction: a ledger page with one value framed by a bounding box. The colours come from the
subject: ledger-paper green, paper, bookkeeping ink, and one amber marker for the value.

Tried and changed:

1. A page with a folded corner, and heavy brackets around the value. The fold is the
   stock document icon, the part any document tool would draw. The short, thick brackets read
   as code brackets `[ ]`, not as a bounding box.
2. A near-square page with corner marks and ruled lines. The vertical gaps between the
   marks were a few pixels, so they still read as brackets. The square page read as an app
   card, and the ruled lines read as underlines.
3. A portrait page with four ledger rows and four corner marks, with a gap on every side.
   Kept, with the page scaled 1.1 about the centre for legibility at 48 px.

Considered and rejected: a check mark or a seal, because the icon would then claim a
verification Ledger does not make. Ledger accepts a field only under a certificate and sends
the rest to review. Also rejected: gradients, glow and a second accent, defaults that would
fit any brief.

Tools: cairosvg 2.9.1 (LGPL-3.0) and Pillow (MIT-CMU), used to render only; neither ships
with the plugin. No fonts, images or icon sets are used.

## Plugin demo image, 2026-12-16

Brief: one image for the plugin README that shows what a reading returns: each field's value,
the decision and the reason. It comes from one real run (the Ledger 0.2.1 plugin on Claude
Code 2.1.348, reading the hard-photos train image `inv-0002.jpg` under `d6d94d3addcbf2d4`),
and it says it is one document, not an accuracy measurement.

Layouts compared: the photo strip above a full-width table, and the full photo beside the
table. Kept the second. The table's reasons need width, the full page shows the photo as
Ledger received it, mostly blank, and the two columns come out about the same height.

Changed after the first render: every text size raised to 24 px or more on the source, so
nothing is under 12 px at 880 px; the subtitle reworded to the README's "goes to review".

Considered and rejected: boxes on the photo where each value sits, because the result holds no
box coordinates for this OCR'd page; a "correct" column, because it would read as an
accuracy table; check marks for accepted fields, for the same reason as the icon. The one
misread value carries its generated value in a note under it.

Assets: the photo is a generated document from this repository's hard-photos corpus. Fonts:
Lato and Noto Sans Mono, OFL 1.1, linked and not redistributed. Tools: Google Chrome 138
(headless) to render, Pillow (MIT-CMU) to crop and re-encode.
