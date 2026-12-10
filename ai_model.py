"""Lightweight OK-sample anomaly detection for LabelDrag.

The user points at a folder of known-good ("OK") images.  The model aligns
every sample to a common low-resolution grid, normalises each image's
brightness, and learns the per-pixel mean and standard deviation.  A new
image is scored by how many standard deviations each (smoothed) pixel
deviates from that OK model; connected bright regions become suggested
bounding boxes ("NG" candidates).

Why this approach:
- No new dependency (Qt only), so the app stays easy to install.
- Works well for fixed-camera / fixed-framing inspection batches: PCB,
  microscopy (SCRATCH/STAIN/ERASED), print defects, etc.
- Fast enough to train on tens of samples in a couple of seconds and to
  score an image in well under a second at the analysis resolution.

It is deliberately conservative (3-D sigma threshold + minimum blob area +
3x3 smoothing) so it suggests regions instead of flooding the user with
single-pixel noise.  Suggestions are ordinary annotations: the user can
move, resize, relabel or delete them before saving.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage, QImageReader

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}

# Analysis grid: longest side.  Small enough to keep pure-Python maths quick,
# large enough to resolve scratches/stains in typical inspection images.
DEFAULT_MAX_DIM = 320
DEFAULT_MAX_SAMPLES = 32
# Floor for the per-pixel std (in normalised units) so identical OK samples
# do not turn sensor noise into infinite z-scores.
_STD_FLOOR = 0.10
# Identical OK samples can make the z-score arbitrarily large; cap the
# number shown to the user so flags/descriptions stay readable.
_MAX_SCORE = 99.9


def _natural_key(path: Path):
    import re

    return [
        int(part) if part.isdigit() else part.casefold()
        for part in re.split(r"(\d+)", path.name)
    ]


def _load_gray(path, max_dim: int, target=None):
    """Decode ``path`` to a grayscale byte list.

    Returns ``(width, height, values, original_width, original_height)`` or
    ``None`` when the file cannot be read.  ``target`` forces an exact
    analysis-grid size (used so every sample lines up); otherwise the image
    is scaled down to ``max_dim`` on its longest side (never upscaled).
    """
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    img = reader.read()
    if img.isNull():
        return None
    orig_w, orig_h = img.width(), img.height()
    if orig_w <= 0 or orig_h <= 0:
        return None
    if target is None:
        scale = min(1.0, max_dim / float(max(orig_w, orig_h)))
        tw = max(1, round(orig_w * scale))
        th = max(1, round(orig_h * scale))
    else:
        tw, th = int(target[0]), int(target[1])
    if (tw, th) != (orig_w, orig_h):
        img = img.scaled(
            tw,
            th,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    img = img.convertToFormat(QImage.Format.Format_Grayscale8)
    stride = img.bytesPerLine()
    buffer = img.constBits()
    if buffer is None:
        return None
    buffer.setsize(img.sizeInBytes())
    data = bytes(buffer)
    values: list[int] = []
    for y in range(th):
        start = y * stride
        values.extend(data[start : start + tw])
    if len(values) != tw * th:
        return None
    return tw, th, values, orig_w, orig_h


def _percentile(hist, total: int, fraction: float) -> float:
    target = total * fraction
    seen = 0
    for value, count in enumerate(hist):
        seen += count
        if seen >= target:
            return float(value)
    return 255.0


def _normalise(values):
    """Robust brightness normalisation: (v - median) / IQR-scale.

    A plain mean/std is not robust enough here: a large NG region can shift
    the image's mean and std so much that every normal pixel looks anomalous.
    Median and the inter-quartile range are dominated by the OK background,
    so the same faint background maps to the same values even when a defect
    covers a noticeable part of the image.
    """
    count = len(values)
    hist = [0] * 256
    for value in values:
        hist[value] += 1
    median = _percentile(hist, count, 0.5)
    q25 = _percentile(hist, count, 0.25)
    q75 = _percentile(hist, count, 0.75)
    scale = max((q75 - q25) / 1.349, 1.0)
    return [(v - median) / scale for v in values]


def _smooth3(values, width: int, height: int):
    """Separable 3x3 box mean (keeps blobs, removes single-pixel noise)."""
    # Horizontal pass.
    tmp = [0.0] * (width * height)
    for y in range(height):
        base = y * width
        for x in range(width):
            lo = x - 1 if x > 0 else 0
            hi = x + 1 if x < width - 1 else width - 1
            tmp[base + x] = (
                values[base + lo] + values[base + x] + values[base + hi]
            ) / (hi - lo + 1)
    # Vertical pass.
    out = [0.0] * (width * height)
    for y in range(height):
        lo = y - 1 if y > 0 else 0
        hi = y + 1 if y < height - 1 else height - 1
        span = hi - lo + 1
        for x in range(width):
            total = 0.0
            for yy in range(lo, hi + 1):
                total += tmp[yy * width + x]
            out[y * width + x] = total / span
    return out


def _components(mask, width: int, height: int, min_area: int):
    """8-connected components of ``mask`` as (x1, y1, x2, y2, max_score)."""
    seen = bytearray(len(mask))
    boxes = []
    for start in range(len(mask)):
        if not mask[start] or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        count = 0
        minx, miny, maxx, maxy = width, height, -1, -1
        while stack:
            point = stack.pop()
            y, x = divmod(point, width)
            count += 1
            if x < minx:
                minx = x
            if x > maxx:
                maxx = x
            if y < miny:
                miny = y
            if y > maxy:
                maxy = y
            for ny in range(max(0, y - 1), min(height, y + 2)):
                base = ny * width
                for nx in range(max(0, x - 1), min(width, x + 2)):
                    idx = base + nx
                    if mask[idx] and not seen[idx]:
                        seen[idx] = 1
                        stack.append(idx)
        if count >= min_area:
            boxes.append([minx, miny, maxx + 1, maxy + 1, count])
    return boxes


def _merge_boxes(boxes, gap: float = 4.0):
    boxes = [list(b) for b in boxes]
    changed = True
    while changed:
        changed = False
        for i in range(len(boxes)):
            a = boxes[i]
            for j in range(i + 1, len(boxes)):
                b = boxes[j]
                if (
                    a[0] - gap <= b[2]
                    and b[0] - gap <= a[2]
                    and a[1] - gap <= b[3]
                    and b[1] - gap <= a[3]
                ):
                    boxes[i] = [
                        min(a[0], b[0]),
                        min(a[1], b[1]),
                        max(a[2], b[2]),
                        max(a[3], b[3]),
                        a[4] + b[4],
                    ]
                    del boxes[j]
                    changed = True
                    break
            if changed:
                break
    return boxes


@dataclass
class Suggestion:
    """A suggested NG region in original-image coordinates."""

    points: list
    score: float
    box: tuple

    def as_flags(self) -> dict:
        return {"ai": True, "score": round(float(self.score), 2)}


class OKSampleModel:
    """Per-pixel anomaly model trained from a folder of good images."""

    def __init__(self, max_dim: int = DEFAULT_MAX_DIM, max_samples: int = DEFAULT_MAX_SAMPLES):
        self.max_dim = int(max_dim)
        self.max_samples = int(max_samples)
        self.folder = ""
        self.width = 0
        self.height = 0
        self.sample_count = 0
        self.skipped = 0
        self.mean: list[float] = []
        self.std: list[float] = []

    @property
    def ready(self) -> bool:
        return self.sample_count > 0 and bool(self.mean)

    def list_samples(self, folder) -> list[Path]:
        root = Path(folder)
        if not root.is_dir():
            raise ValueError(f"Not a folder: {folder}")
        files = sorted(
            (
                p
                for p in root.iterdir()
                if p.is_file() and p.suffix.casefold() in IMAGE_EXTENSIONS
            ),
            key=_natural_key,
        )
        if not files:
            raise ValueError(
                f"No images found in {folder}. Point AI Check at a folder of "
                "known-good (OK) images."
            )
        if len(files) > self.max_samples:
            step = len(files) / float(self.max_samples)
            files = [files[int(i * step)] for i in range(self.max_samples)]
        return files

    def train(self, folder) -> dict:
        """Learn the OK distribution. Raises ValueError with a user message."""
        files = self.list_samples(folder)
        first = _load_gray(files[0], self.max_dim)
        if first is None:
            raise ValueError(f"Cannot decode image: {files[0].name}")
        width, height = first[0], first[1]
        count = width * height
        sums = [0.0] * count
        squares = [0.0] * count
        used = 0
        skipped = 0
        for path in files:
            loaded = (
                first
                if used == 0
                else _load_gray(path, self.max_dim, target=(width, height))
            )
            if loaded is None or loaded[0] != width or loaded[1] != height:
                skipped += 1
                continue
            norm = _normalise(loaded[2])
            for i, value in enumerate(norm):
                sums[i] += value
                squares[i] += value * value
            used += 1
        if used < 2:
            raise ValueError(
                "Need at least 2 readable OK images to build the model "
                f"(got {used})."
            )
        mean = [s / used for s in sums]
        std = []
        for i in range(count):
            var = squares[i] / used - mean[i] * mean[i]
            std.append(max(math.sqrt(max(var, 0.0)), _STD_FLOOR))
        self.folder = str(folder)
        self.width, self.height = width, height
        self.sample_count = used
        self.skipped = skipped
        self.mean, self.std = mean, std
        return {
            "folder": self.folder,
            "used": used,
            "skipped": skipped,
            "width": width,
            "height": height,
            "files": len(files),
        }

    def detect(
        self,
        image_path,
        sigma: float = 3.5,
        min_area_ratio: float = 0.0004,
        max_suggestions: int = 30,
    ) -> list[Suggestion] | None:
        """Score one image; returns suggestions or None if unreadable."""
        if not self.ready:
            raise ValueError("No OK model yet — choose an OK sample folder first.")
        loaded = _load_gray(
            image_path, self.max_dim, target=(self.width, self.height)
        )
        if loaded is None:
            return None
        width, height, values, orig_w, orig_h = loaded
        norm = _normalise(values)
        scores = [
            abs(norm[i] - self.mean[i]) / self.std[i] for i in range(len(norm))
        ]
        smooth = _smooth3(scores, width, height)
        threshold = max(1.0, float(sigma))
        mask = [value >= threshold for value in smooth]
        min_area = max(16, int(width * height * max(0.0, min_area_ratio)))
        raw_boxes = _components(mask, width, height, min_area)
        merged = _merge_boxes(raw_boxes, gap=max(2.0, min(width, height) * 0.01))
        if not merged:
            return []

        sx = orig_w / float(width)
        sy = orig_h / float(height)
        pad_x = max(1.0, width * 0.01)
        pad_y = max(1.0, height * 0.01)
        suggestions: list[Suggestion] = []
        for x1, y1, x2, y2, _area in merged:
            best = 0.0
            for y in range(y1, y2):
                base = y * width
                for x in range(x1, x2):
                    if mask[base + x] and smooth[base + x] > best:
                        best = smooth[base + x]
            if best <= 0:
                continue
            ix1 = max(0.0, min(orig_w - 1.0, (x1 - pad_x) * sx))
            iy1 = max(0.0, min(orig_h - 1.0, (y1 - pad_y) * sy))
            ix2 = max(0.0, min(float(orig_w), (x2 + pad_x) * sx))
            iy2 = max(0.0, min(float(orig_h), (y2 + pad_y) * sy))
            if ix2 - ix1 < 2 or iy2 - iy1 < 2:
                continue
            points = [
                [round(ix1, 2), round(iy1, 2)],
                [round(ix2, 2), round(iy1, 2)],
                [round(ix2, 2), round(iy2, 2)],
                [round(ix1, 2), round(iy2, 2)],
            ]
            suggestions.append(
                Suggestion(
                    points=points,
                    score=min(float(best), _MAX_SCORE),
                    box=(ix1, iy1, ix2, iy2),
                )
            )
        suggestions.sort(key=lambda s: s.score, reverse=True)
        return suggestions[: max(1, int(max_suggestions))]
