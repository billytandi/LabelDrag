"""Main window for the LabelDrag annotation tool (PyQt6).

Desktop application:
- Open an image, or a folder of images (Prev/Next navigation + image list)
- Drag on the image to draw a rectangle -> converted to a 4-point polygon
- Select a shape to move it, resize it via handles, or drag its vertices
- Assign labels to annotations; multi-select supported
- Full keyboard shortcuts: undo/redo, copy/cut/paste/duplicate, quick-save
- Save / load LabelMe-compatible JSON (sibling <stem>.json by convention)
- Lossless saves: an existing JSON's version, flags, embedded imageData and
  per-shape extras are preserved; only shapes/dimensions are rewritten
- Auto-save when navigating away from a modified image (progress-safe)
"""

import contextlib
import copy
import io
import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from PyQt6.QtCore import QEventLoop, QSettings, QThread, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QIcon, QImageReader, QIntValidator
from PyQt6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ai_model import OKSampleModel
from annotation import Annotation
from canvas import ImageCanvas

APP_NAME = "LabelDrag"
APP_VERSION = "1.5.1"
_ICON_PATH = Path(__file__).resolve().parent / "assets" / "labeldrag.svg"

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tif", ".tiff"}
_IMAGE_FILTER = "Images (*.png *.jpg *.jpeg *.bmp *.webp *.tif *.tiff);;All files (*.*)"

# AI Check preference: a trained Detectron2 Mask R-CNN checkpoint, run by an
# external Python environment (the labeling app itself stays PyQt6-only).
_AI_SCRIPT = Path(__file__).resolve().parent / "ai_infer.py"
_AI_DEFAULT_CLASSES = "ERASED,SCRATCH,STAIN"
# Fixed low floor sent to the backend so every candidate is cached; the
# per-class floors are applied in the app afterwards. This is what makes
# threshold changes instant (re-filter the cache instead of re-running the
# model). 0.05 is Detectron2's own default test score threshold.
_AI_BACKEND_FLOOR = 0.05


def _ai_defaults() -> tuple[Path | None, Path | None]:
    """Best-guess AI Python interpreter and checkpoint for this checkout.

    Looks for the sibling ``AI`` folder (``../AI/.venv`` and
    ``../AI/E3FA/output/**/model_best.pth``) so the button works out of the
    box on this machine, while remaining a no-op on other installs.
    """
    base = Path(__file__).resolve().parent.parent
    if os.name == "nt":
        python = base / "AI" / ".venv" / "Scripts" / "python.exe"
    else:
        python = base / "AI" / ".venv" / "bin" / "python"
    model = (
        base
        / "AI"
        / "E3FA"
        / "output"
        / "e3fa_b9_trainval_clean_v3b"
        / "model_best.pth"
    )
    if not model.is_file():
        output = base / "AI" / "E3FA" / "output"
        found = []
        if output.is_dir():
            found = sorted(
                output.rglob("model_best.pth"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
        model = found[0] if found else None
    return (python if python.is_file() else None, model if model else None)



class _AIWorker(QThread):
    """Run the external AI backend off the GUI thread, cancellably.

    The backend is started with ``Popen`` so Cancel can actually terminate
    the child process (a 300 s timeout alone cannot be interrupted).  The
    caller spins a local event loop so the window stays responsive.
    """

    done = pyqtSignal(object)  # (returncode, stdout, stderr) or an exception

    def __init__(self, cmd, timeout: int = 300, parent=None):
        super().__init__(parent)
        self._cmd = list(cmd)
        self._timeout = timeout
        self._proc = None
        self.cancelled = False
        self.result = None

    def cancel(self) -> None:
        self.cancelled = True
        proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001 - already exited
                pass

    def run(self) -> None:  # noqa: D401 - Qt entry point
        try:
            proc = subprocess.Popen(
                self._cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            self._proc = proc
            try:
                out, err = proc.communicate(timeout=self._timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                out, err = proc.communicate()
                self.result = subprocess.TimeoutExpired(self._cmd, self._timeout)
                self.done.emit(self.result)
                return
            if self.cancelled:
                self.result = None
                return
            self.result = (proc.returncode, out, err)
        except Exception as exc:  # noqa: BLE001 - surface to the GUI
            self.result = exc
        self.done.emit(self.result)


def _natural_key(path: Path):
    """Sort key where embedded numbers compare numerically (img2 < img10)."""
    return [
        int(part) if part.isdigit() else part.casefold()
        for part in re.split(r"(\d+)", path.name)
    ]


def _flags_to_text(flags: dict) -> str:
    """Render a LabelMe flags dict as editable ``key=value`` lines."""
    lines = []
    for key, value in (flags or {}).items():
        if isinstance(value, bool):
            text = "true" if value else "false"
        elif value is None:
            text = "null"
        else:
            text = str(value)
        lines.append(f"{key}={text}")
    return "\n".join(lines)


def _text_to_flags(text: str) -> dict:
    """Parse ``key=value`` lines (or a JSON object) into a flags dict.

    Booleans use ``true``/``false``; numeric values become int/float; anything
    else stays a string.  Raises ValueError for malformed input so the dialog
    can keep the user on the same screen instead of losing their edits.
    """
    text = (text or "").strip()
    if not text:
        return {}
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSON flags: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("flags JSON must be an object")
        return parsed
    flags: dict = {}
    for number, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, raw = line.partition("=")
        key, raw = key.strip(), raw.strip()
        if not sep or not key:
            raise ValueError(f"line {number}: expected key=value, got {line!r}")
        if raw.casefold() == "true":
            value: object = True
        elif raw.casefold() == "false":
            value = False
        elif raw.casefold() in ("null", "none"):
            value = None
        else:
            try:
                value = int(raw)
            except ValueError:
                try:
                    value = float(raw)
                except ValueError:
                    value = raw
        flags[key] = value
    return flags


def _annotation_signature(annotations) -> tuple:
    """Cheap comparable snapshot of annotations (dirty detection).

    Excludes UI-only fields (colour) and float noise, so an image counts as
    clean again when an edit is undone back to the saved state.
    """
    sig = []
    for ann in annotations:
        points = tuple(
            (round(float(x), 2), round(float(y), 2)) for x, y in ann.points
        )
        sig.append(
            (
                ann.label,
                ann.shape_type,
                points,
                ann.group_id,
                ann.description,
                json.dumps(ann.flags or {}, sort_keys=True, default=str),
                json.dumps(ann.mask, sort_keys=True, default=str)
                if isinstance(ann.mask, dict)
                else ann.mask,
            )
        )
    return tuple(sig)


# ---------------------------------------------------------------------- #
# Dataset validation (headless-friendly): python3 main.py --validate DIR
# ---------------------------------------------------------------------- #
def validate_folder(folder: str) -> int:
    """Check a folder of images + LabelMe JSONs. Returns a process exit code.

    Errors are things a training pipeline would choke on (invalid JSON,
    missing/empty points, empty labels, unreadable images); warnings are
    suspicious but recoverable (out-of-bounds points, size mismatch).
    """
    root = Path(folder)
    if not root.is_dir():
        print(f"error: not a directory: {folder}")
        return 2

    images = sorted(
        (
            p
            for p in root.iterdir()
            if p.is_file() and p.suffix.casefold() in IMAGE_EXTENSIONS
        ),
        key=_natural_key,
    )
    json_files = sorted(root.glob("*.json"), key=_natural_key)
    errors: list[str] = []
    warnings: list[str] = []
    labels: dict[str, int] = {}
    total_shapes = 0
    annotated = 0
    max_points = 0

    for image in images:
        size = QImageReader(str(image)).size()
        if not size.isValid():
            errors.append(f"{image.name}: unreadable image")
            continue
        json_path = image.with_suffix(".json")
        if not json_path.exists():
            continue
        annotated += 1
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001 - report, keep validating
            errors.append(f"{json_path.name}: invalid JSON ({exc})")
            continue
        if not isinstance(data, dict):
            errors.append(f"{json_path.name}: top-level JSON is not an object")
            continue
        shapes = data.get("shapes")
        if not isinstance(shapes, list):
            errors.append(f"{json_path.name}: 'shapes' is missing or not a list")
            continue
        if data.get("imagePath") and data["imagePath"] != image.name:
            warnings.append(
                f"{json_path.name}: imagePath {data['imagePath']!r} != {image.name!r}"
            )
        declared = (data.get("imageWidth"), data.get("imageHeight"))
        if declared != (size.width(), size.height()):
            warnings.append(
                f"{json_path.name}: declares {declared[0]}x{declared[1]}, "
                f"image is {size.width()}x{size.height()}"
            )
        total_shapes += len(shapes)
        seen_shapes: dict[tuple, int] = {}
        for number, shape in enumerate(shapes, 1):
            if not isinstance(shape, dict):
                errors.append(f"{json_path.name} shape {number}: not an object")
                continue
            label = str(shape.get("label") or "").strip()
            if not label:
                errors.append(f"{json_path.name} shape {number}: empty label")
            labels[label or "(empty)"] = labels.get(label or "(empty)", 0) + 1
            points = shape.get("points") or []
            max_points = max(max_points, len(points))
            if not points:
                errors.append(f"{json_path.name} shape {number}: no points")
                continue
            outside = False
            clean_points = []
            for point in points:
                try:
                    x, y = float(point[0]), float(point[1])
                except (TypeError, ValueError, IndexError):
                    errors.append(
                        f"{json_path.name} shape {number}: malformed point {point!r}"
                    )
                    outside = True
                    break
                clean_points.append((x, y))
                if x < -0.5 or y < -0.5 or x > size.width() + 0.5 or y > size.height() + 0.5:
                    outside = True
            if outside:
                warnings.append(
                    f"{json_path.name} shape {number}: point outside the image"
                )
            if len(clean_points) >= 3:
                area = _polygon_area(clean_points)
                if area < 0.5:
                    warnings.append(
                        f"{json_path.name} shape {number}: nearly zero area "
                        f"({area:.2f} px²)"
                    )
                if _polygon_self_intersects(clean_points):
                    warnings.append(
                        f"{json_path.name} shape {number}: self-intersecting polygon"
                    )
                key = (
                    label,
                    tuple((round(px, 2), round(py, 2)) for px, py in clean_points),
                )
                if key in seen_shapes:
                    warnings.append(
                        f"{json_path.name} shape {number}: duplicate of shape "
                        f"{seen_shapes[key]}"
                    )
                else:
                    seen_shapes[key] = number

    annotated_stems = {p.stem for p in json_files}
    image_stems = {p.stem for p in images}
    orphans = sorted(annotated_stems - image_stems, key=str.casefold)

    print(f"{APP_NAME} validation — {root}")
    print(f"  images:           {len(images)}")
    print(f"  annotation files: {len(json_files)} ({annotated} matched to an image)")
    print(f"  shapes:           {total_shapes} (max points/shape: {max_points})")
    if labels:
        print("  labels:           " + ", ".join(
            f"{name} {count}" for name, count in sorted(labels.items())
        ))
    if orphans:
        print(f"  orphan JSONs:     {len(orphans)} (no matching image)")
        for stem in orphans[:10]:
            warnings.append(f"{stem}.json: no matching image")

    for message in warnings:
        print(f"  warning: {message}")
    for message in errors:
        print(f"  ERROR:   {message}")
    print(
        f"summary: {len(errors)} error(s), {len(warnings)} warning(s)"
        + ("" if not errors else " — fix errors before training")
    )
    return 1 if errors else 0


# ---------------------------------------------------------------------- #
# Dataset export (headless): COCO and YOLO
#   python3 main.py --export coco DIR OUT.json
#   python3 main.py --export yolo DIR OUTDIR
# ---------------------------------------------------------------------- #
def _iter_dataset(folder: Path):
    """Yield (image_path, data_or_None) for every image in natural order."""
    images = sorted(
        (
            p
            for p in folder.iterdir()
            if p.is_file() and p.suffix.casefold() in IMAGE_EXTENSIONS
        ),
        key=_natural_key,
    )
    for image in images:
        json_path = image.with_suffix(".json")
        data = None
        if json_path.exists():
            try:
                parsed = json.loads(json_path.read_text(encoding="utf-8"))
                if isinstance(parsed, dict):
                    data = parsed
            except Exception:  # noqa: BLE001 - export the rest regardless
                data = None
        yield image, data


def _shape_points(shape):
    points = []
    for point in shape.get("points") or []:
        try:
            points.append((float(point[0]), float(point[1])))
        except (TypeError, ValueError, IndexError):
            continue
    return points


def _bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _polygon_area(points) -> float:
    area = 0.0
    for i, (x1, y1) in enumerate(points):
        x2, y2 = points[(i + 1) % len(points)]
        area += x1 * y2 - x2 * y1
    return abs(area) / 2.0


def _segments_intersect(a, b, c, d) -> bool:
    """True when segments AB and CD cross (touching endpoints count)."""

    def ccw(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    def between(p, q, r):
        return (
            min(p[0], r[0]) - 1e-9 <= q[0] <= max(p[0], r[0]) + 1e-9
            and min(p[1], r[1]) - 1e-9 <= q[1] <= max(p[1], r[1]) + 1e-9
        )

    d1, d2 = ccw(a, b, c), ccw(a, b, d)
    d3, d4 = ccw(c, d, a), ccw(c, d, b)
    if ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4)):
        return True
    if abs(d1) < 1e-9 and between(a, c, b):
        return True
    if abs(d2) < 1e-9 and between(a, d, b):
        return True
    if abs(d3) < 1e-9 and between(c, a, d):
        return True
    if abs(d4) < 1e-9 and between(c, b, d):
        return True
    return False


def _polygon_self_intersects(points) -> bool:
    """True when a polygon's non-adjacent edges cross each other."""
    n = len(points)
    if n < 4:
        return False
    for i in range(n):
        a, b = points[i], points[(i + 1) % n]
        for j in range(i + 2, n):
            if i == 0 and j == n - 1:
                continue  # first and last edges share a vertex
            c, d = points[j], points[(j + 1) % n]
            if _segments_intersect(a, b, c, d):
                return True
    return False


def _image_dimensions(image: Path, data):
    width = height = 0
    if data:
        try:
            width, height = int(data.get("imageWidth") or 0), int(data.get("imageHeight") or 0)
        except (TypeError, ValueError):
            width = height = 0
    if width <= 0 or height <= 0:
        size = QImageReader(str(image)).size()
        if size.isValid():
            width, height = size.width(), size.height()
    return width, height


def export_coco(folder: str, out_path: str) -> int:
    """Write a COCO-format JSON from sibling LabelMe files."""
    root = Path(folder)
    if not root.is_dir():
        print(f"error: not a directory: {folder}")
        return 2
    labels = set()
    records = []
    for image, data in _iter_dataset(root):
        width, height = _image_dimensions(image, data)
        shapes = []
        if data and isinstance(data.get("shapes"), list):
            for shape in data["shapes"]:
                if not isinstance(shape, dict):
                    continue
                points = _shape_points(shape)
                if points:
                    label = str(shape.get("label") or "").strip() or "unlabeled"
                    labels.add(label)
                    shapes.append((label, points))
        records.append((image, width, height, shapes))

    categories = [{"id": i + 1, "name": name} for i, name in enumerate(sorted(labels))]
    label_id = {c["name"]: c["id"] for c in categories}
    images_out, annotations_out = [], []
    for image_id, (image, width, height, shapes) in enumerate(records, 1):
        images_out.append({
            "id": image_id,
            "file_name": image.name,
            "width": width,
            "height": height,
        })
        for label, points in shapes:
            x1, y1, x2, y2 = _bbox(points)
            segmentation = [[coord for point in points for coord in point]]
            annotations_out.append({
                "id": len(annotations_out) + 1,
                "image_id": image_id,
                "category_id": label_id[label],
                "segmentation": segmentation,
                "area": round(_polygon_area(points), 2),
                "bbox": [
                    round(x1, 2), round(y1, 2),
                    round(x2 - x1, 2), round(y2 - y1, 2),
                ],
                "iscrowd": 0,
            })

    payload = {
        "info": {"description": f"{APP_NAME} COCO export", "version": APP_VERSION},
        "licenses": [],
        "images": images_out,
        "annotations": annotations_out,
        "categories": categories,
    }
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with open(target, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2, ensure_ascii=False)
    print(
        f"COCO export: {len(images_out)} images, "
        f"{len(annotations_out)} annotations, {len(categories)} categories -> {target}"
    )
    return 0


def export_yolo(folder: str, out_dir: str) -> int:
    """Write YOLO label files (class cx cy w h) + classes.txt."""
    root = Path(folder)
    if not root.is_dir():
        print(f"error: not a directory: {folder}")
        return 2
    records = []
    labels = set()
    for image, data in _iter_dataset(root):
        width, height = _image_dimensions(image, data)
        shapes = []
        if data and isinstance(data.get("shapes"), list):
            for shape in data["shapes"]:
                if not isinstance(shape, dict):
                    continue
                points = _shape_points(shape)
                if points:
                    label = str(shape.get("label") or "").strip() or "unlabeled"
                    labels.add(label)
                    shapes.append((label, points))
        records.append((image, width, height, shapes))

    names = sorted(labels)
    index = {name: i for i, name in enumerate(names)}
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "classes.txt").write_text("\n".join(names) + ("\n" if names else ""), encoding="utf-8")

    written = 0
    for image, width, height, shapes in records:
        lines = []
        if width > 0 and height > 0:
            for label, points in shapes:
                x1, y1, x2, y2 = _bbox(points)
                cx = (x1 + x2) / 2.0 / width
                cy = (y1 + y2) / 2.0 / height
                bw = (x2 - x1) / width
                bh = (y2 - y1) / height
                values = [min(1.0, max(0.0, v)) for v in (cx, cy, bw, bh)]
                lines.append(
                    f"{index[label]} " + " ".join(f"{v:.6f}" for v in values)
                )
        (target_dir / f"{image.stem}.txt").write_text(
            "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
        )
        written += 1
    print(
        f"YOLO export: {written} label files, {len(names)} classes -> {target_dir}"
    )
    return 0


def export_yolo_seg(folder: str, out_dir: str) -> int:
    """Write YOLO-segmentation label files (class x1 y1 x2 y2 ... normalized).

    Each line is one polygon; coordinates are normalised to [0, 1] by the
    image dimensions.  Shapes with fewer than three points are skipped
    (an instance mask needs a polygon), but unannotated images still get an
    empty file so they count as negatives.
    """
    root = Path(folder)
    if not root.is_dir():
        print(f"error: not a directory: {folder}")
        return 2
    records = []
    labels = set()
    for image, data in _iter_dataset(root):
        width, height = _image_dimensions(image, data)
        shapes = []
        if data and isinstance(data.get("shapes"), list):
            for shape in data["shapes"]:
                if not isinstance(shape, dict):
                    continue
                points = _shape_points(shape)
                if len(points) < 3:
                    continue
                label = str(shape.get("label") or "").strip() or "unlabeled"
                labels.add(label)
                shapes.append((label, points))
        records.append((image, width, height, shapes))

    names = sorted(labels)
    index = {name: i for i, name in enumerate(names)}
    target_dir = Path(out_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "classes.txt").write_text(
        "\n".join(names) + ("\n" if names else ""), encoding="utf-8"
    )

    written = 0
    for image, width, height, shapes in records:
        lines = []
        if width > 0 and height > 0:
            for label, points in shapes:
                coords = []
                for x, y in points:
                    coords.append(min(1.0, max(0.0, x / width)))
                    coords.append(min(1.0, max(0.0, y / height)))
                lines.append(
                    f"{index[label]} " + " ".join(f"{v:.6f}" for v in coords)
                )
        (target_dir / f"{image.stem}.txt").write_text(
            "\n".join(lines) + ("\n" if lines else ""), encoding="utf-8"
        )
        written += 1
    print(
        f"YOLO-seg export: {written} label files, {len(names)} classes -> "
        f"{target_dir}"
    )
    return 0


class ShapePropertiesDialog(QDialog):
    """Edit the LabelMe fields that are not the geometry: description,
    group_id and flags. Used for one shape or a multi-selection."""

    def __init__(self, parent, shapes):
        super().__init__(parent)
        self._shapes = list(shapes)
        first = self._shapes[0]
        suffix = f" — {len(self._shapes)} shapes" if len(self._shapes) > 1 else ""
        self.setWindowTitle(f"Shape Properties{suffix}")
        self.setMinimumWidth(380)

        form = QFormLayout(self)
        self.description_edit = QPlainTextEdit(first.description or "")
        self.description_edit.setPlaceholderText("Optional free-text description")
        self.description_edit.setFixedHeight(66)
        form.addRow("Description", self.description_edit)

        self.group_edit = QLineEdit(
            "" if first.group_id is None else str(first.group_id)
        )
        self.group_edit.setPlaceholderText("Optional integer group id")
        self.group_edit.setValidator(QIntValidator(-2_147_483_648, 2_147_483_647, self))
        form.addRow("Group ID", self.group_edit)

        self._flags = dict(first.flags or {})
        self.flags_edit = QPlainTextEdit(_flags_to_text(self._flags))
        self.flags_edit.setPlaceholderText(
            "One per line: key=value (true/false, number, text)\n"
            'or paste a JSON object, e.g. {"occluded": true}'
        )
        self.flags_edit.setFixedHeight(84)
        form.addRow("Flags", self.flags_edit)

        if len(self._shapes) > 1:
            hint = QLabel(
                f"Values shown are from the first selection; they will be "
                f"applied to all {len(self._shapes)} selected shapes."
            )
            hint.setWordWrap(True)
            form.addRow(hint)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._try_accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _try_accept(self) -> None:
        try:
            self._flags = _text_to_flags(self.flags_edit.toPlainText())
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid flags", str(exc))
            return
        self.accept()

    def values(self):
        """Return (description, group_id, flags) as edited."""
        group_text = self.group_edit.text().strip()
        group_id = int(group_text) if group_text else None
        return self.description_edit.toPlainText(), group_id, dict(self._flags)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} - Image Annotation")
        self.resize(1280, 820)
        if _ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(_ICON_PATH)))

        self._settings = QSettings(APP_NAME, APP_NAME)
        self._auto_save = self._settings.value("auto_save", True, type=bool)
        self._lock_zoom = self._settings.value("lock_zoom", False, type=bool)

        self._current_image_path = ""

        # Folder mode: top-level images of an opened folder, in order.
        self._image_files: list[Path] = []
        self._current_index = -1
        # Unsaved per-image annotations, keyed by str(path), so navigating
        # away and back within a session doesn't lose work.
        self._annotations_by_image: dict[str, list[Annotation]] = {}

        # Per-image undo/redo snapshot history (keyed by str(path)).
        self._history: dict[str, dict] = {}
        # Annotation clipboard (Ctrl+C/X/V/D); also mirrored to the system
        # clipboard as LabelMe JSON text.
        self._clipboard_annotations: list[Annotation] = []
        self._clipboard_text = ""
        # Most recently used label (typed, applied, created, or shown);
        # reused when drawing with an empty label box, shown on navigate.
        self._last_label: str | None = None

        # Original parsed LabelMe JSON per image path.  Saves merge into
        # this, so an untouched file keeps its version, flags, imageData
        # and per-shape extras instead of being flattened.
        self._json_meta: dict[str, dict] = {}
        self._json_errors: dict[str, str] = {}
        # Signature of what is currently on disk per image (dirty marker).
        self._saved_sig: dict[str, tuple] = {}
        # Images whose JSON exists but contains zero shapes (not "annotated").
        self._known_empty: set[str] = set()
        # Optional labels.txt in the opened folder (preloaded label set).
        self._labels_file: Path | None = None

        self._image_items: dict[str, QListWidgetItem] = {}

        # AI checks: a trained Detectron2 checkpoint (preferred) or a
        # lightweight model learned from a folder of OK samples (fallback).
        self._ai_model = OKSampleModel()
        default_python, default_weights = _ai_defaults()
        self._ai_python = self._settings.value("ai_python", "", type=str) or (
            str(default_python) if default_python else ""
        )
        self._ai_weights = self._settings.value("ai_model_path", "", type=str) or (
            str(default_weights) if default_weights else ""
        )
        self._ai_config = self._settings.value("ai_config", "", type=str) or ""
        if not self._ai_config and self._ai_weights:
            sibling = Path(self._ai_weights).parent / "config.yaml"
            self._ai_config = str(sibling) if sibling.is_file() else ""
        try:
            self._ai_score = float(self._settings.value("ai_score", 0.5))
        except (TypeError, ValueError):
            self._ai_score = 0.5
        self._ai_classes = (
            self._settings.value("ai_classes", _AI_DEFAULT_CLASSES, type=str)
            or _AI_DEFAULT_CLASSES
        )
        self._ai_device = (
            self._settings.value("ai_device", "auto", type=str) or "auto"
        )
        try:
            self._ai_sigma = float(self._settings.value("ai_sigma", 3.5))
        except (TypeError, ValueError):
            self._ai_sigma = 3.5
        self._ai_label = "NG"
        # Per-class confidence floors (label -> score).  Empty means "use the
        # single global ``_ai_score`` for every class" (backwards compatible).
        self._ai_thresholds = self._load_ai_thresholds()
        # (image, mtime, model, classes, device) -> instances, used by the
        # batch scanner so revisiting a folder does not re-run the model.
        self._ai_cache: dict[tuple, list] = {}
        self._ai_worker = None
        self._dark_mode = self._settings.value("dark_mode", False, type=bool)

        self._canvas = ImageCanvas(self)
        self._canvas.annotation_created.connect(self._on_annotation_created)
        self._canvas.before_change.connect(self._record_undo)
        self._canvas.selection_changed.connect(self._sync_selection_ui)
        self._canvas.cycle_requested.connect(self._cycle_selection)
        self._canvas.changed.connect(self._on_canvas_changed)
        self._canvas.zoom_changed.connect(self._on_zoom_changed)

        self._build_ui()
        self._build_menu()
        self._apply_theme()
        self._restore_window_state()
        self._update_position_ui()
        self._update_edit_menu()
        self._update_ai_status()

    # ------------------------------------------------------------------ #
    # UI construction
    # ------------------------------------------------------------------ #
    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(splitter)

        # ---- left: image list / progress (folder mode) ----
        left = QWidget()
        left.setFixedWidth(230)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)

        self._search_edit = QLineEdit()
        self._search_edit.setPlaceholderText("Search images…")
        self._search_edit.setClearButtonEnabled(True)
        self._search_edit.textChanged.connect(self._populate_image_list)
        left_layout.addWidget(self._search_edit)

        self._filter_combo = QComboBox()
        self._filter_combo.addItems(["All images", "Not annotated", "Annotated"])
        self._filter_combo.currentIndexChanged.connect(self._populate_image_list)
        left_layout.addWidget(self._filter_combo)

        self._image_list = QListWidget()
        self._image_list.itemClicked.connect(self._on_image_list_activated)
        self._image_list.itemActivated.connect(self._on_image_list_activated)
        left_layout.addWidget(self._image_list, stretch=1)

        btn_next_todo = QPushButton("Next unannotated  (N)")
        btn_next_todo.clicked.connect(self._next_unannotated)
        left_layout.addWidget(btn_next_todo)

        self._progress_label = QLabel("No folder opened")
        self._progress_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left_layout.addWidget(self._progress_label)

        splitter.addWidget(left)
        splitter.addWidget(self._canvas)

        sidebar = QWidget()
        sidebar.setFixedWidth(270)
        side = QVBoxLayout(sidebar)

        # ---- image actions ----
        btn_open = QPushButton("Open Image")
        btn_open.clicked.connect(self._open_image)
        side.addWidget(btn_open)

        btn_folder = QPushButton("Open Folder")
        btn_folder.clicked.connect(self._open_folder)
        side.addWidget(btn_folder)

        nav = QHBoxLayout()
        self._btn_prev = QPushButton("◀ Prev")
        self._btn_prev.clicked.connect(self._prev_image)
        nav.addWidget(self._btn_prev)
        self._btn_next = QPushButton("Next ▶")
        self._btn_next.clicked.connect(self._next_image)
        nav.addWidget(self._btn_next)
        side.addLayout(nav)

        self._position_label = QLabel("No image opened")
        self._position_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self._position_label)

        zoom_row = QHBoxLayout()
        btn_zoom_out = QPushButton("−")
        btn_zoom_out.setFixedWidth(36)
        btn_zoom_out.setToolTip("Zoom out (Ctrl+-, pinch)")
        btn_zoom_out.clicked.connect(self._zoom_out)
        zoom_row.addWidget(btn_zoom_out)
        self._zoom_label = QLabel("100%")
        self._zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._zoom_label.setToolTip("Zoom relative to fit-to-window")
        zoom_row.addWidget(self._zoom_label, stretch=1)
        btn_zoom_in = QPushButton("+")
        btn_zoom_in.setFixedWidth(36)
        btn_zoom_in.setToolTip("Zoom in (Ctrl+=, pinch)")
        btn_zoom_in.clicked.connect(self._zoom_in)
        zoom_row.addWidget(btn_zoom_in)
        btn_zoom_fit = QPushButton("Fit")
        btn_zoom_fit.setToolTip("Reset zoom to fit (Ctrl+0, double-click)")
        btn_zoom_fit.clicked.connect(self._canvas.reset_zoom)
        zoom_row.addWidget(btn_zoom_fit)
        side.addLayout(zoom_row)

        side.addWidget(QLabel("Shape tool"))
        self._tool_combo = QComboBox()
        self._tool_combo.addItems(["Rectangle (R)", "Polygon (P)"])
        self._tool_combo.currentIndexChanged.connect(self._on_tool_changed)
        side.addWidget(self._tool_combo)

        btn_save = QPushButton("Save Annotations (.json)")
        btn_save.clicked.connect(self._save_annotations)
        side.addWidget(btn_save)

        btn_load = QPushButton("Load Annotations (.json)")
        btn_load.clicked.connect(self._load_annotations)
        side.addWidget(btn_load)

        # ---- AI defect check (trained Mask R-CNN) ----
        side.addWidget(QLabel("AI check (Mask R-CNN)"))
        self._ai_status_label = QLabel("No AI model yet")
        self._ai_status_label.setWordWrap(True)
        self._ai_status_label.setStyleSheet("color: #888;")
        side.addWidget(self._ai_status_label)
        btn_ai_model = QPushButton("Set AI Model (.pth)…")
        btn_ai_model.setToolTip(
            "Choose a trained Detectron2 checkpoint (e.g. model_best.pth)"
        )
        btn_ai_model.clicked.connect(self._choose_ai_model)
        side.addWidget(btn_ai_model)
        btn_ai_check = QPushButton("AI Check  (Ctrl+I)")
        btn_ai_check.setToolTip(
            "Scan the current image with the AI model and add suggested annotations"
        )
        btn_ai_check.clicked.connect(self._ai_check)
        side.addWidget(btn_ai_check)

        # ---- label management ----
        side.addWidget(QLabel("Labels"))
        self._label_combo = QComboBox()
        self._label_combo.setEditable(True)
        self._label_combo.setPlaceholderText("Label…")
        self._label_combo.setCurrentIndex(-1)  # start empty: no default label
        self._label_combo.currentTextChanged.connect(self._on_default_label_changed)
        # Register a freshly typed label once editing finishes (not per
        # keystroke, which would flood the dropdown with prefixes).
        self._label_combo.lineEdit().editingFinished.connect(
            self._commit_typed_label
        )
        side.addWidget(self._label_combo)

        btn_add_label = QPushButton("Add Label")
        btn_add_label.clicked.connect(self._add_label)
        side.addWidget(btn_add_label)

        # ---- annotation list ----
        side.addWidget(QLabel("Annotations"))
        self._list_widget = QListWidget()
        self._list_widget.setSelectionMode(
            QListWidget.SelectionMode.ExtendedSelection
        )
        self._list_widget.itemSelectionChanged.connect(self._on_selection_changed)
        side.addWidget(self._list_widget, stretch=1)

        btn_delete = QPushButton("Delete Selected")
        btn_delete.clicked.connect(self._delete_selected)
        side.addWidget(btn_delete)

        btn_set_label = QPushButton("Set Label for Selected")
        btn_set_label.clicked.connect(self._set_label_for_selected)
        side.addWidget(btn_set_label)

        btn_properties = QPushButton("Shape Properties…")
        btn_properties.setToolTip(
            "Edit description, group id and flags (Ctrl+E)"
        )
        btn_properties.clicked.connect(self._edit_shape_properties)
        side.addWidget(btn_properties)

        splitter.addWidget(sidebar)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([230, 780, 270])

    def _build_menu(self) -> None:
        menubar = self.menuBar()

        def add_action(menu, text, slot, accel=None, checkable=False):
            label = f"{text}\t{accel}" if accel else text
            action = QAction(label, self)
            action.setCheckable(checkable)
            action.triggered.connect(slot)
            menu.addAction(action)
            return action

        file_menu = menubar.addMenu("File")
        add_action(file_menu, "Open Image", self._open_image, "Ctrl+O")
        add_action(file_menu, "Open Folder", self._open_folder, "Ctrl+Shift+O")
        add_action(file_menu, "Reopen Last Folder", self._reopen_last_folder)
        file_menu.addSeparator()
        add_action(file_menu, "Previous Image", self._prev_image, "←")
        add_action(file_menu, "Next Image", self._next_image, "→")
        add_action(
            file_menu,
            "Previous Unannotated",
            self._prev_unannotated,
            "Shift+N",
        )
        add_action(
            file_menu, "Next Unannotated", self._next_unannotated, "N"
        )
        file_menu.addSeparator()
        add_action(file_menu, "Save Annotations", self._quick_save, "Ctrl+S")
        add_action(file_menu, "Save As…", self._save_annotations)
        add_action(file_menu, "Load Annotations", self._load_annotations)
        add_action(file_menu, "Validate Folder…", self._validate_folder_ui)
        file_menu.addSeparator()
        add_action(file_menu, "Export COCO JSON…", self._export_coco)
        add_action(file_menu, "Export YOLO Labels…", self._export_yolo)
        add_action(
            file_menu, "Export YOLO Segmentation…", self._export_yolo_seg
        )
        file_menu.addSeparator()
        add_action(file_menu, "Exit", self.close, "Ctrl+Q")

        edit_menu = menubar.addMenu("Edit")
        self._undo_action = add_action(edit_menu, "Undo", self._undo, "Ctrl+Z")
        self._redo_action = add_action(
            edit_menu, "Redo", self._redo, "Ctrl+Y / Ctrl+Shift+Z"
        )
        edit_menu.addSeparator()
        add_action(edit_menu, "Cut", self._cut_selected, "Ctrl+X")
        add_action(edit_menu, "Copy", self._copy_selected, "Ctrl+C")
        add_action(edit_menu, "Paste", self._paste, "Ctrl+V")
        add_action(edit_menu, "Duplicate", self._duplicate_selected, "Ctrl+D")
        add_action(edit_menu, "Delete", self._delete_selected, "Delete")
        edit_menu.addSeparator()
        add_action(edit_menu, "Select All", self._select_all, "Ctrl+A")
        add_action(edit_menu, "Deselect All", self._clear_selection, "Esc")
        edit_menu.addSeparator()
        add_action(
            edit_menu, "Shape Properties…", self._edit_shape_properties, "Ctrl+E"
        )

        view_menu = menubar.addMenu("View")
        add_action(view_menu, "Zoom In", self._zoom_in, "Ctrl++")
        add_action(view_menu, "Zoom Out", self._zoom_out, "Ctrl+-")
        add_action(view_menu, "Reset Zoom (Fit)", self._canvas.reset_zoom, "Ctrl+0")
        add_action(
            view_menu, "Zoom to Selection", self._zoom_to_selection, "F"
        )
        view_menu.addSeparator()
        add_action(
            view_menu,
            "Rectangle Tool",
            self._use_rectangle_tool,
            "R",
        )
        add_action(
            view_menu, "Polygon Tool", self._use_polygon_tool, "P"
        )
        view_menu.addSeparator()
        add_action(view_menu, "Hide/Show Annotations", self._toggle_annotations, "H")
        add_action(view_menu, "Brightness Up", self._brightness_up, "]")
        add_action(view_menu, "Brightness Down", self._brightness_down, "[")
        add_action(view_menu, "Reset Brightness", self._brightness_reset, "\\")
        add_action(view_menu, "Contrast Up", self._contrast_up, "}")
        add_action(view_menu, "Contrast Down", self._contrast_down, "{")
        add_action(view_menu, "Reset Contrast", self._contrast_reset, "Ctrl+\\")
        view_menu.addSeparator()
        self._auto_save_action = add_action(
            view_menu,
            "Auto-save on Navigate",
            self._set_auto_save,
            checkable=True,
        )
        self._auto_save_action.setChecked(self._auto_save)
        self._lock_zoom_action = add_action(
            view_menu,
            "Lock Zoom Across Images",
            self._set_lock_zoom,
            checkable=True,
        )
        self._lock_zoom_action.setChecked(self._lock_zoom)
        self._dark_mode_action = add_action(
            view_menu,
            "Dark Mode",
            self._set_dark_mode,
            checkable=True,
        )
        self._dark_mode_action.setChecked(self._dark_mode)

        ai_menu = menubar.addMenu("AI")
        add_action(ai_menu, "Set AI Model (.pth)…", self._choose_ai_model)
        add_action(
            ai_menu, "Set AI Python Interpreter…", self._choose_ai_python
        )
        add_action(ai_menu, "AI Check", self._ai_check, "Ctrl+I")
        add_action(
            ai_menu, "AI Check Folder…", self._ai_check_folder, "Ctrl+Shift+I"
        )
        add_action(
            ai_menu, "Per-class Thresholds…", self._ai_per_class_thresholds
        )
        add_action(ai_menu, "Detection Threshold…", self._ai_sensitivity)
        ai_menu.addSeparator()
        add_action(
            ai_menu,
            "Use OK Sample Folder (fallback)…",
            self._choose_ai_samples,
        )
        add_action(ai_menu, "Clear AI Model", self._clear_ai_model)

        help_menu = menubar.addMenu("Help")
        add_action(help_menu, "Keyboard Shortcuts", self._show_shortcuts, "F1")
        add_action(help_menu, "About", self._show_about)

    def _restore_window_state(self) -> None:
        geometry = self._settings.value("geometry")
        if geometry:
            try:
                self.restoreGeometry(geometry)
            except TypeError:
                pass

    # ------------------------------------------------------------------ #
    # Keyboard shortcuts (window-level; the focused widget gets first
    # chance, and QLineEdit consumes its own editing keys — plus an
    # explicit typing guard — so shortcuts never fight text editing).
    # ------------------------------------------------------------------ #
    def _is_typing(self) -> bool:
        focus = self.focusWidget()
        return isinstance(focus, QLineEdit)

    def keyPressEvent(self, event) -> None:  # type: ignore[override]
        if self._is_typing():
            super().keyPressEvent(event)
            return
        key = event.key()
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        if ctrl:
            handled = True
            if key in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
                self._canvas.zoom_by(1.25)
            elif key == Qt.Key.Key_Minus:
                self._canvas.zoom_by(0.8)
            elif key == Qt.Key.Key_0:
                self._canvas.reset_zoom()
            elif key == Qt.Key.Key_Z and shift:
                self._redo()
            elif key == Qt.Key.Key_Z:
                self._undo()
            elif key == Qt.Key.Key_Y:
                self._redo()
            elif key == Qt.Key.Key_C:
                self._copy_selected()
            elif key == Qt.Key.Key_X:
                self._cut_selected()
            elif key == Qt.Key.Key_V:
                self._paste()
            elif key == Qt.Key.Key_D:
                self._duplicate_selected()
            elif key == Qt.Key.Key_S:
                self._quick_save()
            elif key == Qt.Key.Key_O:
                self._open_folder() if shift else self._open_image()
            elif key == Qt.Key.Key_A:
                self._select_all()
            elif key == Qt.Key.Key_E:
                self._edit_shape_properties()
            elif key == Qt.Key.Key_I:
                self._ai_check_folder() if shift else self._ai_check()
            elif key == Qt.Key.Key_Backslash:
                self._contrast_reset()
            elif key == Qt.Key.Key_Tab:
                self._cycle_selection(-1 if shift else 1)
            elif key == Qt.Key.Key_Q:
                self.close()
            else:
                handled = False
            if handled:
                event.accept()
                return
            super().keyPressEvent(event)
            return

        if key in (Qt.Key.Key_Right, Qt.Key.Key_PageDown):
            if self._image_files:
                self._next_image()
                event.accept()
                return
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_PageUp):
            if self._image_files:
                self._prev_image()
                event.accept()
                return
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self._delete_selected()
            event.accept()
            return
        elif key == Qt.Key.Key_Escape:
            self._clear_selection()
            event.accept()
            return
        elif key == Qt.Key.Key_R:
            self._set_tool("rectangle")
            event.accept()
            return
        elif key == Qt.Key.Key_P:
            self._set_tool("polygon")
            event.accept()
            return
        elif key == Qt.Key.Key_H:
            self._toggle_annotations()
            event.accept()
            return
        elif key == Qt.Key.Key_BracketRight:
            self._brightness_up()
            event.accept()
            return
        elif key == Qt.Key.Key_BracketLeft:
            self._brightness_down()
            event.accept()
            return
        elif key == Qt.Key.Key_Backslash:
            self._brightness_reset()
            event.accept()
            return
        elif key == Qt.Key.Key_BraceRight:
            self._contrast_up()
            event.accept()
            return
        elif key == Qt.Key.Key_BraceLeft:
            self._contrast_down()
            event.accept()
            return
        elif key == Qt.Key.Key_F:
            self._zoom_to_selection()
            event.accept()
            return
        elif key == Qt.Key.Key_N:
            self._goto_unannotated(-1 if shift else 1)
            event.accept()
            return
        elif Qt.Key.Key_1 <= key <= Qt.Key.Key_9:
            # 1..9 pick the Nth label without touching the dropdown.
            index = key - Qt.Key.Key_1
            if index < self._label_combo.count():
                text = self._label_combo.itemText(index)
                self._label_combo.setCurrentText(text)
                self.statusBar().showMessage(f"Label: {text}", 1500)
                event.accept()
                return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------ #
    # Undo/redo: per-image stacks of deep-copied annotation snapshots.
    # Every mutation records exactly one snapshot (via _record_undo,
    # either directly or through the canvas `before_change` signal).
    # ------------------------------------------------------------------ #
    def _history_for(self, path=None):
        path = self._current_image_path if path is None else path
        return self._history.setdefault(path, {"undo": [], "redo": []})

    def _record_undo(self) -> None:
        if not self._current_image_path:
            return
        hist = self._history_for()
        hist["undo"].append(copy.deepcopy(self._canvas.annotations))
        if len(hist["undo"]) > 200:
            hist["undo"].pop(0)
        hist["redo"].clear()
        self._update_edit_menu()

    def _restore_annotations(self, anns) -> None:
        previous = self._canvas.selected_indices
        primary = self._canvas.selected_index
        self._canvas.annotations = copy.deepcopy(anns)
        kept = {i for i in previous if i < len(self._canvas.annotations)}
        self._canvas._apply_selection(
            kept, primary=primary if primary in kept else None
        )
        if self._current_image_path:
            self._annotations_by_image[str(self._current_image_path)] = list(
                self._canvas.annotations
            )
        self._canvas.update()
        self._refresh_list()
        self._update_dirty_ui()

    def _undo(self) -> None:
        if not self._current_image_path:
            return
        hist = self._history.get(self._current_image_path)
        if not hist or not hist["undo"]:
            return
        hist["redo"].append(copy.deepcopy(self._canvas.annotations))
        self._restore_annotations(hist["undo"].pop())
        self._update_edit_menu()

    def _redo(self) -> None:
        if not self._current_image_path:
            return
        hist = self._history.get(self._current_image_path)
        if not hist or not hist["redo"]:
            return
        hist["undo"].append(copy.deepcopy(self._canvas.annotations))
        self._restore_annotations(hist["redo"].pop())
        self._update_edit_menu()

    def _update_edit_menu(self) -> None:
        hist = self._history.get(
            self._current_image_path, {"undo": [], "redo": []}
        )
        if hasattr(self, "_undo_action"):
            self._undo_action.setEnabled(bool(hist["undo"]))
            self._redo_action.setEnabled(bool(hist["redo"]))

    # ------------------------------------------------------------------ #
    # Dirty tracking / auto-save.  An image is dirty when its current
    # annotations differ from the signature of the JSON on disk; leaving
    # a dirty image writes its sibling JSON (default) so a long batch
    # never loses work.
    # ------------------------------------------------------------------ #
    def _is_dirty(self, path: str | None = None) -> bool:
        path = self._current_image_path if path is None else path
        if not path:
            return False
        if path == self._current_image_path:
            anns = self._canvas.annotations
        else:
            anns = self._annotations_by_image.get(path, [])
        return _annotation_signature(anns) != self._saved_sig.get(path, ())

    def _autosave_current(self) -> bool:
        path = self._current_image_path
        if not path or not self._is_dirty(path):
            return True
        sibling = Path(path).with_suffix(".json")
        try:
            self._write_annotations_json(sibling)
        except OSError as exc:
            QMessageBox.warning(
                self, "Save failed", f"Could not save {sibling.name}:\n{exc}"
            )
            return False
        self.statusBar().showMessage(f"Auto-saved {sibling.name}", 2000)
        return True

    def _prepare_to_leave(self, for_close: bool = False) -> bool:
        """Save/confirm pending edits before switching images. False=cancel."""
        if not self._current_image_path or not self._is_dirty():
            return True
        if self._auto_save:
            if self._autosave_current():
                return True
            if for_close:
                return False
            # Read-only folder / full disk: keep the edits in memory and let
            # the user keep working instead of trapping every navigation in a
            # warning dialog.  The image stays dirty and can be re-saved.
            self.statusBar().showMessage(
                "Auto-save failed — edits kept in memory (still unsaved)", 5000
            )
            return True
        name = Path(self._current_image_path).name
        answer = QMessageBox.question(
            self,
            "Unsaved changes",
            f"Save changes to {name}?",
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self._autosave_current()
        return answer == QMessageBox.StandardButton.Discard

    def _on_canvas_changed(self) -> None:
        self._update_dirty_ui()

    def _update_dirty_ui(self) -> None:
        self._update_position_ui()
        if self._current_image_path:
            self._update_image_row(self._current_image_path)
            self._refresh_progress()

    def _set_auto_save(self, checked: bool) -> None:
        self._auto_save = bool(checked)
        self._settings.setValue("auto_save", self._auto_save)

    def _set_lock_zoom(self, checked: bool) -> None:
        self._lock_zoom = bool(checked)
        self._settings.setValue("lock_zoom", self._lock_zoom)

    def _apply_theme(self) -> None:
        if not getattr(self, "_dark_mode", False):
            self.setStyleSheet("")
            return
        self.setStyleSheet(
            "QMainWindow, QWidget { background-color: #23272e; color: #e6e6e6; }"
            "QLineEdit, QPlainTextEdit, QListWidget, QComboBox, QDoubleSpinBox {"
            " background-color: #2c313a; color: #e6e6e6;"
            " border: 1px solid #3a404a; border-radius: 3px; padding: 2px; }"
            "QPushButton { background-color: #343a45; color: #e6e6e6;"
            " border: 1px solid #474e59; border-radius: 4px; padding: 4px; }"
            "QPushButton:hover { background-color: #3f4652; }"
            "QMenuBar, QMenu { background-color: #23272e; color: #e6e6e6; }"
            "QMenu::item:selected { background-color: #3a516e; }"
            "QListWidget::item:selected { background-color: #3a516e; }"
            "QStatusBar { color: #cfcfcf; }"
        )

    def _set_dark_mode(self, checked: bool) -> None:
        self._dark_mode = bool(checked)
        self._settings.setValue("dark_mode", self._dark_mode)
        self._apply_theme()

    # ------------------------------------------------------------------ #
    # Label tracking: the dropdown is populated automatically from every
    # label that is typed, applied, created, or loaded — and the box
    # shows the relevant label on selection/navigation, so the user
    # rarely needs to open the dropdown at all.
    # ------------------------------------------------------------------ #
    def _register_label(self, label: str, persist: bool = True) -> None:
        """Add a label to the dropdown (if new), preserving what's shown."""
        text = label.strip() if label else ""
        if not text or self._label_combo.findText(text) != -1:
            return
        current = self._label_combo.currentText()
        self._label_combo.blockSignals(True)
        self._label_combo.addItem(text)
        if current:
            self._label_combo.setCurrentText(current)
        else:
            # addItem on an empty combo adopts the item; restore empty.
            self._label_combo.setCurrentIndex(-1)
            self._label_combo.lineEdit().setText("")
        self._label_combo.blockSignals(False)
        if persist:
            self._persist_label(text)

    def _persist_label(self, label: str) -> None:
        """Append to the folder's labels.txt — only if that file exists.

        The file is opt-in: we never create files in the user's dataset
        unless they already put a label list there.
        """
        if self._labels_file is None:
            return
        try:
            text = self._labels_file.read_text(encoding="utf-8")
            existing = [
                line.strip()
                for line in text.splitlines()
                if line.strip() and not line.strip().startswith("#")
            ]
            if label in existing:
                return
            with open(self._labels_file, "a", encoding="utf-8") as handle:
                if text and not text.endswith(("\n", "\r")):
                    handle.write("\n")
                handle.write(label + "\n")
        except OSError:
            pass

    def _reset_label_set(self) -> None:
        """Start a folder with its own label set (labels.txt or discovered)."""
        self._last_label = None
        self._label_combo.blockSignals(True)
        self._label_combo.clear()
        self._label_combo.setCurrentIndex(-1)
        self._label_combo.lineEdit().setText("")
        self._label_combo.blockSignals(False)
        self._canvas.default_label = ""

    def _load_labels_file(self) -> None:
        if self._labels_file is None:
            return
        try:
            lines = self._labels_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        for line in lines:
            text = line.strip()
            if text and not text.startswith("#"):
                self._register_label(text, persist=False)

    def _commit_typed_label(self) -> None:
        """Enter/focus-out in the label box registers the typed label."""
        self._register_label(self._label_combo.currentText())

    def _zoom_in(self) -> None:
        self._canvas.zoom_by(1.25)

    def _zoom_out(self) -> None:
        self._canvas.zoom_by(0.8)

    def _zoom_to_selection(self) -> None:
        if not self._canvas.zoom_to_selection():
            self.statusBar().showMessage(
                "Zoom to selection: select an annotation first (F)", 3000
            )

    def _on_zoom_changed(self, factor: float) -> None:
        if hasattr(self, "_zoom_label"):
            self._zoom_label.setText(f"{factor * 100:.0f}%")

    def _next_unannotated(self) -> None:
        self._goto_unannotated(1)

    def _prev_unannotated(self) -> None:
        self._goto_unannotated(-1)

    def _toggle_annotations(self) -> None:
        visible = self._canvas.toggle_annotations_visible()
        self.statusBar().showMessage(
            "Annotations shown" if visible else "Annotations hidden (H to show)",
            2500,
        )

    def _nudge_brightness(self, delta: float) -> None:
        level = self._canvas.adjust_brightness(delta)
        self.statusBar().showMessage(f"Brightness {level:+.0%}", 1500)

    def _brightness_up(self) -> None:
        self._nudge_brightness(0.08)

    def _brightness_down(self) -> None:
        self._nudge_brightness(-0.08)

    def _brightness_reset(self) -> None:
        self._canvas.reset_brightness()
        self.statusBar().showMessage("Brightness reset", 1500)

    def _nudge_contrast(self, factor: float) -> None:
        gain = self._canvas.adjust_contrast(factor)
        self.statusBar().showMessage(f"Contrast ×{gain:.2f}", 1500)

    def _contrast_up(self) -> None:
        self._nudge_contrast(1.15)

    def _contrast_down(self) -> None:
        self._nudge_contrast(1 / 1.15)

    def _contrast_reset(self) -> None:
        self._canvas.reset_contrast()
        self.statusBar().showMessage("Contrast reset", 1500)

    def _current_folder(self) -> str:
        if self._image_files:
            return str(Path(self._image_files[0]).parent)
        return ""

    def _export_coco(self) -> None:
        folder = self._current_folder()
        if not folder:
            QMessageBox.warning(self, "Export", "Open a folder first to export.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Export COCO JSON", str(Path(folder) / "coco.json"),
            "JSON (*.json)",
        )
        if not path:
            return
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                export_coco(folder, path)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self.statusBar().showMessage(buffer.getvalue().strip(), 6000)

    def _export_yolo(self) -> None:
        folder = self._current_folder()
        if not folder:
            QMessageBox.warning(self, "Export", "Open a folder first to export.")
            return
        out = QFileDialog.getExistingDirectory(
            self, "Export YOLO labels to folder", folder
        )
        if not out:
            return
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                export_yolo(folder, out)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self.statusBar().showMessage(buffer.getvalue().strip(), 6000)

    def _export_yolo_seg(self) -> None:
        folder = self._current_folder()
        if not folder:
            QMessageBox.warning(self, "Export", "Open a folder first to export.")
            return
        out = QFileDialog.getExistingDirectory(
            self, "Export YOLO-segmentation labels to folder", folder
        )
        if not out:
            return
        buffer = io.StringIO()
        try:
            with contextlib.redirect_stdout(buffer):
                export_yolo_seg(folder, out)
        except OSError as exc:
            QMessageBox.warning(self, "Export failed", str(exc))
            return
        self.statusBar().showMessage(buffer.getvalue().strip(), 6000)

    def _validate_folder_ui(self) -> None:
        folder = self._current_folder() or QFileDialog.getExistingDirectory(
            self, "Validate Folder"
        )
        if not folder:
            return
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            code = validate_folder(folder)
        text = buffer.getvalue().strip() or "No output."
        if len(text) > 6000:
            text = text[:3000] + "\n…\n" + text[-3000:]
        title = "Validation — OK" if code == 0 else "Validation — errors found"
        QMessageBox.information(self, title, text)

    def _use_rectangle_tool(self) -> None:
        self._set_tool("rectangle")

    def _use_polygon_tool(self) -> None:
        self._set_tool("polygon")

    def _on_tool_changed(self, index: int) -> None:
        self._set_tool("rectangle" if index == 0 else "polygon", update_combo=False)

    def _set_tool(self, tool: str, update_combo: bool = True) -> None:
        self._canvas.set_tool(tool)
        if update_combo:
            index = 0 if tool == "rectangle" else 1
            if self._tool_combo.currentIndex() != index:
                self._tool_combo.blockSignals(True)
                self._tool_combo.setCurrentIndex(index)
                self._tool_combo.blockSignals(False)
        if tool == "polygon":
            self.statusBar().showMessage(
                "Polygon: click empty space to add points — click an existing "
                "shape to select/move it (Shift+click draws on top); click the "
                "first point, double-click or Enter finishes, Esc cancels, "
                "Backspace removes the last point",
                8000,
            )
        else:
            self.statusBar().showMessage("Rectangle: drag on the image", 2500)

    def _show_label_for_selection(self) -> None:
        """Show the single selected shape's label (unless typing)."""
        if self._is_typing():
            return
        indices = self._selected_indices()
        if len(indices) != 1:
            return
        label = self._canvas.annotations[indices[0]].label
        self._register_label(label)
        if self._label_combo.currentText() != label:
            self._label_combo.setCurrentText(label)

    def _sync_labels_from_annotations(self, anns) -> None:
        """Register all labels in `anns`; show the relevant one.

        Shown label: the last-used label if this image has it, else the
        image's first label.  With no annotations, keep showing the
        last-used label (batch continuity); initially that is empty.
        """
        labels = []
        for ann in anns:
            if ann.label and ann.label not in labels:
                labels.append(ann.label)
        for label in labels:
            self._register_label(label)
        if self._is_typing():
            return
        if labels:
            target = self._last_label if self._last_label in labels else labels[0]
            self._label_combo.setCurrentText(target)
        elif self._last_label:
            self._label_combo.setCurrentText(self._last_label)

    def _on_annotation_created(self, ann: Annotation) -> None:
        """Label fallback + registration for a just-created shape."""
        if ann.label:
            self._register_label(ann.label)
        else:
            # Drew with an empty label box: reuse the last label (batch
            # flow), or "unlabeled" the very first time.
            ann.label = self._last_label or "unlabeled"
            ann.color = self._canvas.color_for_label(ann.label)
            self._last_label = ann.label
            self._register_label(ann.label)
        self._refresh_list()
        self._show_label_for_selection()
        self._update_dirty_ui()

    def _sync_selection_ui(self) -> None:
        self._refresh_list()
        self._show_label_for_selection()

    def _selected_indices(self):
        idx = sorted(self._canvas.selected_indices)
        if not idx and self._canvas.selected_index is not None:
            idx = [self._canvas.selected_index]
        n = len(self._canvas.annotations)
        return [i for i in idx if 0 <= i < n]

    def _select_all(self) -> None:
        n = len(self._canvas.annotations)
        if n:
            self._canvas._select(set(range(n)), primary=n - 1)

    def _clear_selection(self) -> None:
        if self._canvas.selected_indices:
            self._canvas._select(set())

    def _cycle_selection(self, delta: int) -> None:
        n = len(self._canvas.annotations)
        if not n:
            return
        cur = self._canvas.selected_index
        if cur is None or not (0 <= cur < n):
            nxt = 0 if delta > 0 else n - 1
        else:
            nxt = (cur + delta) % n
        self._canvas._select({nxt}, primary=nxt)

    # ------------------------------------------------------------------ #
    # Clipboard (copy/cut/paste/duplicate)
    # ------------------------------------------------------------------ #
    def _copy_selected(self) -> bool:
        anns = [
            copy.deepcopy(self._canvas.annotations[i])
            for i in self._selected_indices()
        ]
        if not anns:
            return False
        self._clipboard_annotations = anns
        self._clipboard_text = json.dumps(
            [a.to_labelme_shape() for a in anns], indent=2, ensure_ascii=False
        )
        QApplication.clipboard().setText(self._clipboard_text)
        return True

    def _cut_selected(self) -> None:
        if self._copy_selected():
            self._delete_selected()  # records the single undo step

    def _duplicate_selected(self) -> None:
        if self._copy_selected():
            self._paste()

    @staticmethod
    def _system_clipboard_annotations(text: str):
        """Parse LabelMe shape JSON from the system clipboard, if any."""
        if not text or not text.strip():
            return []
        try:
            data = json.loads(text)
        except Exception:
            return []
        if isinstance(data, dict) and isinstance(data.get("shapes"), list):
            shapes = data["shapes"]
        elif isinstance(data, dict):
            shapes = [data]
        elif isinstance(data, list):
            shapes = data
        else:
            return []
        valid = [
            s
            for s in shapes
            if isinstance(s, dict)
            and isinstance(s.get("points"), list)
            and s["points"]
        ]
        return MainWindow._annotations_from_data({"shapes": valid}) if valid else []

    def _paste(self) -> None:
        if not self._current_image_path or not self._canvas.image_size:
            return
        source = None
        sys_text = QApplication.clipboard().text()
        if sys_text and sys_text != self._clipboard_text:
            # Externally copied LabelMe JSON wins over our stale copy.
            parsed = self._system_clipboard_annotations(sys_text)
            if parsed:
                source = parsed
        if source is None:
            source = self._clipboard_annotations
        if not source:
            return

        self._record_undo()
        iw, ih = self._canvas.image_size
        pasted = []
        for src in source:
            ann = copy.deepcopy(src)
            ann.color = self._canvas.color_for_label(ann.label)
            if ann.points:
                dx = max(-min(p[0] for p in ann.points),
                         min(12.0, iw - max(p[0] for p in ann.points)))
                dy = max(-min(p[1] for p in ann.points),
                         min(12.0, ih - max(p[1] for p in ann.points)))
                ann.points = [[round(x + dx, 2), round(y + dy, 2)] for x, y in ann.points]
            self._canvas.annotations.append(ann)
            pasted.append(len(self._canvas.annotations) - 1)
        self._canvas._select(set(pasted), primary=pasted[-1])
        self._update_edit_menu()
        self._update_dirty_ui()

    # ------------------------------------------------------------------ #
    # Saving: quick-save writes the sibling JSON directly (Ctrl+S);
    # Save As… (_save_annotations) goes through a dialog.
    # ------------------------------------------------------------------ #
    def _write_annotations_to(self, target_path, image_path, anns, iw, ih) -> None:
        """Write LabelMe JSON for ``image_path`` to ``target_path``.

        Lossless: starts from the image's original JSON (when available) so
        version, top-level flags, embedded ``imageData`` and per-shape extras
        survive; only ``shapes`` and the dimensions are rewritten.  Atomic
        write: a crash or full disk cannot truncate existing annotations.
        """
        target = Path(target_path)
        key = str(image_path)
        meta = self._json_meta.get(key)
        if not isinstance(meta, dict):
            meta = None
            if target.exists():
                try:
                    existing = json.loads(target.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        meta = existing
                except Exception:
                    meta = None
        data = dict(meta) if meta else {}
        data.setdefault("version", "4.5.6")
        data.setdefault("flags", {})
        data["shapes"] = [ann.to_labelme_shape() for ann in anns]
        data["imagePath"] = Path(image_path).name
        data.setdefault("imageData", None)
        data["imageHeight"] = ih
        data["imageWidth"] = iw

        temp_path = target.with_name(target.name + ".tmp")
        try:
            with open(temp_path, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=2, ensure_ascii=False)
            os.replace(temp_path, target)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

        if not image_path:
            return
        self._json_meta[key] = data
        if data["shapes"]:
            self._known_empty.discard(key)
        else:
            self._known_empty.add(key)
        self._annotations_by_image[key] = list(anns)
        self._saved_sig[key] = _annotation_signature(anns)

    def _write_annotations_json(self, path) -> None:
        image_path = self._current_image_path
        iw, ih = self._canvas.image_size
        self._write_annotations_to(
            path, image_path, self._canvas.annotations, iw, ih
        )
        self._update_dirty_ui()

    def _quick_save(self) -> None:
        if not self._current_image_path:
            QMessageBox.warning(self, "Warning", "No image loaded.")
            return
        path = Path(self._current_image_path).with_suffix(".json")
        try:
            self._write_annotations_json(path)
        except OSError as exc:
            QMessageBox.warning(
                self, "Save failed", f"Could not save {path.name}:\n{exc}"
            )
            return
        self.statusBar().showMessage(f"Saved {path.name}", 2000)

    # ------------------------------------------------------------------ #
    # Open image / folder, navigation
    # ------------------------------------------------------------------ #
    def _open_image(self, path=None) -> None:
        # QPushButton.clicked / QAction.triggered pass a bool "checked"
        # argument; a bool is not a path, so treat it (and None) as "ask".
        if not isinstance(path, (str, os.PathLike)):
            path = None
        if path is None:
            path, _ = QFileDialog.getOpenFileName(
                self, "Open Image", "", _IMAGE_FILTER
            )
        path = str(path) if path else ""
        if not path:
            return
        if not self._prepare_to_leave():
            return
        # Single-file mode: drop any folder context.
        self._image_files = []
        self._current_index = -1
        self._annotations_by_image = {}
        self._history = {}
        self._json_meta = {}
        self._json_errors = {}
        self._saved_sig = {}
        self._known_empty = set()
        self._labels_file = None
        self._current_image_path = ""
        self._populate_image_list()
        self._load_at(Path(path), prepare=False)

    def _open_folder(self, folder=None) -> None:
        # Same signal bool as _open_image: only strings/Paths are real folders.
        if not isinstance(folder, (str, os.PathLike)):
            folder = None
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, "Open Folder")
        folder = str(folder) if folder else ""
        if not folder:
            return
        files = sorted(
            (
                p
                for p in Path(folder).iterdir()
                if p.is_file() and p.suffix.casefold() in IMAGE_EXTENSIONS
            ),
            key=_natural_key,
        )
        if not files:
            QMessageBox.warning(self, "Warning", f"No images found in {folder}.")
            return
        if not self._prepare_to_leave():
            return
        self._image_files = files
        self._annotations_by_image = {}
        self._history = {}
        self._json_meta = {}
        self._json_errors = {}
        self._saved_sig = {}
        self._known_empty = set()
        self._current_image_path = ""
        self._current_index = -1

        labels_file = Path(folder) / "labels.txt"
        self._labels_file = labels_file if labels_file.exists() else None
        self._reset_label_set()
        self._load_labels_file()

        self._populate_image_list()
        self._load_current(0)
        self._settings.setValue("last_folder", folder)

    def _reopen_last_folder(self) -> None:
        folder = self._settings.value("last_folder", "", type=str) or ""
        if not folder or not Path(folder).is_dir():
            QMessageBox.information(
                self, "Reopen Last Folder", "No recent folder found."
            )
            return
        self._open_folder(folder)

    def _load_current(self, index: int) -> bool:
        if not (0 <= index < len(self._image_files)):
            return False
        if not self._prepare_to_leave():
            return False
        self._current_index = index
        return self._load_at(self._image_files[index], prepare=False)

    def _load_at(self, path: Path, prepare: bool = True) -> bool:
        if prepare and not self._prepare_to_leave():
            return False
        self._stash_current()
        self._current_image_path = str(path)
        keep_view = self._lock_zoom
        ok = self._canvas.load_image(str(path), keep_view=keep_view)
        if not ok:
            QMessageBox.warning(self, "Error", f"Could not load image: {path}")
            self._update_position_ui()
            return False

        anns = self._annotations_by_image.get(str(path))
        if anns is None:
            # LabelMe convention: <image-stem>.json sitting next to the image.
            anns = self._load_sibling_annotations(path)
            self._annotations_by_image[str(path)] = list(anns)
            # What is on disk right now defines "clean" for this image.
            self._saved_sig[str(path)] = _annotation_signature(anns)
            if anns or path.with_suffix(".json").exists():
                if anns:
                    self._known_empty.discard(str(path))
                else:
                    self._known_empty.add(str(path))
        anns = list(anns) if anns else []
        self._apply_label_colors(anns)
        self._canvas.annotations = anns
        self._canvas.selected_index = None
        self._canvas.update()
        self.setWindowTitle(f"{APP_NAME} - {path.name}")
        self._update_position_ui()
        self._refresh_list()
        self._sync_labels_from_annotations(self._canvas.annotations)
        self._update_edit_menu()
        self._highlight_current()
        self._refresh_progress()
        self._update_image_row(str(path))
        return True

    def _stash_current(self) -> None:
        """Remember the current image's annotations (in-memory copy)."""
        if self._current_image_path:
            self._annotations_by_image[str(self._current_image_path)] = list(
                self._canvas.annotations
            )

    def _apply_label_colors(self, anns) -> None:
        """Give colourless (e.g. freshly loaded) shapes their label colour."""
        for ann in anns:
            if not ann.color:
                ann.color = self._canvas.color_for_label(ann.label)

    def _load_sibling_annotations(self, path: Path):
        json_path = path.with_suffix(".json")
        if not json_path.exists():
            return []
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("top-level JSON is not an object")
            anns = self._annotations_from_data(data)
        except Exception as exc:  # noqa: BLE001 - surface the filename
            self._json_errors[str(path)] = str(exc)
            self.statusBar().showMessage(
                f"Could not read {json_path.name}: {exc}", 8000
            )
            return []
        self._json_errors.pop(str(path), None)
        self._json_meta[str(path)] = data
        return anns

    @staticmethod
    def _annotations_from_data(data):
        anns = []
        for shape in data.get("shapes", []):
            if not isinstance(shape, dict):
                continue
            anns.append(
                Annotation(
                    label=shape.get("label", "object"),
                    points=shape.get("points", []),
                    shape_type=shape.get("shape_type", "polygon"),
                    group_id=shape.get("group_id"),
                    description=shape.get("description") or "",
                    flags=shape.get("flags") or {},
                    mask=shape.get("mask"),
                    color=shape.get("color"),
                )
            )
        return anns

    def _next_image(self) -> None:
        if self._image_files and 0 <= self._current_index < len(self._image_files) - 1:
            self._load_current(self._current_index + 1)

    def _prev_image(self) -> None:
        if self._image_files and self._current_index > 0:
            self._load_current(self._current_index - 1)

    def _goto_unannotated(self, direction: int) -> None:
        """Jump to the next/previous image with no annotations."""
        if not self._image_files:
            return
        if self._filter_combo.currentIndex() == 2:  # "Annotated" filter
            self._filter_combo.setCurrentIndex(0)
        total = len(self._image_files)
        start = self._current_index
        for step in range(1, total + 1):
            index = (start + direction * step) % total
            if not self._has_annotations(str(self._image_files[index])):
                self._load_current(index)
                return
        self.statusBar().showMessage("All images are annotated", 3000)

    # ------------------------------------------------------------------ #
    # Image list / progress (annotated state per image)
    # ------------------------------------------------------------------ #
    def _has_annotations(self, path: str) -> bool:
        """Annotated?  Live state for visited images, JSON presence otherwise."""
        if path == self._current_image_path:
            return bool(self._canvas.annotations)
        if path in self._annotations_by_image:
            return bool(self._annotations_by_image[path])
        if path in self._known_empty:
            return False
        return Path(path).with_suffix(".json").exists()

    def _populate_image_list(self) -> None:
        if not hasattr(self, "_image_list"):
            return
        query = self._search_edit.text().strip().casefold()
        mode = self._filter_combo.currentIndex()  # 0 all, 1 todo, 2 done
        self._image_list.blockSignals(True)
        self._image_list.clear()
        self._image_items = {}
        for path in self._image_files:
            has_annotations = self._has_annotations(str(path))
            if (mode == 1 and has_annotations) or (mode == 2 and not has_annotations):
                continue
            if query and query not in path.name.casefold():
                continue
            item = QListWidgetItem(
                ("✔ " if has_annotations else "   ") + path.name
            )
            item.setData(Qt.ItemDataRole.UserRole, str(path))
            if str(path) in self._json_errors:
                item.setText("⚠ " + item.text())
                item.setToolTip(self._json_errors[str(path)])
            self._image_items[str(path)] = item
            self._image_list.addItem(item)
        self._image_list.blockSignals(False)
        self._highlight_current()
        self._refresh_progress()

    def _update_image_row(self, path: str) -> None:
        item = self._image_items.get(path)
        if item is None:
            return
        text = ("✔ " if self._has_annotations(path) else "   ") + Path(path).name
        if path in self._json_errors:
            text = "⚠ " + text
            item.setToolTip(self._json_errors[path])
        item.setText(text)

    def _refresh_progress(self) -> None:
        total = len(self._image_files)
        if not total:
            self._progress_label.setText("No folder opened")
            return
        done = sum(1 for path in self._image_files if self._has_annotations(str(path)))
        self._progress_label.setText(f"{done} / {total} annotated")

    def _highlight_current(self) -> None:
        if not hasattr(self, "_image_list"):
            return
        item = self._image_items.get(self._current_image_path)
        self._image_list.blockSignals(True)
        if item is not None:
            self._image_list.setCurrentItem(item)
            self._image_list.scrollToItem(item)
        else:
            self._image_list.clearSelection()
            self._image_list.setCurrentRow(-1)
        self._image_list.blockSignals(False)

    def _on_image_list_activated(self, item: QListWidgetItem) -> None:
        path = item.data(Qt.ItemDataRole.UserRole)
        if not path:
            return
        try:
            index = self._image_files.index(Path(path))
        except ValueError:
            return
        if index == self._current_index:
            return
        if not self._load_current(index):
            self._highlight_current()

    def _update_position_ui(self) -> None:
        dirty = "● " if self._is_dirty() else ""
        if self._image_files and 0 <= self._current_index < len(self._image_files):
            name = self._image_files[self._current_index].name
            self._position_label.setText(
                f"{dirty}{self._current_index + 1} / {len(self._image_files)} — {name}"
            )
            self._btn_prev.setEnabled(self._current_index > 0)
            self._btn_next.setEnabled(
                self._current_index < len(self._image_files) - 1
            )
        elif self._current_image_path:
            self._position_label.setText(f"{dirty}{Path(self._current_image_path).name}")
            self._btn_prev.setEnabled(False)
            self._btn_next.setEnabled(False)
        else:
            self._position_label.setText("No image opened")
            self._btn_prev.setEnabled(False)
            self._btn_next.setEnabled(False)

    # ------------------------------------------------------------------ #
    # Label / list actions
    # ------------------------------------------------------------------ #
    def _on_default_label_changed(self, text: str) -> None:
        self._canvas.default_label = text.strip()
        if text.strip():
            self._last_label = text.strip()

    def _add_label(self) -> None:
        text = self._label_combo.currentText().strip()
        if not text:
            return
        self._register_label(text)
        self._label_combo.setCurrentText(text)  # signal syncs canvas + last label

    def _refresh_list(self) -> None:
        self._list_widget.blockSignals(True)
        self._list_widget.clear()
        for i, ann in enumerate(self._canvas.annotations):
            extra = []
            if ann.description:
                extra.append("✎")
            if ann.flags:
                extra.append("⚑")
            if ann.group_id is not None:
                extra.append(f"#{ann.group_id}")
            suffix = ("  " + " ".join(extra)) if extra else ""
            item = QListWidgetItem(
                f"{i + 1}. [{ann.label}] {len(ann.points)} pts{suffix}"
            )
            item.setData(Qt.ItemDataRole.UserRole, i)
            self._list_widget.addItem(item)
        for idx in sorted(self._canvas.selected_indices):
            if 0 <= idx < self._list_widget.count():
                self._list_widget.item(idx).setSelected(True)
        primary = self._canvas.selected_index
        if primary is not None and 0 <= primary < self._list_widget.count():
            self._list_widget.setCurrentRow(primary)
        self._list_widget.blockSignals(False)

    def _on_selection_changed(self) -> None:
        selected = {
            row
            for row in range(self._list_widget.count())
            if self._list_widget.item(row).isSelected()
        }
        self._canvas.selected_indices = selected
        self._canvas.update()

    def _delete_selected(self) -> None:
        indices = self._selected_indices()
        if not indices:
            return
        self._record_undo()
        for idx in sorted(indices, reverse=True):
            del self._canvas.annotations[idx]
        n = len(self._canvas.annotations)
        if n == 0:
            self._canvas.selected_index = None
        else:
            self._canvas.selected_index = min(indices[0], n - 1)
        self._refresh_list()
        self._canvas.update()
        self._update_edit_menu()
        self._update_dirty_ui()

    def _set_label_for_selected(self) -> None:
        indices = self._selected_indices()
        if not indices:
            QMessageBox.information(self, "Info", "Select an annotation first.")
            return
        text = self._label_combo.currentText().strip()
        if not text:
            return
        # Every label has one canonical colour; applying it to the
        # selection *and* every existing shape with that label keeps
        # "same label = same colour" true everywhere.
        new_color = self._canvas.color_for_label(text)
        self._last_label = text
        self._register_label(text)
        selected = set(indices)
        affected = [
            a
            for i, a in enumerate(self._canvas.annotations)
            if a.label == text or i in selected
        ]
        if all(a.label == text and a.color == new_color for a in affected):
            return  # nothing actually changes; don't burn an undo step
        self._record_undo()
        for ann in affected:
            ann.label = text
            ann.color = new_color
        self._refresh_list()
        self._canvas.update()
        self._update_edit_menu()
        self._update_dirty_ui()

    def _edit_shape_properties(self) -> None:
        """Edit description / group_id / flags for the selected shape(s)."""
        indices = self._selected_indices()
        if not indices:
            QMessageBox.information(self, "Info", "Select an annotation first.")
            return
        shapes = [self._canvas.annotations[i] for i in indices]
        dialog = ShapePropertiesDialog(self, shapes)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        description, group_id, flags = dialog.values()
        if all(
            ann.description == description
            and ann.group_id == group_id
            and (ann.flags or {}) == flags
            for ann in shapes
        ):
            return  # nothing changed; don't burn an undo step
        self._record_undo()
        for ann in shapes:
            ann.description = description
            ann.group_id = group_id
            ann.flags = dict(flags)
        self._refresh_list()
        self._canvas.update()
        self._update_dirty_ui()

    # ------------------------------------------------------------------ #
    # AI defect check (trained Mask R-CNN + OK-sample fallback)
    # ------------------------------------------------------------------ #
    def _load_ai_thresholds(self) -> dict[str, float]:
        """Per-class confidence floors persisted as a JSON object."""
        raw = self._settings.value("ai_thresholds", "", type=str) or ""
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        if not isinstance(parsed, dict):
            return {}
        out: dict[str, float] = {}
        for key, value in parsed.items():
            try:
                score = float(value)
            except (TypeError, ValueError):
                continue
            if 0.0 <= score <= 1.0:
                out[str(key)] = score
        return out

    def _ai_threshold_for(self, label: str) -> float:
        return float(self._ai_thresholds.get(label, self._ai_score))

    def _ai_floor(self) -> float:
        """Lowest configured floor: what the backend should not pre-filter."""
        values = [v for v in self._ai_thresholds.values() if 0.0 < v <= 1.0]
        return min(values) if values else float(self._ai_score)

    def _ai_cache_key(self, image_path) -> tuple:
        """Identity of a model run; deliberately excludes the thresholds.

        The backend always returns candidates down to ``_AI_BACKEND_FLOOR``,
        so changing a per-class floor only needs a re-filter of the cached
        raw instances — no second inference run.
        """
        try:
            mtime = Path(image_path).stat().st_mtime_ns
        except OSError:
            mtime = 0
        return (
            str(image_path),
            mtime,
            self._ai_weights,
            self._ai_classes,
            self._ai_device,
            self._ai_config,
        )

    def _ai_model_configured(self) -> bool:
        """True when a checkpoint and a Python interpreter are both usable."""
        return bool(
            self._ai_weights
            and Path(self._ai_weights).is_file()
            and self._ai_python
            and Path(self._ai_python).is_file()
        )

    def _update_ai_status(self) -> None:
        if not hasattr(self, "_ai_status_label"):
            return
        if self._ai_model_configured():
            if self._ai_thresholds:
                classes = [
                    c.strip()
                    for c in self._ai_classes.split(",")
                    if c.strip()
                ]
                detail = " · ".join(
                    f"{name} {self._ai_threshold_for(name):.2f}"
                    for name in classes
                )
            else:
                detail = f"score ≥ {self._ai_score:.2f}"
            self._ai_status_label.setText(
                f"Model: {Path(self._ai_weights).name}\n"
                f"{detail} · {self._ai_device}"
            )
            return
        if self._ai_model.ready:
            skipped = (
                f" · {self._ai_model.skipped} skipped"
                if self._ai_model.skipped
                else ""
            )
            self._ai_status_label.setText(
                f"OK model: {self._ai_model.sample_count} images\n"
                f"{self._ai_model.width}×{self._ai_model.height} · "
                f"{self._ai_sigma:.1f}σ{skipped}"
            )
            return
        folder = self._settings.value("ai_folder", "", type=str) or ""
        if folder:
            self._ai_status_label.setText(
                f"Saved OK folder:\n{Path(folder).name}\n"
                "(AI Check loads/trains it)"
            )
        elif self._ai_weights:
            self._ai_status_label.setText(
                "Model not found:\n"
                f"{Path(self._ai_weights).name}\n"
                "Choose it again with Set AI Model"
            )
        else:
            self._ai_status_label.setText("No AI model yet")

    def _choose_ai_model(self, path=None) -> None:
        # Button/menu signals pass a bool "checked"; only paths are files.
        if not isinstance(path, (str, os.PathLike)):
            path = None
        if path is None:
            start = (
                str(Path(self._ai_weights).parent)
                if self._ai_weights
                else str(Path.home())
            )
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Select AI Model Checkpoint",
                start,
                "PyTorch checkpoint (*.pth *.pt);;All files (*)",
            )
        if not path:
            return
        path = Path(path)
        if not path.is_file():
            QMessageBox.warning(self, "AI model", f"Not a file:\n{path}")
            return
        self._ai_weights = str(path)
        self._settings.setValue("ai_model_path", self._ai_weights)
        sibling = path.parent / "config.yaml"
        if sibling.is_file():
            self._ai_config = str(sibling)
            self._settings.setValue("ai_config", self._ai_config)
        self._update_ai_status()
        message = f"AI model set: {path.name}"
        if not self._ai_python:
            message += " — now choose the AI Python interpreter"
        self.statusBar().showMessage(message, 6000)

    def _choose_ai_python(self, path=None) -> None:
        if not isinstance(path, (str, os.PathLike)):
            path = None
        if path is None:
            start = (
                str(Path(self._ai_python).parent)
                if self._ai_python
                else str(Path.home())
            )
            path, _ = QFileDialog.getOpenFileName(
                self,
                "Select AI Python Interpreter",
                start,
                "All files (*)",
            )
        if not path:
            return
        path = Path(path)
        if not path.is_file():
            QMessageBox.warning(self, "AI Python", f"Not a file:\n{path}")
            return
        self._ai_python = str(path)
        self._settings.setValue("ai_python", self._ai_python)
        self._update_ai_status()
        self.statusBar().showMessage(
            f"AI Python set: {path}", 6000
        )

    def _train_ai_model(self, folder) -> bool:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            info = self._ai_model.train(folder)
        except (ValueError, OSError) as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "AI model", str(exc))
            return False
        except Exception as exc:  # pragma: no cover - defensive
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(
                self, "AI model", f"Could not train the OK model:\n{exc}"
            )
            return False
        else:
            QApplication.restoreOverrideCursor()
        self._settings.setValue("ai_folder", self._ai_model.folder)
        self._update_ai_status()
        message = (
            f"AI model ready: {info['used']} OK images, "
            f"{info['width']}×{info['height']} grid"
        )
        if info["skipped"]:
            message += f" ({info['skipped']} unreadable skipped)"
        self.statusBar().showMessage(message, 6000)
        return True

    def _choose_ai_samples(self, folder=None) -> None:
        # Button/menu signals pass a bool "checked"; only paths are folders.
        if not isinstance(folder, (str, os.PathLike)):
            folder = None
        if folder is None:
            folder = QFileDialog.getExistingDirectory(
                self, "Select OK Sample Folder"
            )
        if not folder:
            return
        self._train_ai_model(Path(folder))

    def _ensure_ai_model(self) -> bool:
        if self._ai_model.ready:
            return True
        folder = self._settings.value("ai_folder", "", type=str) or ""
        if not folder or not Path(folder).is_dir():
            QMessageBox.information(
                self,
                "AI Check",
                "No AI model configured.\n\n"
                "Use AI → Set AI Model (.pth)… to pick a trained "
                "checkpoint (e.g. model_best.pth), or AI → Use OK Sample "
                "Folder for the lightweight fallback.",
            )
            return False
        return self._train_ai_model(Path(folder))

    @staticmethod
    def _parse_ai_payload(stdout: str):
        """Return the JSON object printed by ai_infer.py (or None)."""
        for line in reversed((stdout or "").splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                payload = json.loads(line)
            except (TypeError, ValueError):
                continue
            if isinstance(payload, dict):
                return payload
        return None

    def _ai_check(self) -> None:
        if self._canvas._pixmap is None or not self._current_image_path:
            QMessageBox.information(
                self, "AI Check", "Open an image to scan first."
            )
            return
        if self._ai_model_configured():
            self._ai_check_with_model()
            return
        if not self._ensure_ai_model():
            return
        self._ai_check_with_samples()

    def _ai_command_for(self, image_path) -> list[str]:
        cmd = [
            self._ai_python,
            str(_AI_SCRIPT),
            str(image_path),
            "--weights",
            self._ai_weights,
            # Always ask the backend for every candidate; per-class floors
            # are applied client-side (and re-applied instantly on change).
            "--score",
            f"{_AI_BACKEND_FLOOR:.3f}",
            "--classes",
            self._ai_classes,
            "--device",
            self._ai_device,
        ]
        if self._ai_config and Path(self._ai_config).is_file():
            cmd += ["--config", self._ai_config]
        return cmd

    def _cancel_current_ai(self) -> None:
        self._ai_batch_cancel = True
        worker = getattr(self, "_ai_worker", None)
        if worker is not None:
            worker.cancel()
        loop = getattr(self, "_ai_loop", None)
        if loop is not None:
            loop.quit()

    def _run_ai_command(self, cmd, title="AI Check", label="Running model…", dialog=None):
        """Run the backend without freezing the GUI.

        Returns ``(returncode, stdout, stderr)``, an exception, or ``None``
        when the user cancels.  ``Popen`` runs in ``_AIWorker``; a local
        event loop keeps the window responsive and Cancel kills the child.
        """
        worker = _AIWorker(cmd, parent=self)
        self._ai_worker = worker
        self._ai_loop = None

        own_dialog = dialog is None
        cancel_slot = self._cancel_current_ai
        if own_dialog:
            dialog = QProgressDialog(label, "Cancel", 0, 0, self)
            dialog.setWindowTitle(title)
            dialog.setMinimumDuration(0)
            dialog.setWindowModality(Qt.WindowModality.WindowModal)
            dialog.setAutoClose(False)
            dialog.setAutoReset(False)
            dialog.canceled.connect(cancel_slot)
        worker.start()
        if own_dialog:
            dialog.show()
        # Pump UI events while the worker runs; Cancel kills the child so
        # this loop exits promptly instead of waiting for the timeout.
        while worker.isRunning():
            QApplication.processEvents()
            worker.wait(20)
        worker.wait()
        QApplication.processEvents()
        if own_dialog:
            # Closing a QProgressDialog emits canceled; drop the connection
            # first so a finished run is not mistaken for a cancellation.
            try:
                dialog.canceled.disconnect(cancel_slot)
            except (TypeError, RuntimeError):
                pass
            dialog.close()
        self._ai_worker = None
        if worker.cancelled or worker.result is None:
            return None
        return worker.result

    def _ai_check_with_model(self) -> None:
        cmd = self._ai_command_for(self._current_image_path)
        result = self._run_ai_command(cmd)
        if result is None:
            self.statusBar().showMessage("AI Check cancelled", 4000)
            return
        if isinstance(result, subprocess.TimeoutExpired):
            QMessageBox.warning(
                self, "AI Check", "The AI model did not finish within 5 minutes."
            )
            return
        if isinstance(result, Exception):
            QMessageBox.warning(
                self, "AI Check", f"Could not run the AI backend:\n{result}"
            )
            return

        returncode, stdout, stderr = result
        payload = self._parse_ai_payload(stdout)
        if payload is None:
            detail = (stderr or stdout or "").strip()[-1500:]
            QMessageBox.warning(
                self,
                "AI Check",
                "The AI backend returned no result.\n\n"
                f"exit code: {returncode}\n{detail}",
            )
            return
        if not payload.get("ok"):
            QMessageBox.warning(
                self, "AI Check", str(payload.get("error") or "Unknown error")
            )
            return
        instances = payload.get("instances") or []
        self._ai_cache[self._ai_cache_key(self._current_image_path)] = instances
        self._apply_ai_instances(instances)

    def _ai_check_with_samples(self) -> None:
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            suggestions = self._ai_model.detect(
                self._current_image_path, sigma=self._ai_sigma
            )
        except (ValueError, OSError) as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "AI Check", str(exc))
            return
        except Exception as exc:  # pragma: no cover - defensive
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(
                self, "AI Check", f"Could not scan the image:\n{exc}"
            )
            return
        else:
            QApplication.restoreOverrideCursor()

        if suggestions is None:
            QMessageBox.warning(
                self, "AI Check", "The current image could not be decoded."
            )
            return
        if not suggestions:
            self.statusBar().showMessage(
                f"AI Check: no NG region above {self._ai_sigma:.1f}σ — "
                "image looks OK",
                8000,
            )
            return

        self._record_undo()
        start = len(self._canvas.annotations)
        label = self._ai_label or "NG"
        for suggestion in suggestions:
            annotation = Annotation(
                label=label,
                points=suggestion.points,
                description=(
                    f"AI suggested NG (score {suggestion.score:.1f}σ)"
                ),
                flags=suggestion.as_flags(),
            )
            annotation.color = self._canvas.color_for_label(label)
            self._canvas.annotations.append(annotation)
        low = min(s.score for s in suggestions)
        high = max(s.score for s in suggestions)
        self._register_label(label)
        self._canvas._select(
            set(range(start, len(self._canvas.annotations))), primary=start
        )
        self._sync_selection_ui()
        self._canvas.update()
        self._update_dirty_ui()
        self.statusBar().showMessage(
            f"AI Check: {len(suggestions)} NG suggestion(s), "
            f"{low:.1f}–{high:.1f}σ — review, then save",
            8000,
        )

    def _clean_ai_instances(self, instances):
        """Validate backend instances and apply the per-class floors."""
        cleaned = []
        for item in instances:
            if not isinstance(item, dict):
                continue
            raw = item.get("points") or []
            try:
                points = [[float(x), float(y)] for x, y in raw]
            except (TypeError, ValueError):
                continue
            if len(points) < 3:
                continue
            label = str(item.get("label") or "NG").strip() or "NG"
            try:
                score = float(item.get("score") or 0.0)
            except (TypeError, ValueError):
                score = 0.0
            if score < self._ai_threshold_for(label):
                continue
            cleaned.append((label, points, score))
        return cleaned

    def _merge_ai_annotations(self, anns, cleaned):
        """Return ``anns`` with old AI shapes replaced by ``cleaned``."""
        kept = [a for a in anns if not (a.flags or {}).get("ai")]
        for label, points, score in cleaned:
            annotation = Annotation(
                label=label,
                points=points,
                description=f"AI {label} ({score:.2f})",
                flags={"ai": True, "score": round(score, 3)},
            )
            annotation.color = self._canvas.color_for_label(label)
            kept.append(annotation)
        return kept

    def _apply_ai_instances(self, instances) -> None:
        """Turn backend instances into real annotations (one undo step).

        Re-running AI Check replaces the previous AI suggestions on this
        image instead of stacking duplicates; manually drawn shapes and
        annotations loaded from JSON are untouched.
        """
        cleaned = self._clean_ai_instances(instances)
        old_ai = [
            i
            for i, ann in enumerate(self._canvas.annotations)
            if (ann.flags or {}).get("ai")
        ]
        if not cleaned:
            if not old_ai:
                self.statusBar().showMessage(
                    "AI Check: no defect detected — image looks OK", 8000
                )
                return
            self._record_undo()
            self._canvas.annotations = [
                ann
                for i, ann in enumerate(self._canvas.annotations)
                if i not in set(old_ai)
            ]
            self._refresh_list()
            self._canvas.update()
            self._update_dirty_ui()
            self.statusBar().showMessage(
                "AI Check: no defect detected — previous AI suggestions removed",
                8000,
            )
            return

        self._record_undo()
        before = len(self._canvas.annotations)
        self._canvas.annotations = self._merge_ai_annotations(
            self._canvas.annotations, cleaned
        )
        start = before - len(old_ai)
        counts: dict[str, int] = {}
        for label, _points, _score in cleaned:
            self._register_label(label)
            counts[label] = counts.get(label, 0) + 1
        summary = ", ".join(
            f"{name} {count}" for name, count in sorted(counts.items())
        )
        if start < len(self._canvas.annotations):
            self._canvas._select(
                set(range(start, len(self._canvas.annotations))), primary=start
            )
        self._sync_selection_ui()
        self._canvas.update()
        self._update_dirty_ui()
        self.statusBar().showMessage(
            f"AI Check: {len(cleaned)} defect suggestion(s) "
            f"({summary}) — review, then save",
            8000,
        )

    def _ai_apply_to_path(self, path, instances) -> int:
        """Apply AI instances to one image (current canvas or a sibling)."""
        path = Path(path)
        cleaned = self._clean_ai_instances(instances)
        if str(path) == self._current_image_path:
            self._apply_ai_instances(instances)
            # Persist immediately: a folder batch must leave disk consistent
            # even when the current image is the one being annotated.
            self._write_annotations_json(path.with_suffix(".json"))
            return len(cleaned)
        anns = self._annotations_by_image.get(str(path))
        if anns is None:
            anns = self._load_sibling_annotations(path)
        merged = self._merge_ai_annotations(list(anns), cleaned)
        size = QImageReader(str(path)).size()
        if not size.isValid():
            raise OSError(f"unreadable image: {path.name}")
        self._write_annotations_to(
            path.with_suffix(".json"),
            str(path),
            merged,
            size.width(),
            size.height(),
        )
        return len(cleaned)

    def _ai_check_folder(self) -> None:
        """Scan every image in the open folder, one at a time, cancellably."""
        if not self._image_files:
            QMessageBox.information(
                self, "AI Check Folder", "Open a folder first."
            )
            return
        if not self._ai_model_configured():
            self._ensure_ai_model()
            if not self._ai_model_configured():
                QMessageBox.information(
                    self,
                    "AI Check Folder",
                    "Batch scan needs a trained checkpoint (.pth).\n"
                    "Configure one with AI → Set AI Model.",
                )
                return
        count = len(self._image_files)
        reply = QMessageBox.question(
            self,
            "AI Check Folder",
            f"Scan all {count} images and replace their AI suggestions?\n\n"
            "Manual and loaded shapes are never touched; only shapes flagged "
            "ai=true are replaced. Each result is saved next to its image.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        dialog = QProgressDialog(
            "AI Check: scanning folder…", "Cancel", 0, count, self
        )
        dialog.setWindowTitle("AI Check Folder")
        dialog.setMinimumDuration(0)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        dialog.setAutoClose(False)
        dialog.setAutoReset(False)
        self._ai_batch_cancel = False
        cancel_slot = self._cancel_current_ai
        dialog.canceled.connect(cancel_slot)
        dialog.show()

        scanned = saved = failed = added = 0
        try:
            for i, path in enumerate(self._image_files):
                if self._ai_batch_cancel:
                    break
                dialog.setValue(i)
                dialog.setLabelText(
                    f"AI Check: {path.name} ({i + 1}/{count})"
                )
                QApplication.processEvents()
                key = self._ai_cache_key(path)
                instances = self._ai_cache.get(key)
                if instances is None:
                    result = self._run_ai_command(
                        self._ai_command_for(path), dialog=dialog
                    )
                    if self._ai_batch_cancel:
                        break
                    if isinstance(result, tuple):
                        returncode, stdout, stderr = result
                        payload = self._parse_ai_payload(stdout)
                        if payload is not None and payload.get("ok"):
                            instances = payload.get("instances") or []
                            self._ai_cache[key] = instances
                        else:
                            failed += 1
                            continue
                    else:
                        failed += 1
                        continue
                scanned += 1
                try:
                    added += self._ai_apply_to_path(path, instances)
                    saved += 1
                except OSError:
                    failed += 1
        finally:
            try:
                dialog.canceled.disconnect(cancel_slot)
            except (TypeError, RuntimeError):
                pass
            dialog.close()

        self._refresh_progress()
        self._update_dirty_ui()
        suffix = " (cancelled)" if self._ai_batch_cancel else ""
        self.statusBar().showMessage(
            f"AI Check Folder: {scanned} scanned, {saved} saved, "
            f"{added} suggestion(s), {failed} failed{suffix}",
            10000,
        )

    def _ai_sensitivity(self) -> None:
        if self._ai_model_configured():
            value, ok = QInputDialog.getDouble(
                self,
                "AI Detection Threshold",
                "Minimum confidence (0.05–0.95):",
                self._ai_score,
                0.60,
                0.99,
                2,
            )
            if not ok:
                return
            self._ai_score = float(value)
            self._settings.setValue("ai_score", self._ai_score)
            self._update_ai_status()
            self.statusBar().showMessage(
                f"AI threshold: score ≥ {self._ai_score:.2f} "
                "(lower = more suggestions)",
                4000,
            )
            return
        value, ok = QInputDialog.getDouble(
            self,
            "AI Sensitivity",
            "Anomaly threshold (standard deviations):",
            self._ai_sigma,
            1.5,
            10.0,
            1,
        )
        if not ok:
            return
        self._ai_sigma = float(value)
        self._settings.setValue("ai_sigma", self._ai_sigma)
        self._update_ai_status()
        self.statusBar().showMessage(
            f"AI threshold: {self._ai_sigma:.1f}σ "
            "(lower = more suggestions)",
            4000,
        )

    def _reapply_ai_thresholds_live(self) -> bool:
        """Re-filter the current image's AI shapes without re-running the model.

        If the raw backend candidates are cached, they are filtered with the
        new per-class floors and re-applied (one undo step). Otherwise only
        existing AI shapes that are now below their floor can be removed;
        lowering a floor then needs one AI Check run for new candidates.
        """
        if not self._current_image_path or self._canvas._pixmap is None:
            return False
        raw = self._ai_cache.get(self._ai_cache_key(self._current_image_path))
        if raw is not None:
            self._apply_ai_instances(raw)
            self.statusBar().showMessage(
                "AI thresholds applied live — cached suggestions re-filtered",
                6000,
            )
            return True

        kept = []
        dropped = 0
        for ann in self._canvas.annotations:
            if (ann.flags or {}).get("ai"):
                try:
                    score = float((ann.flags or {}).get("score") or 0.0)
                except (TypeError, ValueError):
                    score = 0.0
                if score < self._ai_threshold_for(ann.label):
                    dropped += 1
                    continue
            kept.append(ann)
        if not dropped:
            return False
        self._record_undo()
        self._canvas.annotations = kept
        self._refresh_list()
        self._canvas.update()
        self._update_dirty_ui()
        self.statusBar().showMessage(
            f"AI thresholds: {dropped} suggestion(s) below the new floor "
            "removed; run AI Check to add lower-scoring ones",
            8000,
        )
        return True

    def _ai_per_class_thresholds(self) -> None:
        """Edit one confidence floor per class (persisted to QSettings)."""
        if not self._ai_model_configured():
            # The OK-sample fallback is not class-based; reuse sigma prompt.
            self._ai_sensitivity()
            return
        classes = [c.strip() for c in self._ai_classes.split(",") if c.strip()]
        if not classes:
            classes = ["NG"]
        dialog = QDialog(self)
        dialog.setWindowTitle("AI Per-class Thresholds")
        dialog.setMinimumWidth(320)
        form = QFormLayout(dialog)
        spins = {}
        for name in classes:
            spin = QDoubleSpinBox()
            spin.setRange(0.05, 0.99)
            spin.setSingleStep(0.05)
            spin.setDecimals(2)
            spin.setValue(float(self._ai_thresholds.get(name, self._ai_score)))
            form.addRow(f"{name}:", spin)
            spins[name] = spin
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        hint = QLabel(
            "Changes are applied immediately to the current image using its "
            "cached AI candidates — no model re-run. Lowering a floor for an "
            "image that was never scanned needs one AI Check."
        )
        hint.setWordWrap(True)
        form.addRow(hint)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._ai_thresholds = {
            name: float(spins[name].value()) for name in classes
        }
        self._settings.setValue(
            "ai_thresholds", json.dumps(self._ai_thresholds)
        )
        self._ai_score = self._ai_floor()
        self._settings.setValue("ai_score", self._ai_score)
        self._update_ai_status()
        applied = self._reapply_ai_thresholds_live()
        summary = ", ".join(
            f"{name} {value:.2f}"
            for name, value in self._ai_thresholds.items()
        )
        suffix = " — applied live" if applied else " — affects the next scan"
        self.statusBar().showMessage(f"AI thresholds: {summary}{suffix}", 6000)

    def _clear_ai_model(self) -> None:
        self._ai_model = OKSampleModel()
        self._ai_weights = ""
        self._ai_config = ""
        for key in ("ai_folder", "ai_model_path", "ai_config"):
            self._settings.remove(key)
        self._update_ai_status()
        self.statusBar().showMessage("AI model cleared", 3000)

    # ------------------------------------------------------------------ #
    # Save / load dialogs
    # ------------------------------------------------------------------ #
    def _save_annotations(self) -> None:
        if not self._current_image_path:
            QMessageBox.warning(self, "Warning", "No image loaded.")
            return
        current = Path(self._current_image_path)
        sibling = str(current.with_suffix(".json"))
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Annotations", sibling, "JSON (*.json)"
        )
        if not path:
            return
        try:
            self._write_annotations_json(path)
        except OSError as exc:
            QMessageBox.warning(
                self, "Save failed", f"Could not save {path}:\n{exc}"
            )
            return
        QMessageBox.information(self, "Saved", f"Annotations saved to {path}")

    def _load_annotations(self) -> None:
        if not self._current_image_path:
            QMessageBox.warning(self, "Warning", "No image loaded.")
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Annotations", "", "JSON (*.json)"
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if not isinstance(data, dict):
                raise ValueError("top-level JSON is not an object")
            anns = self._annotations_from_data(data)
        except Exception as exc:  # noqa: BLE001 - report to the user
            QMessageBox.warning(
                self, "Load failed", f"Could not read {Path(path).name}:\n{exc}"
            )
            return
        self._apply_label_colors(anns)
        # Replacing annotations is undoable, like any other edit.
        self._record_undo()
        self._canvas.annotations = anns
        self._annotations_by_image[str(self._current_image_path)] = list(anns)
        self._canvas.selected_index = None
        self._refresh_list()
        self._sync_labels_from_annotations(self._canvas.annotations)
        self._canvas.update()
        self._update_edit_menu()
        self._update_dirty_ui()

    # ------------------------------------------------------------------ #
    # Help / window lifecycle
    # ------------------------------------------------------------------ #
    def _show_shortcuts(self) -> None:
        QMessageBox.information(
            self,
            "Keyboard Shortcuts",
            "<b>Images</b><br>"
            "Ctrl+O / Ctrl+Shift+O — open image / folder<br>"
            "← → or PgUp PgDn — previous / next image<br>"
            "N / Shift+N — next / previous unannotated image<br>"
            "Ctrl+S — save annotations now<br><br>"
            "<b>Labels</b><br>"
            "1–9 — pick a label by position<br>"
            "Type + Enter — add a label<br><br>"
            "<b>Shapes</b><br>"
            "R / P — rectangle / polygon tool<br>"
            "Drag on empty space — draw rectangle<br>"
            "Polygon: click empty space for points; clicking an existing shape "
            "selects/moves it (Shift+click draws on top); Enter, double-click "
            "or clicking the first point finishes; Esc cancels; Backspace "
            "removes the last point<br>"
            "Click — select; drag inside — move<br>"
            "Drag a corner/edge handle — resize<br>"
            "Drag a vertex handle — reshape polygon<br>"
            "Alt+click a vertex — delete that point<br><br>"
            "<b>Edit</b><br>"
            "Ctrl+Z / Ctrl+Y — undo / redo<br>"
            "Ctrl+C / X / V / D — copy / cut / paste / duplicate<br>"
            "Delete — delete selection; Esc — deselect<br>"
            "Ctrl+A — select all; Ctrl+Tab — cycle selection<br>"
            "Ctrl+E — edit shape description / group / flags<br><br>"
            "<b>View</b><br>"
            "Ctrl+= / Ctrl+- / Ctrl+0 — zoom in / out / fit<br>"
            "Scroll (wheel / two fingers) — pan the image; Shift+wheel — "
            "horizontal<br>"
            "Pinch or Ctrl+wheel — zoom at cursor; sidebar − % + Fit<br>"
            "Middle-drag or Space+drag — pan<br>"
            "Double-click — reset zoom<br>"
            "H — hide/show annotations<br>"
            "] / [ — brighten / darken the image (\\ resets)<br>"
            "} / { — raise / lower contrast (Ctrl+\\ resets)",
        )

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME} {APP_VERSION}</b><br>"
            "Fast, keyboard-first rectangle and polygon annotation.<br>"
            "Drag a rectangle or click a polygon; auto-save, lossless "
            "LabelMe-compatible JSON, validation, and COCO/YOLO export.<br><br>"
            "JSON is written in LabelMe format (shapes in image pixel "
            "coordinates, sibling <i>&lt;stem&gt;.json</i> by default).",
        )

    def closeEvent(self, event) -> None:  # type: ignore[override]
        if not self._prepare_to_leave(for_close=True):
            event.ignore()
            return
        self._settings.setValue("geometry", self.saveGeometry())
        self._settings.setValue("auto_save", self._auto_save)
        self._settings.setValue("lock_zoom", self._lock_zoom)
        super().closeEvent(event)


def main() -> None:
    args = sys.argv[1:]

    if args and args[0] in ("--version", "-V"):
        print(f"{APP_NAME} {APP_VERSION}")
        return

    if args and args[0] in ("--validate", "-v"):
        if len(args) < 2:
            print("usage: python3 main.py --validate <folder>")
            raise SystemExit(2)
        # Validation never shows a window; force the headless platform so it
        # works over SSH/CI and on machines without libxcb-cursor0.
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication(sys.argv[:1])  # image plugins need an app instance
        raise SystemExit(validate_folder(args[1]))

    if args and args[0] == "--export":
        if len(args) < 4 or args[1] not in ("coco", "yolo", "yolo-seg"):
            print(
                "usage: python3 main.py --export coco <folder> <out.json>\n"
                "       python3 main.py --export yolo <folder> <outdir>\n"
                "       python3 main.py --export yolo-seg <folder> <outdir>"
            )
            raise SystemExit(2)
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        app = QApplication(sys.argv[:1])  # QImageReader needs an app instance
        if args[1] == "coco":
            raise SystemExit(export_coco(args[2], args[3]))
        if args[1] == "yolo-seg":
            raise SystemExit(export_yolo_seg(args[2], args[3]))
        raise SystemExit(export_yolo(args[2], args[3]))

    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    # Optional CLI arg: python3 main.py <image-or-folder>
    if args:
        target = Path(args[0])
        if target.is_dir():
            window._open_folder(str(target))
        elif target.is_file():
            window._open_image(str(target))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
