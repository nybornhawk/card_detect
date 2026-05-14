"""
Usage:
  python analyze_hand_column_rank_confusion.py --frame 5 --x0 787 --rank_compare_with 7,8,9,10 --out later_to_analyse/frame_000005_compare
  python analyze_hand_column_rank_confusion.py --frame 5 --x0 787 --out later_to_analyse/frame_000005_only_pred
"""

import argparse
import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import recognize_card_ranks as r


def load_templates_with_names(template_dir: Path):
    entries = []
    for p in sorted(template_dir.glob("*.png")):
        rank = p.stem.split("_", 1)[0].upper()
        arr = np.array(Image.open(p).convert("L"))
        mask = r.prune_rank_components(arr > 127)
        mask = r.normalize_mask(mask)
        entries.append({"file": p.name, "rank": rank, "mask": mask})
    return entries


def best_template_for_rank(feat: np.ndarray, entries, rank: str):
    best_name = None
    best_score = -1.0
    for e in entries:
        if e["rank"] != rank:
            continue
        s = float(r.iou_score(feat, e["mask"]))
        if s > best_score:
            best_score = s
            best_name = e["file"]
    return best_name, best_score


def parse_compare_ranks(raw: str) -> list[str]:
    if not raw:
        return []
    out = []
    seen = set()
    for token in raw.split(","):
        rk = r.normalize_rank_text(token.strip().upper())
        if not rk or rk in seen:
            continue
        out.append(rk)
        seen.add(rk)
    return out


def rank_scores(feat: np.ndarray, templates):
    out = {}
    for rk, arrs in templates.items():
        out[rk] = max(float(r.iou_score(feat, t)) for t in arrs)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frame", type=int, required=True)
    ap.add_argument("--x0", type=int, required=True)
    ap.add_argument(
        "--rank_compare_with",
        default="",
        help="Comma-separated ranks to compare templates with, e.g. 7,8,9,10. "
        "If empty, no compare panel will be generated.",
    )
    ap.add_argument("--out", default="later_to_analyse/card_compare_out")
    args = ap.parse_args()
    compare_ranks = parse_compare_ranks(args.rank_compare_with)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    img_path = Path("replay/raw") / f"frame_{args.frame:06d}.png"
    p = subprocess.run(
        ["python", "recognize_card_ranks.py", "--image", str(img_path)],
        capture_output=True,
        text=True,
        check=True,
    )
    res = json.loads(p.stdout)
    img = np.array(Image.open(img_path).convert("RGB"))

    dets = sorted(
        [d for d in res.get("detections", []) if d["bbox"][0] == args.x0],
        key=lambda d: d["bbox"][1],
    )

    # full-frame annotation
    full = Image.fromarray(img)
    dr = ImageDraw.Draw(full)
    if dets:
        col_x0 = min(d["bbox"][0] for d in dets)
        col_x1 = max(d["bbox"][2] for d in dets)
        col_y0 = min(d["bbox"][1] for d in dets)
        col_y1 = max(d["bbox"][3] for d in dets)
        for k in range(3):
            dr.rectangle((col_x0 - k, col_y0 - k, col_x1 + k, col_y1 + k), outline=(255, 170, 0))
        dr.text((col_x0 + 2, max(0, col_y0 - 18)), f"suspect column x={args.x0}", fill=(255, 170, 0))
    for i, d in enumerate(dets, 1):
        x0, y0, x1, y1 = d["bbox"]
        color = (255, 70, 70) if compare_ranks and d["rank"] in set(compare_ranks) else (70, 220, 120)
        for k in range(2):
            dr.rectangle((x0 - k, y0 - k, x1 + k, y1 + k), outline=color)
        dr.text((x0 + 2, max(0, y0 - 14)), f"#{i} {d['rank']} {d['score']:.3f}", fill=color)
    full.save(out_dir / "frame_annotated.png")

    templates = {}
    entries = []
    if compare_ranks:
        templates = r.load_templates(Path("templates"))
        entries = load_templates_with_names(Path("templates"))

    summary = []
    for i, d in enumerate(dets, 1):
        x0, y0, x1, y1 = d["bbox"]
        crop = img[y0:y1, x0:x1]
        fg = r.extract_foreground_mask(crop)
        if fg is None:
            continue
        card_info = {
            "card_idx": i,
            "bbox": d["bbox"],
            "pred": d["rank"],
            "pred_score": round(float(d["score"]), 4),
        }

        crop_img = Image.fromarray(crop).resize((crop.shape[1] * 8, crop.shape[0] * 8), Image.NEAREST)
        fg_img = Image.fromarray((fg.astype(np.uint8) * 255), mode="L").convert("RGB")
        fg_img = fg_img.resize((crop.shape[1] * 8, crop.shape[0] * 8), Image.NEAREST)
        tile_w = crop_img.width
        left = 20
        gap = 30
        x_fg = left + tile_w + gap

        panel_w = 980
        panel = Image.new("RGB", (panel_w, 780), (250, 248, 244))
        pd = ImageDraw.Draw(panel)
        pd.text(
            (20, 16),
            f"frame_{args.frame:06d} card#{i} bbox={d['bbox']} pred={d['rank']} score={d['score']:.4f}",
            fill=(40, 30, 25),
        )
        pd.text((20, 44), "compare_with=(none)", fill=(60, 40, 30))

        panel.paste(crop_img, (left, 90))
        pd.rectangle((left, 90, left + crop_img.width, 90 + crop_img.height), outline=(170, 120, 80), width=2)
        pd.text((left, 90 + crop_img.height + 8), "crop", fill=(80, 60, 45))

        panel.paste(fg_img, (x_fg, 90))
        pd.rectangle((x_fg, 90, x_fg + fg_img.width, 90 + fg_img.height), outline=(120, 120, 120), width=2)
        pd.text((x_fg, 90 + fg_img.height + 8), "foreground mask", fill=(70, 70, 70))

        if compare_ranks:
            feat = r.normalize_mask(fg)
            s_all = rank_scores(feat, templates)
            top5 = sorted(s_all.items(), key=lambda kv: kv[1], reverse=True)[:5]

            compare_results = []
            for rk in compare_ranks:
                tpl_name, tpl_score = best_template_for_rank(feat, entries, rk)
                compare_results.append(
                    {
                        "rank": rk,
                        "best_score": round(float(tpl_score), 4),
                        "best_tpl": tpl_name,
                    }
                )

            template_tiles = []
            for item in compare_results:
                tpl_name = item["best_tpl"]
                if tpl_name:
                    arr = np.array(Image.open(Path("templates") / tpl_name).convert("L"))
                    im = Image.fromarray(arr).convert("RGB").resize((crop_img.width, crop_img.height), Image.NEAREST)
                else:
                    im = Image.new("RGB", (crop_img.width, crop_img.height), (240, 240, 240))
                template_tiles.append((item, im))

            x_tpl0 = x_fg + tile_w + 40
            panel_w = max(1400, x_tpl0 + len(template_tiles) * (tile_w + gap) + 20)
            panel = Image.new("RGB", (panel_w, 780), (250, 248, 244))
            pd = ImageDraw.Draw(panel)
            pd.text(
                (20, 16),
                f"frame_{args.frame:06d} card#{i} bbox={d['bbox']} pred={d['rank']} score={d['score']:.4f}",
                fill=(40, 30, 25),
            )
            pd.text((20, 44), f"compare_with={','.join(compare_ranks)}", fill=(60, 40, 30))

            panel.paste(crop_img, (left, 90))
            pd.rectangle((left, 90, left + crop_img.width, 90 + crop_img.height), outline=(170, 120, 80), width=2)
            pd.text((left, 90 + crop_img.height + 8), "crop", fill=(80, 60, 45))

            panel.paste(fg_img, (x_fg, 90))
            pd.rectangle((x_fg, 90, x_fg + fg_img.width, 90 + fg_img.height), outline=(120, 120, 120), width=2)
            pd.text((x_fg, 90 + fg_img.height + 8), "foreground mask", fill=(70, 70, 70))

            for j, (item, im_tpl) in enumerate(template_tiles):
                x_tpl = x_tpl0 + j * (tile_w + gap)
                panel.paste(im_tpl, (x_tpl, 90))
                pd.rectangle((x_tpl, 90, x_tpl + im_tpl.width, 90 + im_tpl.height), outline=(100, 150, 220), width=2)
                pd.text(
                    (x_tpl, 90 + im_tpl.height + 8),
                    f"best rank{item['rank']} tpl: {item['best_tpl']} ({item['best_score']:.4f})",
                    fill=(60, 120, 180),
                )

            y_txt = 470
            pd.text((20, y_txt), "Top5 rank scores", fill=(40, 30, 25))
            y_txt += 28
            for rk, sc in top5:
                pd.text((20, y_txt), f"{rk:>10}  {sc:.4f}", fill=(30, 30, 30))
                y_txt += 24

            card_info["rank_compare_with"] = compare_ranks
            card_info["compare"] = compare_results
            card_info["top5"] = [{"rank": rk, "score": round(float(sc), 4)} for rk, sc in top5]

        out_png = out_dir / f"card_{i}_compare.png"
        panel.save(out_png)

        summary.append(card_info)

    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("saved:", out_dir)


if __name__ == "__main__":
    main()
