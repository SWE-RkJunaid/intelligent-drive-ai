#!/usr/bin/env python3
"""Check best.onnx against best.pt, and both against labels, at the runtime threshold.

Run with the model environment on a folder holding images/ and labels/ (YOLO format):
    .venv-model/bin/python scripts/compare_models.py path/to/split [more splits]
Nothing is written to the dataset.
"""

import statistics
import sys
import time
from collections import Counter
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import load_settings  # noqa: E402
from app.vision.detectors import OnnxDetector, UltralyticsDetector  # noqa: E402
from app.vision.tracker import iou  # noqa: E402

MATCH_IOU = 0.5


def read_labels(path: Path, width: int, height: int):
    boxes = []
    for line in path.read_text().split("\n") if path.is_file() else []:
        parts = line.split()
        if len(parts) < 5:
            continue
        values = [float(v) for v in parts[1:]]
        if len(values) == 4:
            cx, cy, w, h = values
            xs, ys = (cx - w / 2, cx + w / 2), (cy - h / 2, cy + h / 2)
        else:  # polygon: use its bounding box
            xs, ys = values[0::2], values[1::2]
        box = (min(xs) * width, min(ys) * height, max(xs) * width, max(ys) * height)
        boxes.append((int(parts[0]), box))
    return boxes


def match(found, truth):
    """Greedy by confidence. Returns matched (detection, truth index, overlap)."""
    used, pairs = set(), []
    for detection in sorted(found, key=lambda d: -d.conf):
        options = [
            (iou(detection.xyxy, box), index)
            for index, (class_id, box) in enumerate(truth)
            if index not in used and class_id == detection.class_id
        ]
        overlap, index = max(options, default=(0.0, -1))
        if overlap >= MATCH_IOU:
            used.add(index)
            pairs.append((detection, index, overlap))
    return pairs


def main() -> None:
    vision = load_settings().vision
    options = {"imgsz": vision.imgsz, "resize": vision.resize}
    detectors = {
        "pt": UltralyticsDetector(vision.pt, vision.data, **options),
        "onnx": OnnxDetector(vision.onnx, vision.data, **options),
    }
    names = detectors["onnx"].names
    for split in map(Path, sys.argv[1:]):
        images = sorted((split / "images").glob("*"))
        counts = {key: [Counter(), Counter(), Counter()] for key in detectors}  # tp, found, truth
        times = {key: [] for key in detectors}
        total = agreed = 0
        overlaps, score_gaps = [], []
        for path in images:
            image = cv2.imread(str(path))
            truth = read_labels(
                split / "labels" / f"{path.stem}.txt", image.shape[1], image.shape[0]
            )
            outputs = {}
            for key, detector in detectors.items():
                started = time.perf_counter()
                outputs[key] = detector.detect(image, vision.conf)
                times[key].append((time.perf_counter() - started) * 1000)
                tp, found, labelled = counts[key]
                labelled.update(names[c] for c, _ in truth)
                found.update(d.name for d in outputs[key])
                tp.update(d.name for d, _, _ in match(outputs[key], truth))
            reference = [(d.class_id, d.xyxy) for d in outputs["pt"]]
            pairs = match(outputs["onnx"], reference)
            total += max(len(outputs["pt"]), len(outputs["onnx"]))
            agreed += len(pairs)
            for detection, index, overlap in pairs:
                overlaps.append(overlap)
                score_gaps.append(abs(detection.conf - outputs["pt"][index].conf))

        print(f"\n== {split.name}: {len(images)} images, confidence {vision.conf}")
        print(
            f"pt vs onnx: {agreed}/{total} detections agree, mean box IoU "
            f"{statistics.mean(overlaps):.3f}, mean score difference "
            f"{statistics.mean(score_gaps):.4f}, largest {max(score_gaps):.3f}"
        )
        for key, (tp, found, labelled) in counts.items():
            print(f"{key:4}: median {statistics.median(times[key]):.0f} ms per image")
            for name in names:
                precision = tp[name] / found[name] if found[name] else 0.0
                recall = tp[name] / labelled[name] if labelled[name] else 0.0
                print(
                    f"      {name:5} precision {precision:5.1%}  recall {recall:5.1%}"
                    f"  ({tp[name]} of {labelled[name]} objects found)"
                )


if __name__ == "__main__":
    main()
