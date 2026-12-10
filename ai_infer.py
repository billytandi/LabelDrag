"""Detectron2 Mask R-CNN inference backend for LabelDrag's AI Check.

This script is run as a separate process (the labeling app itself stays a
light Qt-only app).  It loads a trained Detectron2 checkpoint, predicts
defect instances on one image, and writes a single JSON object to stdout:

    {
      "ok": true,
      "width": 1150, "height": 1570,
      "instances": [
        {"label": "ERASED", "score": 0.93,
         "box": [x1, y1, x2, y2],
         "points": [[x, y], ...]},
        ...
      ]
    }

On failure it prints ``{"ok": false, "error": "..."}`` and exits non-zero.

Example:
    python ai_infer.py image.jpg \
        --weights model_best.pth \
        --config config.yaml \
        --classes ERASED,SCRATCH,STAIN \
        --score 0.5 --device auto

The config file is optional: without it the standard
``mask_rcnn_R_101_FPN_3x`` architecture is used, which matches the
checkpoint trained by the E3FA notebooks.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

DEFAULT_CLASSES = ("ERASED", "SCRATCH", "STAIN")
DEFAULT_MODEL_CONFIG = "COCO-InstanceSegmentation/mask_rcnn_R_101_FPN_3x.yaml"


def _fail(message: str, code: int = 1) -> None:
    print(json.dumps({"ok": False, "error": message}), flush=True)
    raise SystemExit(code)


def _parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="Image to scan")
    parser.add_argument("--weights", required=True, help="Detectron2 .pth checkpoint")
    parser.add_argument("--config", default="", help="Detectron2 config.yaml")
    parser.add_argument(
        "--classes",
        default=",".join(DEFAULT_CLASSES),
        help="Comma-separated class names in checkpoint order",
    )
    parser.add_argument(
        "--score", type=float, default=0.6, help="Minimum detection score"
    )
    parser.add_argument(
        "--device",
        default="auto",
        choices=("auto", "cpu", "cuda"),
        help="Inference device ('auto' prefers CUDA when available)",
    )
    parser.add_argument(
        "--min-size",
        type=int,
        default=0,
        help="Override MODEL.INPUT.MIN_SIZE_TEST (0 keeps the checkpoint value)",
    )
    parser.add_argument(
        "--max-size",
        type=int,
        default=0,
        help="Override MODEL.INPUT.MAX_SIZE_TEST (0 keeps the checkpoint value)",
    )
    parser.add_argument("--max-instances", type=int, default=100)
    parser.add_argument(
        "--threads", type=int, default=0, help="CPU threads (0 = automatic)"
    )
    return parser.parse_args(argv)


def _build_cfg(args):
    from detectron2.config import get_cfg

    cfg = get_cfg()
    if args.config:
        cfg.merge_from_file(args.config)
    else:
        from detectron2 import model_zoo

        cfg.merge_from_file(model_zoo.get_config_file(DEFAULT_MODEL_CONFIG))

    cfg.MODEL.WEIGHTS = str(args.weights)
    cfg.MODEL.ROI_HEADS.SCORE_THRESH_TEST = float(args.score)
    cfg.MODEL.DETECTIONS_PER_IMAGE = max(1, int(args.max_instances))
    if args.min_size > 0:
        cfg.MODEL.INPUT.MIN_SIZE_TEST = int(args.min_size)
    if args.max_size > 0:
        cfg.MODEL.INPUT.MAX_SIZE_TEST = int(args.max_size)
    if args.device == "cpu":
        cfg.MODEL.DEVICE = "cpu"
    elif args.device == "cuda":
        cfg.MODEL.DEVICE = "cuda"
    else:
        try:
            import torch

            cfg.MODEL.DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:
            cfg.MODEL.DEVICE = "cpu"
    return cfg


def _mask_polygon(mask, width: int, height: int):
    """Convert one boolean mask to a simplified polygon in image pixels."""
    import cv2
    import numpy as np

    m = (mask.astype(np.uint8) * 255) if mask.dtype != np.uint8 else mask
    contours, _ = cv2.findContours(m, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < 3.0:
        return None
    perimeter = cv2.arcLength(contour, True)
    epsilon = max(1.0, 0.01 * perimeter)
    approx = cv2.approxPolyDP(contour, epsilon, True).reshape(-1, 2)
    if len(approx) < 3:
        x, y, w, h = cv2.boundingRect(contour)
        approx = np.array(
            [[x, y], [x + w, y], [x + w, y + h], [x, y + h]], dtype=np.float32
        )
    points = []
    for x, y in approx:
        px = float(min(max(float(x), 0.0), width - 1.0))
        py = float(min(max(float(y), 0.0), height - 1.0))
        points.append([round(px, 2), round(py, 2)])
    return points


def main(argv=None) -> int:
    args = _parse_args(argv)

    if not os.path.isfile(args.image):
        _fail(f"Image not found: {args.image}")
    if not os.path.isfile(args.weights):
        _fail(f"Checkpoint not found: {args.weights}")

    try:
        import numpy as np
        import torch
    except Exception as exc:  # pragma: no cover - environment problem
        _fail(
            "torch/numpy is not available for this interpreter "
            f"({exc}). Install torch + detectron2 or select the right AI "
            "Python interpreter in LabelDrag."
        )

    if args.threads > 0:
        torch.set_num_threads(args.threads)

    try:
        from detectron2.data import detection_utils as utils
        from detectron2.engine import DefaultPredictor
    except Exception as exc:  # pragma: no cover - environment problem
        _fail(
            f"detectron2 is not available for this interpreter ({exc}). "
            "Install it in the AI Python environment."
        )

    try:
        cfg = _build_cfg(args)
        predictor = DefaultPredictor(cfg)
        image = utils.read_image(args.image, format="BGR")
        height, width = image.shape[:2]
        with torch.no_grad():
            outputs = predictor(image)
        instances = outputs["instances"].to("cpu")
    except Exception as exc:  # pragma: no cover - model problem
        detail = traceback.format_exc(limit=3)
        _fail(f"Model inference failed: {exc}\n{detail}")

    classes = [c.strip() for c in args.classes.split(",") if c.strip()]
    results = []
    try:
        scores = instances.scores.numpy()
        boxes = instances.pred_boxes.tensor.numpy()
        labels = instances.pred_classes.numpy()
        masks = instances.pred_masks.numpy() if instances.has("pred_masks") else None
    except Exception as exc:  # pragma: no cover - unexpected output
        _fail(f"Could not read model output: {exc}")

    for i in range(len(scores)):
        cls = int(labels[i])
        label = classes[cls] if 0 <= cls < len(classes) else f"class_{cls}"
        points = None
        if masks is not None and i < len(masks):
            points = _mask_polygon(masks[i], width, height)
        if points is None:
            x1, y1, x2, y2 = [float(v) for v in boxes[i]]
            points = [
                [round(max(0.0, x1), 2), round(max(0.0, y1), 2)],
                [round(min(float(width), x2), 2), round(max(0.0, y1), 2)],
                [round(min(float(width), x2), 2), round(min(float(height), y2), 2)],
                [round(max(0.0, x1), 2), round(min(float(height), y2), 2)],
            ]
        results.append(
            {
                "label": label,
                "score": round(float(scores[i]), 4),
                "box": [round(float(v), 2) for v in boxes[i]],
                "points": points,
            }
        )

    results.sort(key=lambda r: r["score"], reverse=True)
    print(
        json.dumps(
            {
                "ok": True,
                "width": int(width),
                "height": int(height),
                "device": str(cfg.MODEL.DEVICE),
                "count": len(results),
                "instances": results,
            }
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:  # pragma: no cover - last-resort guard
        print(
            json.dumps({"ok": False, "error": f"{exc}\n{traceback.format_exc(limit=3)}"}),
            flush=True,
        )
        raise SystemExit(1)
