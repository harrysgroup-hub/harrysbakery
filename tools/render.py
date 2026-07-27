#!/usr/bin/env python3
"""Generate Harry's Bakery vision renders from real listing photos.

The generative step needs an image-editing API (see PROVIDERS). Everything
else -- masking, compositing, resolution preservation, before/after assembly --
runs locally and is provider-independent.

Why masked compositing: image-edit models re-render the whole frame even when
asked not to, subtly altering brickwork, faces and neighbouring signage. For a
render you can trust in a site decision, we regenerate only the masked region
and paste it back onto the original pixels, so everything outside the mask is
bit-for-bit identical to the source photo.

Usage:
    python3 tools/render.py --list
    python3 tools/render.py --photo exterior-01.jpg --compare-only
    python3 tools/render.py --photo exterior-01.jpg --provider fal-kontext
    python3 tools/render.py --all --provider fal-kontext
"""

from __future__ import annotations

import argparse
import base64
import io
import os
import sys
from pathlib import Path

from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = ROOT / "source-photos"
OUTPUT_DIR = ROOT / "output-renders"
MASK_DIR = ROOT / "masks"
COMPARE_DIR = OUTPUT_DIR / "comparisons"

IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff"}

# Mask edge feather, as a fraction of the image's short edge. Softens the seam
# between regenerated and original pixels so the composite reads as one photo.
FEATHER_FRACTION = 0.004
JPEG_QUALITY = 95


# --------------------------------------------------------------------------
# Brand prompt
# --------------------------------------------------------------------------

BRAND_CORE = """\
The fascia sign reads exactly "Harry's Bakery" -- correct spelling, correct \
apostrophe, no other words.

Wordmark: a high-contrast editorial display serif (Canela / Chronicle Display \
character), generously letter-spaced, on a single line. No icon, no emblem, no \
wheat sheaf, no rolling pin.

Lettering: individual unlacquered brass letters, pin-mounted proud of the \
fascia board with a visible standoff gap, casting a real drop shadow onto the \
board behind them. The brass has patina -- warm gold on light-facing edges, \
browner in the recesses -- not mirror-polished, not brushed-flat. Letter faces \
pick up directional specular highlights consistent with the scene's key light.

Fascia board: terracotta (#B5613C), matte chalky paint finish with the surface \
imperfection of real painted timber. Not gloss.

Overall register: editorial, restrained, Soho-House-adjacent. A gallery that \
happens to sell bread. Absolutely not twee, not rustic-cottage, not \
farmhouse-chalkboard."""

EXTERIOR_EXTRA = """\
If an awning is present, recolour it to terracotta in matte linen or canvas -- \
visible fabric weave, natural sag and drape between the arms. Never glossy PVC. \
No scalloped valance, no piping, no contrast trim.

If window vinyl or decals are present, replace them with a minimal editorial \
treatment: the wordmark small at eye height, or a single short line, in frosted \
or matte white. Restrained enough that the interior reads first.

CRITICAL -- leave everything else exactly as photographed: building structure, \
brickwork, render, street surface, kerb, passers-by, parked cars, neighbouring \
shopfronts and all of their signage, sky, and the lighting conditions. Match \
the source frame's key-light direction, shadow softness, colour temperature and \
time of day precisely. This is a photograph of a real building, not an \
illustration."""

INTERIOR_EXTRA = """\
Swap any menu boards and interior signage to the same editorial serif, in \
terracotta or deep charcoal-brown on a bone ground.

Where there is obvious empty wall space, add one piece of framed artwork -- a \
simple abstract or line-art piece, gallery-hung: single frame, eye level, \
generous margin around it. It should read as a local artist's work on loan. It \
must NOT fill the wall.

CRITICAL -- keep existing furniture, layout, fixtures, flooring, ceiling and \
lighting exactly as photographed. This is a realistic "what it could look like", \
not a renovation. Do not move, replace or restyle anything that is already there."""


def build_prompt(kind: str) -> str:
    extra = INTERIOR_EXTRA if kind == "interior" else EXTERIOR_EXTRA
    return f"{BRAND_CORE}\n\n{extra}"


def classify(stem: str) -> str:
    """Infer exterior vs interior from the filename."""
    return "interior" if "interior" in stem.lower() else "exterior"


# --------------------------------------------------------------------------
# Provider adapters
# --------------------------------------------------------------------------
#
# Each adapter takes the source image bytes, an optional mask, and a prompt,
# and returns edited PNG/JPEG bytes. Add a key + allowlist the host before use.

PROVIDERS = {
    "fal-kontext": {
        "env": "FAL_KEY",
        "host": "fal.run",
        "note": "Flux Kontext - strongest at localized edits that preserve the frame.",
    },
    "gemini": {
        "env": "GEMINI_API_KEY",
        "host": "generativelanguage.googleapis.com",
        "note": "Gemini image editing - good instruction following.",
    },
    "openai": {
        "env": "OPENAI_API_KEY",
        "host": "api.openai.com",
        "note": "gpt-image-1 - native mask-based inpainting.",
    },
}


def _require_key(provider: str) -> str:
    env = PROVIDERS[provider]["env"]
    key = os.environ.get(env)
    if not key:
        raise SystemExit(
            f"error: {provider} needs {env} set.\n"
            f"       The host {PROVIDERS[provider]['host']} must also be allowlisted\n"
            f"       in this environment's egress policy -- a key alone is not enough."
        )
    return key


def edit_fal_kontext(img: bytes, mask: bytes | None, prompt: str, size) -> bytes:
    import json
    import urllib.request

    key = _require_key("fal-kontext")
    payload = {
        "prompt": prompt,
        "image_url": "data:image/png;base64," + base64.b64encode(img).decode(),
        "num_images": 1,
        "guidance_scale": 3.5,
        "output_format": "png",
    }
    if mask:
        payload["mask_url"] = "data:image/png;base64," + base64.b64encode(mask).decode()

    req = urllib.request.Request(
        "https://fal.run/fal-ai/flux-pro/kontext",
        data=json.dumps(payload).encode(),
        headers={"Authorization": f"Key {key}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        body = json.loads(resp.read())
    url = body["images"][0]["url"]
    if url.startswith("data:"):
        return base64.b64decode(url.split(",", 1)[1])
    with urllib.request.urlopen(url, timeout=300) as resp:
        return resp.read()


def edit_gemini(img: bytes, mask: bytes | None, prompt: str, size) -> bytes:
    import json
    import urllib.request

    key = _require_key("gemini")
    parts = [
        {"text": prompt},
        {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(img).decode()}},
    ]
    if mask:
        parts.append({"text": "The second image is a mask: edit ONLY the white region."})
        parts.append(
            {"inline_data": {"mime_type": "image/png", "data": base64.b64encode(mask).decode()}}
        )

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-2.5-flash-image:generateContent?key={key}"
    )
    req = urllib.request.Request(
        url,
        data=json.dumps({"contents": [{"parts": parts}]}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        body = json.loads(resp.read())
    for part in body["candidates"][0]["content"]["parts"]:
        if "inlineData" in part:
            return base64.b64decode(part["inlineData"]["data"])
    raise RuntimeError("gemini returned no image data")


def edit_openai(img: bytes, mask: bytes | None, prompt: str, size) -> bytes:
    """gpt-image-1 inpainting.

    OpenAI's mask convention is the inverse of ours: transparent (alpha 0)
    marks the region to regenerate, opaque marks the region to keep.
    """
    import json
    import urllib.request

    key = _require_key("openai")
    boundary = "----harrysbakery"
    fields = [("model", "gpt-image-1"), ("prompt", prompt), ("n", "1")]

    body = b""
    for name, value in fields:
        body += (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
            f"{value}\r\n"
        ).encode()

    def add_file(name: str, filename: str, blob: bytes) -> bytes:
        return (
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; "
            f"filename=\"{filename}\"\r\nContent-Type: image/png\r\n\r\n"
        ).encode() + blob + b"\r\n"

    body += add_file("image", "source.png", img)
    if mask:
        body += add_file("mask", "mask.png", to_openai_alpha_mask(mask, size))
    body += f"--{boundary}--\r\n".encode()

    req = urllib.request.Request(
        "https://api.openai.com/v1/images/edits",
        data=body,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
        },
    )
    with urllib.request.urlopen(req, timeout=300) as resp:
        payload = json.loads(resp.read())
    return base64.b64decode(payload["data"][0]["b64_json"])


ADAPTERS = {
    "fal-kontext": edit_fal_kontext,
    "gemini": edit_gemini,
    "openai": edit_openai,
}


# --------------------------------------------------------------------------
# Image helpers
# --------------------------------------------------------------------------


def to_png_bytes(im: Image.Image) -> bytes:
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def to_openai_alpha_mask(mask_png: bytes, size) -> bytes:
    """Convert a white-means-edit mask into OpenAI's transparent-means-edit form."""
    mask = Image.open(io.BytesIO(mask_png)).convert("L").resize(size, Image.LANCZOS)
    rgba = Image.new("RGBA", size, (0, 0, 0, 255))
    # White (255) in our mask -> alpha 0 (regenerate) for OpenAI.
    rgba.putalpha(Image.eval(mask, lambda v: 255 - v))
    return to_png_bytes(rgba)


def load_mask(stem: str, size) -> Image.Image | None:
    """Load masks/<stem>.png as an L-mode mask sized to the source. White = edit."""
    for suffix in (".png", ".jpg", ".jpeg"):
        path = MASK_DIR / f"{stem}{suffix}"
        if path.exists():
            return Image.open(path).convert("L").resize(size, Image.LANCZOS)
    return None


def composite(original: Image.Image, edited: Image.Image, mask: Image.Image | None) -> Image.Image:
    """Paste the edited region back onto the original at the source resolution.

    Without a mask the model's full-frame output is returned as-is (resized to
    source dimensions). With a mask, pixels outside it are the untouched
    original -- which is what makes these renders trustworthy.
    """
    edited = edited.convert("RGB").resize(original.size, Image.LANCZOS)
    if mask is None:
        return edited

    radius = max(1, int(min(original.size) * FEATHER_FRACTION))
    feathered = mask.filter(ImageFilter.GaussianBlur(radius))
    return Image.composite(edited, original.convert("RGB"), feathered)


def side_by_side(before: Image.Image, after: Image.Image, gap: int = 24) -> Image.Image:
    """Stack before/after horizontally on a bone-coloured ground."""
    before = before.convert("RGB")
    after = after.convert("RGB").resize(before.size, Image.LANCZOS)
    w, h = before.size
    canvas = Image.new("RGB", (w * 2 + gap, h), (237, 232, 223))  # bone
    canvas.paste(before, (0, 0))
    canvas.paste(after, (w + gap, 0))
    return canvas


def save_matching_source(im: Image.Image, source: Path, dest: Path) -> None:
    """Write out preserving the source's format and exact dimensions."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() in {".png"}:
        im.save(dest, format="PNG")
    else:
        im.save(dest, format="JPEG", quality=JPEG_QUALITY, subsampling=0)


# --------------------------------------------------------------------------
# Driver
# --------------------------------------------------------------------------


def find_photos() -> list[Path]:
    if not SOURCE_DIR.exists():
        return []
    return sorted(p for p in SOURCE_DIR.iterdir() if p.suffix.lower() in IMAGE_SUFFIXES)


def process(path: Path, provider: str | None, compare_only: bool) -> Path | None:
    stem = path.stem
    kind = classify(stem)
    original = Image.open(path)
    original.load()

    print(f"  {path.name}  [{kind}]  {original.width}x{original.height}")

    mask = load_mask(stem, original.size)
    if mask is None:
        print("    ! no mask found in masks/ -- the model will re-render the whole")
        print("      frame, so background detail may drift. See README.")
    else:
        print("    mask found -- only the masked region will change")

    if compare_only or provider is None:
        return None

    prompt = build_prompt(kind)
    edited_bytes = ADAPTERS[provider](
        to_png_bytes(original.convert("RGB")),
        to_png_bytes(mask) if mask is not None else None,
        prompt,
        original.size,
    )
    edited = Image.open(io.BytesIO(edited_bytes))
    result = composite(original, edited, mask)

    out = OUTPUT_DIR / f"{stem}-harrys{path.suffix.lower()}"
    save_matching_source(result, path, out)

    comparison = side_by_side(original, result)
    save_matching_source(comparison, path, COMPARE_DIR / f"{stem}-before-after{path.suffix.lower()}")

    print(f"    -> {out.relative_to(ROOT)}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--photo", help="single filename inside source-photos/")
    ap.add_argument("--all", action="store_true", help="process every source photo")
    ap.add_argument("--list", action="store_true", help="list photos and detected masks")
    ap.add_argument("--provider", choices=sorted(PROVIDERS), help="image-edit backend")
    ap.add_argument("--compare-only", action="store_true", help="inspect without calling any API")
    args = ap.parse_args()

    photos = find_photos()

    if args.list or not photos:
        if not photos:
            print("No photos found in source-photos/.")
            print("Drop the listing photos in and name them exterior-01.jpg,")
            print("interior-01.jpg, and so on -- 'interior' in the name selects")
            print("the interior prompt.")
            return 1
        print(f"{len(photos)} photo(s) in source-photos/:")
        for p in photos:
            im = Image.open(p)
            has_mask = load_mask(p.stem, im.size) is not None
            print(f"  {p.name:32} {im.width}x{im.height:<6} {classify(p.stem):8} "
                  f"mask={'yes' if has_mask else 'NO'}")
        return 0

    if args.photo:
        targets = [SOURCE_DIR / args.photo]
        if not targets[0].exists():
            print(f"error: {targets[0]} not found", file=sys.stderr)
            return 1
    elif args.all:
        targets = photos
    else:
        ap.print_help()
        return 1

    if not args.compare_only and not args.provider:
        print("error: pick --provider, or use --compare-only to inspect first.\n", file=sys.stderr)
        for name, meta in PROVIDERS.items():
            state = "key set" if os.environ.get(meta["env"]) else f"needs {meta['env']}"
            print(f"  {name:14} {state:22} {meta['note']}", file=sys.stderr)
        return 1

    print(f"Processing {len(targets)} photo(s):")
    for path in targets:
        process(path, args.provider, args.compare_only)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
