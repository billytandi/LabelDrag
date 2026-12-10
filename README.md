# LabelDrag

**Fast, keyboard-first image annotation for LabelMe-compatible JSON.**
Drag a rectangle or click a polygon, label it, and move on — nothing to save,
nothing to configure. Built with PyQt6.

LabelDrag is a focused alternative to [labelme](https://github.com/wkentaro/labelme)
for bounding-box and polygon labeling on large folders. It reads and writes
the same JSON format, so existing datasets and training pipelines keep working,
but it is built around the parts that actually slow batch annotation down:
saving, progress tracking, and moving between images.

```
python3 main.py /path/to/dataset
```

![LabelDrag screenshot](docs/screenshot.png)

---

## Why use this instead of labelme?

| | LabelDrag | labelme |
|---|---|---|
| Rectangle by dragging | ✅ drag, converted to a 4-point polygon | ✅ |
| Polygon by clicking points | ✅ | ✅ |
| Resize boxes with handles | ✅ corners + edge midpoints | partial |
| Drag individual polygon vertices | ✅ | ✅ |
| Save on navigation (auto-save) | ✅ dirty-only, atomic | ❌ manual save |
| Progress / "annotated" list | ✅ counter, filters, jump to next unannotated (`N`) | ❌ |
| Labels remembered across images/folders | ✅ per-folder label set, number-key switching | ✅ |
| Lossless JSON round-trip | ✅ preserves `version`, `flags`, `imageData`, groups, descriptions, shape flags | ⚠ rewrites |
| Edit description / group / flags in-app | ✅ Shape Properties (`Ctrl+E`), multi-selection | ✅ |
| Brightness & contrast for hard images | ✅ `]` `[` and `}` `{` | ✅ |
| Broken/invalid JSON reporting | ✅ inline marker + validation command | ⚠ |
| AI defect suggestions (trained Mask R-CNN) | ✅ optional, external checkpoint + Ctrl+I | ❌ |
| Per-class AI thresholds + batch folder scan | ✅ persisted, cancellable, cached | ❌ |
| Dataset validation CLI | ✅ `--validate` (+ in-app dialog) | ❌ |
| COCO / YOLO detect / YOLO-seg export built in | ✅ `--export` or File menu | ❌ (separate scripts) |
| Folder of 652 images walked | ~4.6 s end-to-end (≈7 ms/image) | slower startup and paging |

LabelDrag deliberately does **not** try to do everything labelme does (no
video, no masks). It aims to be the fastest, safest tool for box/polygon
labeling of a folder of images — with an optional AI Check that runs a
trained Mask R-CNN checkpoint when one is available.

---

## Features

**Drawing**
- Drag on empty space → axis-aligned rectangle stored as a 4-point polygon
  (`shape_type: "polygon"`, the same thing labelme writes).
- Polygon tool (`P`): click empty space to place points; click the first point,
  double-click or press Enter to finish; Esc cancels; Backspace removes the last
  point. Clicking an existing shape selects it (drag to move) instead of
  starting a new polygon; hold **Shift** to draw a vertex on top of a shape.
- Resize a rectangle by dragging its corner or edge-midpoint handles.
- Reshape any polygon by dragging its vertex handles; Alt+click a vertex to
  delete it.
- Move shapes by dragging them; multi-select from the list; copy/cut/paste/
  duplicate with the usual shortcuts.
- **Shape Properties** (`Ctrl+E`): edit `description`, `group_id` and `flags`
  (key=value lines or a JSON object) for the selection, including several
  shapes at once; edited shapes are marked `✎` / `⚑` / `#group` in the list.
- Per-label collapsed colours: one canonical colour per label for the session,
  so `SCRATCH`, `STAIN` and `ERASED` remain visually distinct everywhere.

**AI Check (optional)**
- **AI → Set AI Model (.pth)…** points at a trained Detectron2 Mask R-CNN
  checkpoint; **Set AI Python Interpreter…** points at a Python environment
  with `torch` + `detectron2`. LabelDrag itself stays PyQt6-only — inference
  runs in that environment as a subprocess (`ai_infer.py`).
- `Ctrl+I` (or the sidebar button) scans the current image and adds the
  predicted `ERASED` / `SCRATCH` / `STAIN` instances as selected annotations,
  each with `flags: {"ai": true, "score": ...}` and a description.
- One undo step removes them; re-running replaces the previous AI suggestions
  on that image instead of stacking duplicates.
- Threshold via **AI → Detection Threshold…** (default 0.50); a clean scan
  reports that the image looks OK.
- **AI → Per-class Thresholds…** sets one confidence floor per class
  (`ERASED`, `SCRATCH`, `STAIN`, …). Changes apply **live**: the app re-filters
  the current image's cached candidates immediately, without re-running the
  model. The backend itself runs at a fixed low floor (0.05) and each
  prediction is checked against its own class floor.
- **AI → AI Check Folder…** (`Ctrl+Shift+I`) scans the whole open folder
  image-by-image in a worker thread (Cancel stops the current process), keeps
  only `ai`-flagged suggestions, and saves each result atomically. Results are
  cached per image + model + settings, so a re-scan skips unchanged images.
- Dependency-free fallback: **AI → Use OK Sample Folder…** learns a per-pixel
  model from known-good images (best when every frame is the same product at
  the same framing).

**Batch workflow**
- Folder mode with natural sort (`img2` before `img10`), Prev/Next buttons,
  ←/→ and PgUp/PgDn.
- Image list with search, filters (All / Not annotated / Annotated) and a
  `done / total` counter.
- `N` jumps to the next unannotated image, `Shift+N` to the previous one.
- The label box starts empty; labels are learned from typed input, annotations
  and JSON, and shown automatically when selecting shapes or paging.
- `1`–`9` select the Nth label — hands stay on the keyboard.
- A folder's `labels.txt` (one label per line) preloads the label set; new
  labels are appended only if that file already exists.

**Safety**
- Auto-save on navigate: leaving a modified image writes its sibling JSON
  automatically (status bar confirms). Toggle in **View → Auto-save on Navigate**.
- Dirty marker `●` in the position label; unsaved images are never silently lost.
- Atomic writes (temp file + rename) so an interrupted save cannot truncate
  existing annotations.
- Lossless saves: the original JSON is used as the base, so `version`, top-level
  `flags`, embedded base64 `imageData`, `group_id`, `description`, per-shape
  `flags` and `mask` survive. Only `shapes`, `imageWidth`, `imageHeight` are
  rewritten.
- Malformed sibling JSON never crashes the app: the image is marked `⚠`, the
  error is shown in the status bar, and saving repairs the file.
- A corrupt/unreadable image is reported without leaving a stale image on
  screen; a failed auto-save (read-only folder) keeps edits in memory and never
  traps navigation, while closing still warns before discarding unsaved work.
- Per-image undo/redo (200 steps), including shape creation, moves, resizes,
  vertex edits, relabels, property edits and pasted shapes.

**Viewing**
- Fit-to-view by default; **scroll / two-finger swipe pans** the image
  (Shift+wheel pans horizontally), **pinch** zooms at the cursor; the sidebar
  shows the live zoom % with `−` / `+` / `Fit` (Ctrl+wheel also zooms);
  Ctrl+= / Ctrl+- / Ctrl+0; double-click resets.
- Pan with middle-drag or Space+drag; zoom range 0.25×–8×.
- Crosshair cursor for point-accurate placement.
- `H` hides annotations to inspect the image underneath; `]` / `[` brighten or
  darken a dark/bright frame (`\` resets); `}` / `{` raise or lower contrast
  (`Ctrl+\` resets). All display-only; contrast is lazily cached, so the
  default (no contrast) repaint path is unchanged.
- Optional **Lock Zoom Across Images** keeps the viewport while paging through
  frames of identical size.
- Window geometry and preferences are remembered between sessions.

---

## Install

Only external dependency: **PyQt6**.

```bash
pip3 install -r requirements.txt
```

On Linux/X11, Qt's `xcb` platform plugin also needs `libxcb-cursor0`:

```bash
sudo apt install libxcb-cursor0
```

(Without it, Qt aborts at startup; the error mentions `xcb`.)

## AI Check (optional)

The AI button runs a trained Detectron2 Mask R-CNN checkpoint in a **separate
Python environment** — the app itself still only needs PyQt6. On this checkout
the interpreter and checkpoint are auto-detected when they live in the sibling
`AI` folder (`../AI/.venv/bin/python`,
`../AI/E3FA/output/**/model_best.pth`), so the button usually works as-is.

To point it somewhere else:

1. **AI → Set AI Model (.pth)…** — pick e.g.
   `.../output/e3fa_b9_trainval_clean_v3b/model_best.pth`. A sibling
   `config.yaml` is picked up automatically.
2. **AI → Set AI Python Interpreter…** — pick the environment that has
   `torch` + `detectron2`. CUDA is used automatically when available, CPU
   otherwise.
3. Open an image and press **Ctrl+I** (or click **AI Check**).

Default classes are `ERASED,SCRATCH,STAIN` (the order used by the E3FA
checkpoints); change the global confidence floor with **AI → Detection
Threshold…**, or set a floor per class with **AI → Per-class Thresholds…**
(persisted across sessions). **AI → AI Check Folder…** (`Ctrl+Shift+I`) scans
every image in the open folder, writing only `ai`-flagged shapes and saving each
result atomically; unchanged images are skipped on a re-scan. The backend is
`ai_infer.py` (one image in, one JSON object out), so a different model can be
wired in by writing a matching script.

## Run

```bash
python3 main.py                     # empty window
python3 main.py path/to/image.jpg   # open one image
python3 main.py path/to/folder      # open a folder
```

## Validate a dataset

Check a folder before training or hand-off:

```bash
python3 main.py --validate /path/to/dataset
```

It reports unreadable images, invalid JSON, empty labels, shapes without points,
malformed points, out-of-bounds points, duplicate shapes, nearly zero-area
polygons, self-intersecting polygons, orphan JSON files and declared-vs-actual
image dimensions. Exit code is non-zero when there are errors. The same check is
available in-app via **File → Validate Folder…**.

## Export for training

LabelDrag converts a labeled folder straight to the two common training
formats — no extra scripts (labelme requires `labelme2coco` / converters):

```bash
# COCO instance segmentation (polygons + bboxes + areas + categories)
python3 main.py --export coco /path/to/dataset out/coco.json

# YOLO detection: classes.txt + one <stem>.txt per image (cx cy w h, normalized)
python3 main.py --export yolo /path/to/dataset out/yolo/

# YOLO segmentation: classes.txt + one <stem>.txt per image (class x1 y1 x2 y2 …)
python3 main.py --export yolo-seg /path/to/dataset out/yolo_seg/
```

Unannotated images are still included (COCO entry with no annotations, YOLO
empty label file), so they count as negatives. The same actions are in
**File → Export COCO JSON…** / **Export YOLO Labels…** / **Export YOLO
Segmentation…** while a folder is open.
Export is read-only: your dataset files are never modified.

---

## Keyboard shortcuts

| Keys | Action |
|---|---|
| `Ctrl+O` / `Ctrl+Shift+O` | Open image / folder |
| File → Reopen Last Folder | Reopen the most recent folder |
| `Ctrl+I` / `Ctrl+Shift+I` | AI Check (current image) / AI Check Folder (batch) |
| `←` `→`, `PgUp` `PgDn` | Previous / next image |
| `N` / `Shift+N` | Next / previous unannotated image |
| `Ctrl+S` | Save annotations now |
| `1`–`9` | Pick the Nth label |
| `R` / `P` | Rectangle / polygon tool |
| Drag on empty canvas | Create rectangle |
| Click (polygon tool) | Add polygon vertex |
| Enter / double-click / click first point | Finish polygon |
| Esc | Cancel polygon draft / clear selection |
| Backspace | Remove last polygon point (while drawing) |
| Drag a handle | Resize rectangle / move polygon vertex |
| Alt+click a vertex | Delete that vertex |
| `Ctrl+Z` / `Ctrl+Y` / `Ctrl+Shift+Z` | Undo / redo |
| `Ctrl+C` / `Ctrl+X` / `Ctrl+V` / `Ctrl+D` | Copy / cut / paste / duplicate |
| `Delete` | Delete selection |
| `Ctrl+E` | Edit shape description / group id / flags |
| `Ctrl+A` | Select all |
| `Ctrl+Tab` / `Ctrl+Shift+Tab` | Cycle selection |
| `Ctrl+=` / `Ctrl+-` / `Ctrl+0` | Zoom in / out / fit |
| `F` | Zoom to the selected annotation |
| Mouse wheel / two-finger scroll | Pan the image (Shift+wheel = horizontal) |
| Trackpad pinch / `Ctrl+wheel` | Zoom at the cursor (sidebar `− % + Fit`) |
| Middle-drag or `Space`+drag | Pan |
| `H` | Hide / show annotations |
| `]` / `[` / `\` | Brighten / darken / reset image exposure |
| `}` / `{` / `Ctrl+\` | Raise / lower / reset contrast |

In-progress text editing in the label box is never interrupted by shortcuts.

---

## JSON format

LabelDrag writes LabelMe-compatible JSON next to the image (`<image-stem>.json`):

```json
{
  "version": "5.2.1",
  "flags": {},
  "shapes": [
    {
      "label": "SCRATCH",
      "points": [[328.25, 774.15], [333.54, 773.77], [335.05, 1026.98]],
      "group_id": null,
      "description": "",
      "shape_type": "polygon",
      "flags": {},
      "mask": null
    }
  ],
  "imagePath": "revb3_100.jpg",
  "imageData": null,
  "imageHeight": 1060,
  "imageWidth": 845
}
```

Points are in **image pixel coordinates**, rounded to 2 decimals. If the source
JSON embedded the image (`imageData`), it is preserved on save; otherwise
`imageData` stays `null` and the external image file is referenced by name.

---

## Tests

The suite is headless (offscreen Qt), needs no pytest, and writes only to a
temp directory:

```bash
QT_QPA_PLATFORM=offscreen python3 tests/test_app.py
```

Covered: rectangle and polygon creation, handle resize, vertex editing,
undo/redo, clipboard, labels/colours, auto-save and dirty tracking, lossless
round-trip, progress/filter/search, broken JSON, zoom/pan/pinch, validation,
and folder navigation.

Real-dataset integration test (read-only against the source folder; all writes
in a temp copy):

```bash
QT_QPA_PLATFORM=offscreen python3 tests/test_realdata.py
# or point it at your own folder:
LABELDRAG_DATA=/path/to/dataset QT_QPA_PLATFORM=offscreen python3 tests/test_realdata.py
```

It walks every image, compares the loaded shapes against an independent JSON
parse, times loading, and verifies the source directory is untouched.

---

## Project layout

| File | Role |
|---|---|
| `main.py` | `QMainWindow`: menus, shortcuts, image list, undo/redo, auto-save, save/load, validation CLI |
| `canvas.py` | `ImageCanvas`: image display, rectangle/polygon tools, selection/move/resize, zoom/pan |
| `annotation.py` | `Annotation` dataclass and LabelMe shape export |
| `tests/` | Headless regression + real-dataset integration tests |
| `assets/labeldrag.svg` | Window icon |

## Contributing & release workflow

- [`CONTRIBUTING.md`](CONTRIBUTING.md) — setup lokal, tes wajib, aturan PR.
- [`GIT_WORKFLOW.md`](GIT_WORKFLOW.md) — alur branch/PR/review/CI, branch
  protection, semantic versioning, rilis dari tag, dan hotfix.
- [`CHANGELOG.md`](CHANGELOG.md) — riwayat rilis.

Rilis dibuat otomatis saat tag `v*` di-push; workflow menjalankan tes, memeriksa
tag terhadap `APP_VERSION`, lalu menerbitkan GitHub Release dari `CHANGELOG.md`.

## License

MIT — see [LICENSE](LICENSE).
