"""Evaluate A3 against ISIC Task 1 masks and write per-image metrics."""

import argparse
import csv
from pathlib import Path

import numpy as np
from PIL import Image

from core.algorithms.segmentation import apply


def pairs(images_dir: Path, masks_dir: Path, count: int):
    images = {
        path.stem: path for path in sorted(images_dir.iterdir())
        if path.suffix.lower() in {".jpg", ".jpeg", ".png"}
    }
    masks = {
        path.stem.removesuffix("_segmentation"): path
        for path in sorted(masks_dir.glob("*.png"))
    }
    ids = sorted(images.keys() & masks.keys())
    if len(ids) < count:
        raise ValueError(f"Matched {len(ids)} image/mask pairs; expected at least {count}.")
    return [(image_id, images[image_id], masks[image_id]) for image_id in ids[:count]]


def evaluate(image_path: Path, mask_path: Path) -> dict:
    with Image.open(image_path) as image:
        image = image.convert("RGB")
        original_size = image.size
        image.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
        rgb = np.asarray(image)
    with Image.open(mask_path) as label:
        if label.size != original_size:
            raise ValueError(f"Image/mask size mismatch: {image_path.name}")
        truth = np.asarray(label.convert("L").resize(image.size, Image.Resampling.NEAREST)) > 0
    if not truth.any():
        raise ValueError(f"Empty ground truth mask: {mask_path.name}")
    prediction, info = apply(rgb)
    intersection = np.count_nonzero(prediction & truth)
    return {
        "dice": 2 * intersection / (np.count_nonzero(prediction) + np.count_nonzero(truth)),
        "iou": intersection / np.count_nonzero(prediction | truth),
        "failed": info["failed"],
        "reason": info["reason"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--masks", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--count", type=int, default=50)
    args = parser.parse_args()
    if args.count <= 0:
        parser.error("--count must be positive")
    try:
        rows = [
            {"image_id": image_id, **evaluate(image_path, mask_path)}
            for image_id, image_path, mask_path in pairs(args.images, args.masks, args.count)
        ]
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", newline="", encoding="utf-8") as output:
        writer = csv.DictWriter(output, fieldnames=["image_id", "dice", "iou", "failed", "reason"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} pairs evaluated: {args.output}")


if __name__ == "__main__":
    main()
