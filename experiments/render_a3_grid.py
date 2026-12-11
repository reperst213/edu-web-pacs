"""Render A3 comparison grids for the ISIC 2020 experiment manifest."""

import argparse
import csv
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw

from core.algorithms.segmentation import apply


def render_group(group, ids, files, output):
    grid = Image.new("RGB", (810, 36 + 280 * len(ids)), "white")
    draw = ImageDraw.Draw(grid)
    draw.text((12, 12), f"A3 | {group} | Original (left) / A3 contour (right)", fill="black")
    rows = []
    for index, image_id in enumerate(ids):
        with Image.open(files[image_id]) as source:
            rgb = np.asarray(source.convert("RGB"))
        mask, info = apply(rgb)
        overlay = rgb.copy()
        contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        color = (255, 75, 75) if info["failed"] else (10, 235, 200)
        cv2.drawContours(overlay, contours, -1, color, thickness=4)
        top = 36 + 280 * index
        status = "FLAGGED" if info["failed"] else "ACCEPTED BY RULE"
        draw.text((12, top + 8), f"{image_id} | {status} | area {info['area_ratio']:.1%}", fill=color if info["failed"] else "black")
        for x, data in ((12, rgb), (410, overlay)):
            tile = Image.fromarray(data)
            tile.thumbnail((386, 248), Image.Resampling.LANCZOS)
            grid.paste(tile, (x, top + 26))
        rows.append({"image_id": image_id, "group": group, **info})
    grid.save(output / f"a3_{group}.png")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, default=Path("data_manifest/experiment_photos.csv"))
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    groups = {}
    with args.manifest.open(newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            if row["category"] == "segment":
                groups.setdefault(row["group"], []).append(row["image_name"])
    files = {}
    for path in sorted(args.images.rglob("ISIC_*.png")):
        if path.stem in files:
            parser.error(f"Duplicate PNG ID: {path.stem}")
        files[path.stem] = path
    expected = {image_id for ids in groups.values() for image_id in ids}
    if not expected:
        parser.error("No segment rows in manifest")
    if expected - files.keys():
        parser.error("Missing PNGs: " + ", ".join(sorted(expected - files.keys())))
    args.output.mkdir(parents=True, exist_ok=True)
    rows = [row for group, ids in groups.items() for row in render_group(group, ids, files, args.output)]
    with (args.output / "a3_segment.csv").open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"Rendered {len(rows)} images in {len(groups)} group grids; {sum(row['failed'] for row in rows)} flagged")


if __name__ == "__main__":
    main()
