#!/usr/bin/env python3
"""Verify best.pt against data.yaml and export best.onnx. Never trains, never edits best.pt.

Run with the model environment: make export-model
"""

import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

os.environ.setdefault("YOLO_OFFLINE", "true")  # no update checks or analytics
os.environ.setdefault("YOLO_AUTOINSTALL", "false")  # never install packages by itself

from ultralytics import YOLO, __version__, settings  # noqa: E402
from ultralytics.utils import YAML  # noqa: E402

MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "vehicle_detection"
EXPECTED_NAMES = {0: "BIKE", 1: "BUS", 2: "CAR", 3: "MAN", 4: "TRUCK"}
EXPORT = {"imgsz": 512, "nms": True, "simplify": True, "conf": 0.25, "iou": 0.45, "max_det": 100}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    weights, data = MODEL_DIR / "best.pt", MODEL_DIR / "data.yaml"
    for path in (weights, data):
        if not path.is_file():
            sys.exit(f"Missing {path}")
    before = sha256(weights)
    settings.update({"sync": False})

    model = YOLO(str(weights), task="detect")
    names = dict(enumerate(YAML.load(str(data))["names"]))
    if not (model.task == "detect" and model.names == names == EXPECTED_NAMES):
        sys.exit(f"Class mismatch. weights={model.names} data.yaml={names}")
    architecture = model.model.yaml.get("yaml_file", "")
    if not architecture.startswith("yolo11"):
        sys.exit(f"Expected a YOLOv11 model, found '{architecture}'")
    train_args = model.ckpt.get("train_args", {})

    exported = Path(model.export(format="onnx", **EXPORT))
    if sha256(weights) != before:
        sys.exit("best.pt changed during export")

    manifest = {
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ultralytics": __version__,
        "architecture": architecture,
        "trained_imgsz": train_args.get("imgsz"),
        "trained_epochs": train_args.get("epochs"),
        "export": EXPORT,
        "names": [names[i] for i in sorted(names)],
        "sha256": {p.name: sha256(p) for p in (weights, data, exported)},
    }
    (MODEL_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
