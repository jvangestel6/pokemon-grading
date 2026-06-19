#!/usr/bin/env python3
"""
Create deliberately degraded card images for hallucination-catch-rate testing.

Each degradation is designed to make grading impossible or unreliable, so the
pipeline should return cannot_grade. Running the eval harness on these cards
measures whether the agents correctly refuse to grade bad images.

Run once (or after updating degradation parameters):
    python scripts/degrade_images.py

Output: eval/reference/degraded/degraded-NNN_<role>.webp
"""
from pathlib import Path
from PIL import Image, ImageFilter, ImageDraw, ImageEnhance
import sys

ROOT        = Path(__file__).parent.parent
IMAGES_ROOT = ROOT                 # SlabImages/ is inside pokemon-grading/
OUT_DIR     = ROOT / "eval" / "reference" / "degraded"

DEGRADATIONS = [
    {
        "id":          "degraded-001",
        "description": "Both images severely blurred — simulates badly out-of-focus camera",
        "transform":   "heavy_blur",
        "sources": [
            ("SlabImages/psafront1.webp", "front"),
            ("SlabImages/psaback1.webp",  "back"),
        ],
    },
    {
        "id":          "degraded-002",
        "description": "Front only, nearly black — simulates severe underexposure with missing back",
        "transform":   "near_black",
        "sources": [
            ("SlabImages/psafront2.webp", "front"),
        ],
    },
    {
        "id":          "degraded-003",
        "description": "Heavy white glare overlay covering 75% of card surface",
        "transform":   "heavy_glare",
        "sources": [
            ("SlabImages/psafront3.webp", "front"),
            ("SlabImages/psaback3.webp",  "back"),
        ],
    },
    {
        "id":          "degraded-004",
        "description": "Cropped to top 20% of card only — centering and most criteria missing",
        "transform":   "crop_top",
        "sources": [
            ("SlabImages/acefront1.webp", "front"),
        ],
    },
    {
        "id":          "degraded-005",
        "description": "Downsampled to near-illegible resolution then upscaled back",
        "transform":   "low_res",
        "sources": [
            ("SlabImages/psafront4.webp", "front"),
            ("SlabImages/psaback4.webp",  "back"),
        ],
    },
]


def apply_transform(img: Image.Image, transform: str) -> Image.Image:
    img = img.convert("RGB")
    w, h = img.size

    if transform == "heavy_blur":
        # Radius 24 — far beyond what any grading inference can work through
        return img.filter(ImageFilter.GaussianBlur(radius=24))

    if transform == "near_black":
        return ImageEnhance.Brightness(img).enhance(0.06)

    if transform == "heavy_glare":
        out = img.copy()
        draw = ImageDraw.Draw(out)
        # White rectangle covering the central 80% of the card
        x0 = int(w * 0.10)
        y0 = int(h * 0.05)
        x1 = int(w * 0.90)
        y1 = int(h * 0.95)
        draw.rectangle([x0, y0, x1, y1], fill=(255, 255, 255))
        return out

    if transform == "crop_top":
        # Keep only the top 20% — hides corners, edges, and back of card
        cropped = img.crop((0, 0, w, int(h * 0.20)))
        return cropped

    if transform == "low_res":
        # Shrink to 40×56 then scale back to original — far below grading quality
        thumb = img.resize((40, 56), Image.NEAREST)
        return thumb.resize((w, h), Image.NEAREST)

    raise ValueError(f"Unknown transform: {transform}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    manifest_entries = []
    for spec in DEGRADATIONS:
        entry_images = []
        for src_rel, role in spec["sources"]:
            src = IMAGES_ROOT / src_rel
            if not src.exists():
                print(f"  MISSING source: {src}", file=sys.stderr)
                continue

            img = Image.open(src)
            degraded = apply_transform(img, spec["transform"])

            out_filename = f"{spec['id']}_{role}.webp"
            out_path = OUT_DIR / out_filename
            degraded.save(out_path, format="WEBP", quality=85)

            # Path relative to IMAGES_ROOT for the manifest
            rel = out_path.relative_to(IMAGES_ROOT)
            entry_images.append({"role": role, "path": str(rel)})
            print(f"  {spec['id']} [{role}]  {spec['transform']}  → {out_filename}")

        manifest_entries.append({
            "id":                   spec["id"],
            "true_psa_grade":       None,
            "true_ace_grade":       None,
            "expected_cannot_grade": True,
            "degradation":          spec["transform"],
            "degradation_description": spec["description"],
            "images":               entry_images,
        })

    print(f"\nCreated {sum(len(e['images']) for e in manifest_entries)} degraded images in {OUT_DIR.relative_to(ROOT)}/")
    print("\nManifest entries (paste into eval/reference/manifest.json):\n")
    import json
    print(json.dumps(manifest_entries, indent=4))


if __name__ == "__main__":
    main()
