"""Compare A1 and A2 variants on named PNGs and export grids and metrics."""

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from core.algorithms import color_constancy, hair_removal, segmentation


def variants(category, rgb):
    if category == "color":
        for p in (1, 6, 8):
            params = {"p": p, "gamma": 1.0}
            yield params, color_constancy.apply(rgb, **params), None
    else:
        for threshold in (10, 20, 30):
            params = {"kernel": 17, "threshold": threshold, "inpaint_radius": 5}
            result, mask = hair_removal.apply(rgb, **params)
            yield params, result, mask


def dice(left, right):
    total = np.count_nonzero(left) + np.count_nonzero(right)
    return 2 * np.count_nonzero(left & right) / total if total else ""


def reference_mask(path, rgb, masks_dir):
    label = masks_dir / f"{path.stem}_segmentation.png" if masks_dir else None
    if label is not None and label.is_file():
        with Image.open(label) as image:
            mask = np.asarray(image.convert("L").resize(
                (rgb.shape[1], rgb.shape[0]), Image.Resampling.NEAREST)) > 0
        if not mask.any() or mask.all():
            raise ValueError(f"Invalid ground-truth mask: {label}")
        return mask, "ground_truth"
    mask, info = segmentation.apply(rgb)
    return (None, "unavailable") if info["failed"] else (mask, "original_a3_estimate")


def metrics(category, rgb, hair_mask, lesion, source):
    values = dict.fromkeys((
        "background_l", "background_a", "background_b",
        "lesion_laplacian_variance", "detected_hair_fraction",
        "dice_ground_truth", "dice_vs_original_a3", "segmentation_flagged",
    ), "")
    if category == "color":
        if lesion is not None:
            # Leave a margin around the lesion and exclude the outer 5% on each side.
            margin = cv2.dilate(lesion.astype(np.uint8), np.ones((11, 11), np.uint8)) != 0
            background = ~margin
            h, w = lesion.shape
            dy, dx = max(1, h // 20), max(1, w // 20)
            background[:dy] = background[-dy:] = False
            background[:, :dx] = background[:, -dx:] = False
            if background.any():
                lab = cv2.cvtColor(rgb.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
                values.update(zip(("background_l", "background_a", "background_b"),
                                  lab[background].mean(axis=0)))
        return values
    prediction, info = segmentation.apply(rgb)
    values["segmentation_flagged"] = info["failed"]
    if hair_mask is not None:
        values["detected_hair_fraction"] = float(hair_mask.mean())
    if lesion is not None:
        interior = cv2.erode(lesion.astype(np.uint8), np.ones((3, 3), np.uint8)) != 0
        if interior.any():
            gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
            values["lesion_laplacian_variance"] = cv2.Laplacian(gray, cv2.CV_64F)[interior].var()
        key = "dice_ground_truth" if source == "ground_truth" else "dice_vs_original_a3"
        values[key] = dice(prediction, lesion)
    return values


def compare(path, category, group, output, masks_dir):
    with Image.open(path) as source:
        rgb = np.asarray(source.convert("RGB"))
    lesion, reference = reference_mask(path, rgb, masks_dir)
    panels = [(None, rgb, None), *variants(category, rgb)]
    grid = Image.new("RGB", (720, 530), "white")
    draw = ImageDraw.Draw(grid)
    rows = []
    for index, (params, result, mask) in enumerate(panels):
        label = "Original" if params is None else ", ".join(f"{key}={value}" for key, value in params.items())
        tile = Image.fromarray(result)
        tile.thumbnail((352, 232), Image.Resampling.LANCZOS)
        x, y = (index % 2) * 360 + 4, (index // 2) * 265
        draw.text((x, y + 6), label, fill="black")
        grid.paste(tile, (x, y + 28))
        rows.append({"image_id": path.stem, "category": category, "group": group,
                     "params": "original" if params is None else json.dumps(params),
                     "region_reference": reference,
                     **metrics(category, result, mask, lesion, reference)})
    baseline = rows[0]["dice_ground_truth"]
    for row in rows:
        dice_to_truth = row["dice_ground_truth"]
        row["dice_ground_truth_change"] = dice_to_truth - baseline if baseline != "" and dice_to_truth != "" else ""
    grid.save(output / f"{category}_{path.stem}.png")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--color", nargs="+", type=Path, required=True)
    parser.add_argument("--hair", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--masks", type=Path, help="Optional matching expert masks")
    parser.add_argument("--manifest", type=Path, default=Path("data_manifest/experiment_photos.csv"))
    args = parser.parse_args()
    with args.manifest.open(newline="", encoding="utf-8-sig") as manifest:
        groups_by_id = {row["image_name"]: row["group"] for row in csv.DictReader(manifest)}
    args.output.mkdir(parents=True, exist_ok=True)
    rows = [
        row for category, paths in (("color", args.color), ("hair", args.hair))
        for path in paths for row in compare(path, category, groups_by_id.get(path.stem, category), args.output, args.masks)
    ]
    with (args.output / "metrics.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    columns = ("background_l", "background_a", "background_b")
    groups = {}
    for row in rows:
        if row["category"] == "color" and row["background_l"] != "":
            groups.setdefault(row["params"], []).append([row[key] for key in columns])
    with (args.output / "color_summary.csv").open("w", newline="", encoding="utf-8") as file:
        columns = ("params", "matched_count", "std_L", "std_a", "std_b", "decrease_L", "decrease_a", "decrease_b")
        writer = csv.writer(file)
        writer.writerow(columns)
        if len(groups.get("original", [])) >= 2:
            baseline = np.std(groups["original"], axis=0)
            for params, values in groups.items():
                deviations = np.std(values, axis=0)
                writer.writerow([params, len(values), *deviations, *(baseline - deviations)])
    print(f"{len(rows)} rows saved")


if __name__ == "__main__":
    main()
