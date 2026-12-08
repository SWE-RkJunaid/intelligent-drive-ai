# Vehicle detection model

Your custom YOLOv11s model. Nothing here was trained or modified by this project.

## Files

| File | SHA-256 |
|------|---------|
| `best.pt` (read-only) | `70eb76585c5aae51d3c7cacad41600802a72633331481900af1c2dc328785fb9` |
| `data.yaml` | `3d89c950af830c0a732a4ae6e524868082e33283888060b5c02b1f54cf875ccc` |
| `best.onnx` | `c190b1b25d453de23828504b2a7ade38fd4340abdba444a14a7caace1dcd1293` |

Source: `~/Downloads/best.pt` and `~/Downloads/HighwaySafetyAI-Detection/data.yaml`, confirmed 2026-12-07.

## Checkpoint

- YOLOv11s, 9.4 million parameters; classes `BIKE, BUS, CAR, MAN, TRUCK`.
- Trained at `imgsz=640` for 10 epochs with Ultralytics 8.4.230.
- Dataset: Roboflow HighwaySafetyAI-Detection v2 (CC BY 4.0), images **stretched** to 512x512.
- Licence recorded in the weights: AGPL-3.0. Check this before commercial or closed-source use.

## Export

`imgsz=512, nms=True, simplify=True, conf=0.25, iou=0.45, max_det=100`. Runtime threshold: 0.314.

## Measured accuracy of best.pt (AP50, %)

| Split | Size | mAP50 | mAP50-95 | BIKE | BUS | CAR | MAN | TRUCK |
|-------|------|-------|----------|------|-----|-----|-----|-------|
| valid (199 images) | 640 | 74.0 | 52.1 | 88.1 | 68.6 | 91.4 | 32.7 | 89.4 |
| valid | 512 | 73.7 | 49.8 | 86.9 | 62.3 | 90.0 | 43.5 | 86.0 |
| test (98 images) | 640 | 81.9 | 55.5 | 83.7 | 72.7 | 93.6 | 75.1 | 84.6 |
| test | 512 | 81.9 | 56.0 | 81.5 | 74.7 | 93.2 | 72.4 | 87.9 |

Previously reported: mAP50 76.4 (CAR 91.5, TRUCK 90.9, BIKE 87.1). These figures were **not reproduced exactly**; the checkpoint stores 74.3 from its own validation. On 2026-12-08 you confirmed this `best.pt` as the model to keep, so the measured figures above are the ones that apply.

## At the runtime threshold (0.314, size 512, `best.onnx`)

| Class | valid precision / recall | test precision / recall |
|-------|--------------------------|--------------------------|
| BIKE | 81.0 / 86.4 | 79.2 / 70.4 |
| BUS | 54.5 / 64.3 | 80.0 / 60.0 |
| CAR | 84.4 / 81.8 | 86.0 / 90.7 |
| MAN | 46.2 / 40.0 (6 of 15) | 69.2 / 69.2 (9 of 13) |
| TRUCK | 83.9 / 81.7 | 86.7 / 81.2 |

`best.onnx` matched `best.pt` on all 471 detections over the 297 images (box IoU 1.000, score difference 0.0000).

## Limitations

- **Pedestrians (MAN) are often missed.** Do not rely on pedestrian detection. There are only 28 labelled people in valid and test together, so the figure itself is uncertain.
- Accuracy is measured on this dataset only, not on your camera or roads.
- Camera frames are stretched to a square to match training. The effect on 16:9 footage has not been measured.
