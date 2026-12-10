"""Compare A1 and A2 variants on named PNGs and export grids and metrics."""

import argparse
import csv
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from core.algorithms import color_constancy, hair_removal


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


def metrics(rgb, hair_mask):
    lab = cv2.cvtColor(rgb.astype(np.float32) / 255, cv2.COLOR_RGB2LAB)
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    return {
        **dict(zip(("whole_image_l", "whole_image_a", "whole_image_b"), lab.mean(axis=(0, 1)))),
        "whole_image_laplacian_variance": cv2.Laplacian(gray, cv2.CV_64F).var(),
        "detected_hair_fraction": "" if hair_mask is None else float(hair_mask.mean()),
    }


def compare(path, category, output):
    with Image.open(path) as source:
        rgb = np.asarray(source.convert("RGB"))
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
        rows.append({"image_id": path.stem, "category": category,
                     "params": "original" if params is None else json.dumps(params),
                     **metrics(result, mask)})
    grid.save(output / f"{category}_{path.stem}.png")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--color", nargs="+", type=Path, required=True)
    parser.add_argument("--hair", nargs="+", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows = [
        row for category, paths in (("color", args.color), ("hair", args.hair))
        for path in paths for row in compare(path, category, args.output)
    ]
    with (args.output / "metrics.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} rows saved")


if __name__ == "__main__":
    main()
