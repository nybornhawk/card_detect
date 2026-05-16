"""
python wenbo_export_prompt_mask_steps.py --image replay/raw/frame_000099.png --out later_to_analyse/frame_000099_mask_steps_manual

Export prompt-mask debug images for a single frame.

Outputs:
  01_mask_m0_build_text.png
  02_mask_m1_after_prompt_remove.png
  03_mask_prompt_removed_delta.png

Usage:
  python wenbo_export_prompt_mask_steps.py --image replay/raw/frame_000099.png --out later_to_analyse/frame_000099_mask_steps
"""

import argparse
from pathlib import Path

import numpy as np
from PIL import Image

import recognize_card_ranks as r


def save_binary_mask(path: Path, mask: np.ndarray) -> None:
    arr = (mask.astype(np.uint8) * 255)
    Image.fromarray(arr, mode="L").save(path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True, help="Input frame image path.")
    ap.add_argument("--out", required=True, help="Output directory.")
    args = ap.parse_args()

    img_path = Path(args.image)
    if not img_path.exists():
        raise FileNotFoundError(f"Image not found: {img_path}")

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    img = np.array(Image.open(img_path).convert("RGB"))

    # m0: raw text/ink mask around card-like white zones.
    m0 = r.build_text_mask_near_cards(img)
    # m1: after carving center action buttons.
    m1, removed_prompt = r.suppress_action_prompt_buttons(m0, img, return_removed=True)

    save_binary_mask(out_dir / "01_mask_m0_build_text.png", m0)
    save_binary_mask(out_dir / "02_mask_m1_after_prompt_remove.png", m1)
    save_binary_mask(out_dir / "03_mask_prompt_removed_delta.png", removed_prompt)

    readme = [
        "Mask Step Meanings",
        "",
        "01_mask_m0_build_text.png",
        "  m0 from build_text_mask_near_cards(img).",
        "  It contains black/red text-like foreground near white card zones.",
        "",
        "02_mask_m1_after_prompt_remove.png",
        "  m1 after suppress_action_prompt_buttons(m0, img).",
        "  This removes central action buttons (no-play / hint / play) from m0.",
        "",
        "03_mask_prompt_removed_delta.png",
        "  Pixel delta removed by prompt carve.",
        "  Equals: m0 AND (NOT m1).",
        "",
        f"image={img_path}",
        f"m0_sum={int(m0.sum())}",
        f"m1_sum={int(m1.sum())}",
        f"removed_sum={int(removed_prompt.sum())}",
    ]
    (out_dir / "README.txt").write_text("\n".join(readme), encoding="utf-8")

    print("saved:", out_dir)


if __name__ == "__main__":
    main()

