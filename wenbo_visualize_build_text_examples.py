from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import List, Tuple

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as ndi

import recognize_card_ranks as r


@dataclass
class Comp:
    cid: int
    x0: int
    y0: int
    x1: int
    y1: int
    area: int


def parse_frames(text: str) -> List[int]:
    vals: List[int] = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        vals.append(int(part))
    return vals


def overlay_mask(img: np.ndarray, mask: np.ndarray, color: Tuple[int, int, int], alpha: float = 0.65) -> np.ndarray:
    out = img.astype(np.float32).copy()
    m = mask.astype(bool)
    if m.any():
        c = np.array(color, dtype=np.float32)
        out[m] = out[m] * (1.0 - alpha) + c * alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def find_components(mask: np.ndarray) -> List[Comp]:
    labels, n = ndi.label(mask.astype(bool))
    objs = ndi.find_objects(labels)
    comps: List[Comp] = []
    for i in range(1, n + 1):
        sl = objs[i - 1]
        if sl is None:
            continue
        y0, y1 = sl[0].start, sl[0].stop
        x0, x1 = sl[1].start, sl[1].stop
        area = int((labels[sl] == i).sum())
        comps.append(Comp(cid=i, x0=x0, y0=y0, x1=x1, y1=y1, area=area))
    return comps


def comp_matches_detection(comp: Comp, detections: List[r.DetectResult]) -> bool:
    cx = (comp.x0 + comp.x1) / 2.0
    cy = (comp.y0 + comp.y1) / 2.0
    for det in detections:
        dx0, dy0, dx1, dy1 = det.bbox
        if dx0 <= cx <= dx1 and dy0 <= cy <= dy1:
            return True
        ix0 = max(comp.x0, dx0)
        iy0 = max(comp.y0, dy0)
        ix1 = min(comp.x1, dx1)
        iy1 = min(comp.y1, dy1)
        if ix1 > ix0 and iy1 > iy0:
            return True
    return False


def draw_boxes(img: np.ndarray, boxes: List[Tuple[int, int, int, int, Tuple[int, int, int], str]]) -> np.ndarray:
    out = Image.fromarray(img)
    d = ImageDraw.Draw(out)
    for x0, y0, x1, y1, color, text in boxes:
        d.rectangle((x0, y0, x1, y1), outline=color, width=2)
        if text:
            d.text((x0 + 2, max(0, y0 - 14)), text, fill=color)
    return np.array(out)


def make_patch(img: np.ndarray, comp: Comp, text: str, color: Tuple[int, int, int], size: Tuple[int, int] = (220, 180)) -> Image.Image:
    h, w = img.shape[:2]
    pad = 10
    x0 = max(0, comp.x0 - pad)
    y0 = max(0, comp.y0 - pad)
    x1 = min(w, comp.x1 + pad)
    y1 = min(h, comp.y1 + pad)
    crop = Image.fromarray(img[y0:y1, x0:x1])
    crop = crop.resize(size, Image.Resampling.NEAREST)
    d = ImageDraw.Draw(crop)
    d.rectangle((0, 0, crop.width - 1, crop.height - 1), outline=color, width=3)
    d.text((6, 6), text, fill=color)
    return crop


def save_panel(path: Path, images: List[Image.Image], cols: int = 3, gap: int = 10, bg: Tuple[int, int, int] = (18, 18, 18)) -> None:
    if not images:
        return
    w = max(im.width for im in images)
    h = max(im.height for im in images)
    rows = (len(images) + cols - 1) // cols
    canvas = Image.new("RGB", (cols * w + (cols + 1) * gap, rows * h + (rows + 1) * gap), color=bg)
    for idx, im in enumerate(images):
        r0 = idx // cols
        c0 = idx % cols
        x = gap + c0 * (w + gap)
        y = gap + r0 * (h + gap)
        canvas.paste(im, (x, y))
    canvas.save(path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", default="43,54,3,127", help="Comma-separated frame indices")
    ap.add_argument("--image-dir", default="replay/raw", help="Input frame directory")
    ap.add_argument("--out", default="later_to_analyse/build_text_mask_examples", help="Output dir")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    templates = r.load_templates(Path("templates"))
    negatives = r.load_negative_templates(Path("negative_templates"))

    summary: List[str] = []

    for frame_id in parse_frames(args.frames):
        img_path = Path(args.image_dir) / f"frame_{frame_id:06d}.png"
        if not img_path.exists():
            summary.append(f"frame {frame_id}: missing image")
            continue

        img = np.array(Image.open(img_path).convert("RGB"))
        h, w = img.shape[:2]

        white = (img[:, :, 0] > 205) & (img[:, :, 1] > 205) & (img[:, :, 2] > 205)
        card_zone = ndi.binary_dilation(white, structure=np.ones((9, 9), dtype=bool))
        m0 = r.build_text_mask_near_cards(img).astype(bool)

        m1, _removed = r.suppress_action_prompt_buttons(m0.astype(np.uint8), img, return_removed=True)
        m2 = r.suppress_right_jiabei_button(m1, img)
        m3 = r.suppress_thin_horizontal_bridges(m2)
        m3b = m3.astype(bool)

        dets = r.detect_table_ranks(img, templates, negative_templates=negatives)

        # same main candidate roi as detect_table_ranks
        y_min = int(h * 0.22)
        y_max = int(h * 0.46)
        x_min = int(w * 0.11)
        x_max = int(w * 0.89)

        comps = find_components(m3b)
        roi_comps = [c for c in comps if c.y0 >= y_min and c.y0 <= int(h * 0.53) and c.x0 >= x_min and c.x1 <= x_max]
        pos = [c for c in roi_comps if comp_matches_detection(c, dets)]
        neg = [c for c in roi_comps if not comp_matches_detection(c, dets)]

        pos = sorted(pos, key=lambda c: c.area, reverse=True)
        neg = sorted(neg, key=lambda c: c.area, reverse=True)

        boxes = []
        for c in pos[:40]:
            boxes.append((c.x0, c.y0, c.x1, c.y1, (0, 220, 80), "pos"))
        for c in neg[:40]:
            boxes.append((c.x0, c.y0, c.x1, c.y1, (255, 80, 80), "neg"))
        for d in dets:
            x0, y0, x1, y1 = d.bbox
            boxes.append((x0, y0, x1, y1, (255, 230, 30), d.rank))

        roi_box = [(x_min, y_min, x_max, y_max, (80, 170, 255), "table ROI")]

        step0 = draw_boxes(img, roi_box)
        step1 = draw_boxes(overlay_mask(img, white, (120, 255, 120), 0.58), roi_box)
        step2 = draw_boxes(overlay_mask(img, card_zone, (60, 200, 255), 0.45), roi_box)
        step3 = draw_boxes(overlay_mask(img, m0, (255, 90, 90), 0.70), roi_box)
        step4 = draw_boxes(overlay_mask(img, m3b, (255, 210, 80), 0.68), boxes)

        stem = f"frame_{frame_id:06d}"
        frame_dir = out_dir / stem
        frame_dir.mkdir(parents=True, exist_ok=True)

        Image.fromarray(step0).save(frame_dir / "01_original_and_roi.png")
        Image.fromarray(step1).save(frame_dir / "02_white_pixels.png")
        Image.fromarray(step2).save(frame_dir / "03_card_zone_dilation_9x9.png")
        Image.fromarray(step3).save(frame_dir / "04_text_mask_build_text_mask_near_cards.png")
        Image.fromarray(step4).save(frame_dir / "05_filtered_components_pos_neg_and_detections.png")

        patches: List[Image.Image] = []
        for i, c in enumerate(pos[:4], start=1):
            patches.append(make_patch(img, c, f"POS#{i} area={c.area}", (0, 220, 80)))
        for i, c in enumerate(neg[:4], start=1):
            patches.append(make_patch(img, c, f"NEG#{i} area={c.area}", (255, 80, 80)))
        save_panel(frame_dir / "06_component_patch_gallery_pos_vs_neg.png", patches, cols=4)

        readme = [
            f"frame={img_path}",
            "",
            "Steps:",
            "1) white pixels by threshold (r,g,b > 205)",
            "2) 9x9 dilation -> card_zone",
            "3) text mask m0 = (black|red) & card_zone",
            "4) m3 = after prompt-button / jiabei / thin-bridge suppression",
            "5) connected components in table ROI are marked as pos/neg by matching final detections",
            "",
            f"white_sum={int(white.sum())}",
            f"card_zone_sum={int(card_zone.sum())}",
            f"m0_sum={int(m0.sum())}",
            f"m3_sum={int(m3b.sum())}",
            f"table_detections={len(dets)}",
            f"roi_components={len(roi_comps)}",
            f"pos_components={len(pos)}",
            f"neg_components={len(neg)}",
        ]
        (frame_dir / "README.txt").write_text("\n".join(readme), encoding="utf-8")

        summary.append(
            f"frame {frame_id}: det={len(dets)}, roi_comp={len(roi_comps)}, pos={len(pos)}, neg={len(neg)}"
        )

    (out_dir / "README.txt").write_text("\n".join(summary), encoding="utf-8")
    print("saved:", out_dir)


if __name__ == "__main__":
    main()
