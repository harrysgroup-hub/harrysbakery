# Harry's Bakery — Churchfield Road vision renders

Photorealistic "what it could look like" renders of the Churchfield Road, Acton
W3 unit rebranded as Harry's Bakery, applied to the actual listing photos.

Unit: ~395 sq ft internal + basement storage, 17 covers inside, outdoor seating
for 4–6. Currently an existing patisserie/coffee shop.

Brand direction is locked in [`brand/harrys-bakery-brand.md`](brand/harrys-bakery-brand.md):
**editorial serif wordmark · terracotta accent · unlacquered brass lettering.**

## Status

The pipeline is built and tested. It needs two things before it can produce renders:

1. **The listing photos** — drop them in `source-photos/`.
2. **An image-editing API** — a key, *and* the provider's host allowlisted in
   this environment's egress policy. Both are required; a key alone will fail,
   because outbound access to these hosts is currently blocked at the proxy.

| Provider | Env var | Host to allowlist |
|---|---|---|
| Flux Kontext (recommended) | `FAL_KEY` | `fal.run` |
| Gemini image | `GEMINI_API_KEY` | `generativelanguage.googleapis.com` |
| OpenAI `gpt-image-1` | `OPENAI_API_KEY` | `api.openai.com` |

Flux Kontext is the recommendation: it's the strongest of the three at localized
edits that leave the rest of the frame alone.

## Usage

```bash
python3 tools/render.py --list                              # inventory + mask status
python3 tools/render.py --all --compare-only                # inspect, no API calls
python3 tools/render.py --photo exterior-01.jpg --provider fal-kontext
python3 tools/render.py --all --provider fal-kontext
```

Name files `exterior-01.jpg`, `interior-01.jpg`, … — `interior` in the filename
selects the interior prompt (menu boards + one gallery-hung artwork) instead of
the exterior one (fascia + awning + window vinyl).

Renders land in `output-renders/` at the source photo's exact resolution and
aspect ratio. Before/after pairs land in `output-renders/comparisons/`.

## Why masks matter

Image-edit models re-render the whole frame even when told not to. Ask one to
change only a shop sign and it will also, subtly, redraw the brickwork, alter
passers-by's faces, and garble the neighbouring shopfront's signage. For a
moodboard that's fine. For judging a real site it isn't — you end up evaluating
a building that doesn't exist.

So the pipeline regenerates only a masked region and composites it back onto
the original pixels. Everything outside the mask is bit-for-bit identical to the
source photograph. This is verified: in testing, a model output that recoloured
the entire frame at the wrong resolution was correctly confined to the mask,
with the rest of the image unchanged at the pixel level.

**To make a mask:** open the photo in any editor, paint the fascia, awning and
window-vinyl areas white on a black background, flatten to greyscale, and save
as `masks/<same-stem>.png`. White = regenerate, black = keep. Edges are
feathered automatically, so the mask doesn't need to be pixel-perfect.

Without a mask the pipeline still runs, but it warns and the full frame is
subject to drift.

## A note on the source photos

Estate-agent listing photos are normally the copyright of the agent or their
photographer. These renders are fine as an internal site-evaluation tool. Before
using them anywhere public — investor deck, planning application, social —
it's worth clearing the underlying photos, and labelling the images as
speculative visualisations so nobody reads them as an existing trading business.

## Layout

```
brand/            locked brand direction
source-photos/    original listing photos  (empty — add yours)
masks/            optional per-photo edit masks
output-renders/   generated renders + comparisons/
tools/render.py   the pipeline
```
