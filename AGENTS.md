# AGENTS.md

## Repo at a glance

`LabelDrag` is a focused, keyboard-first image annotation app (LabelMe-compatible) built on **PyQt6**. Draw a rectangle by dragging (stored as a 4-point polygon) or draw a polygon by clicking points; annotations save as LabelMe JSON. It is designed as a faster/safer batch tool than labelme: auto-save on navigate, lossless JSON merge, progress tracking, and validation.

## How to run

```
python3 main.py [image-or-folder]
python3 main.py --validate <folder>
python3 main.py --export coco <folder> <out.json>
python3 main.py --export yolo <folder> <outdir>
python3 main.py --export yolo-seg <folder> <outdir>
python3 main.py --version
```

- Optional CLI arg opens that image/folder on launch (`_open_image(path)` / `_open_folder(path)` accept an explicit path, skipping dialogs). `--validate` runs `validate_folder()` headless and exits non-zero on errors; the same check is in File → Validate Folder… (`_validate_folder_ui`). `--export coco|yolo|yolo-seg` runs `export_coco`/`export_yolo`/`export_yolo_seg` headless (same functions as the File menu); all are read-only against the dataset. CLI modes force `QT_QPA_PLATFORM=offscreen` so they work without X.
- Only external dependency: **PyQt6** (`requirements.txt`). Qt loads images natively (png/jpg/bmp/webp/tiff verified on this system; there is no GIF plugin here, so `.gif` is not offered).
- AI Check is optional and external: `ai_infer.py` runs a Detectron2 checkpoint in a *separate* Python environment (default `../AI/.venv/bin/python` when it exists). The app itself never imports torch/detectron2.
- This system's X11 session lacks `libxcb-cursor0`, which Qt's xcb platform plugin needs — without it `QApplication` aborts on startup. Proper fix: `sudo apt install libxcb-cursor0`. (Workaround used for the currently running instance: extract the `.deb` locally and launch with `LD_LIBRARY_PATH` pointing at it.)
- Headless test flag: `QT_QPA_PLATFORM=offscreen`.
- No build step, no dev server. It is a single-window desktop app.

## Files & entrypoints

| File | Role |
|------|------|
| `main.py` | Application entrypoint (`QMainWindow`): menus, shortcuts, image list panel, undo/redo, auto-save/dirty tracking, lossless save/load, validation + COCO/YOLO/YOLO-seg export CLI, labels.txt. Run this. |
| `canvas.py` | `ImageCanvas` widget: fit-to-view display, rectangle + polygon tools, click-select/drag-move, resize/vertex handles, zoom/pan/pinch, per-label colours, painting. |
| `annotation.py` | `Annotation` dataclass (`label`, `points`, `group_id`, `description`, `flags`, `mask`, UI-only `color`) + `to_labelme_shape()`. Framework-independent. |
| `ai_infer.py` | External inference backend for **AI Check**: loads a Detectron2 Mask R-CNN checkpoint, converts predicted masks to simplified polygons, prints one JSON object. Run by the configured AI Python, not by the app. |
| `ai_model.py` | Dependency-free fallback: per-pixel OK-sample anomaly model (means/std over aligned grayscale grids). |
| `tests/test_app.py` | Headless regression suite (73 checks, no pytest) covering all features. |
| `tests/test_realdata.py` | Real-dataset integration test (read-only source; writes only in a temp copy). |
| `assets/labeldrag.svg` | Window/taskbar icon. |
| `requirements.txt` | `PyQt6>=6.4.0` |

## Drawing model

**Rectangle tool (default):** drag on empty space → axis-aligned rectangle → 4-point polygon clockwise from top-left, i.e. `[[left, top], [right, top], [right, bottom], [left, bottom]]` (via `ImageCanvas.rect_to_polygon()`). Stored as LabelMe `shape_type: "polygon"` — you do **not** place 4 points manually.

**Polygon tool (`P`):** click to place vertices; finish by clicking the first point, double-clicking, or Enter. Esc cancels the draft; Backspace removes the last vertex. In-progress draft is painted by the canvas (`_poly_active`/`_poly_points`/`_poly_cursor`) and is cancelled on tool switch or image load. `ImageCanvas.tool` is `"rectangle"` or `"polygon"`. With the polygon tool active but no draft, a click on an existing shape selects/drags it (Shift+click forces a vertex on top of a shape); mid-draft every click places a vertex.

**Editing:** click a shape to select, drag inside to move (clamped, one undo step). Axis-aligned 4-point polygons get 8 handles (corners + edge midpoints, `_handles_for`/`_is_axis_rect`); arbitrary polygons get one handle per vertex. Dragging a handle resizes/reshapes (`_resize_apply`); Alt+click a vertex deletes it (only while >3 points). `_MIN_DRAG = 5` image px filters noise.

**Zoom/pan:** wheel/two-finger scroll pans (`pan_by`, Shift+wheel horizontal) and native `PanNativeGesture` pans too; pinch (`QNativeGestureEvent` zoom, `scale *= 1 + value`, or `QPinchGesture` cumulative `totalScaleFactor`) and Ctrl+wheel zoom, anchored at the cursor, 0.25×–8× of fit; double-click resets to fit (except while drawing a polygon). `zoom_changed` keeps the sidebar percentage (`−` / `%` / `+` / `Fit`) in sync. Middle-drag or Space+left-drag pans. Mouse coordinates are always converted widget↔image; points are stored in image pixels. Cursor is a crosshair; `_restore_cursor()` must be used after hand/pan cursors (not `unsetCursor`, which reverts to an arrow).

**View-only aids (never saved):** `_annotations_visible`/`toggle_annotations_visible()` (`H`), `_brightness` in [-1,1] (`]`/`[`, `\` resets) painted as an overlay (`_paint_brightness`, Plus composition to lighten / translucent black to darken), and `_contrast` gain in [0.2,5.0] (`}`/`{`, `Ctrl+\` resets). Contrast is a cached per-pixel LUT (`_apply_contrast`) built only when gain != 1.0, keyed by `(id, cacheKey, gain)` and invalidated in `_update_scaled_pixmap`; with the default gain the repaint path pays nothing. A failed `load_image` clears the canvas (`_pixmap=None`, `_image_size=(0,0)`, annotations cleared) so a stale image is never shown under a new filename.

## Save / load format

`MainWindow._write_annotations_json` does a **lossless merge**: it starts from the image's original parsed sibling JSON (if any) and replaces only `shapes`, `imageWidth`, `imageHeight`. Everything else is preserved — `version`, top-level `flags`, embedded base64 `imageData`, and per-shape `group_id`, `description`, `flags`, `mask`. If no original exists, a fresh LabelMe skeleton is written. `imageData` is `null` when the image is external (no embedding). Points are in **image** coordinates rounded to 2 decimals.

```json
{
  "version": "4.5.6",
  "flags": {},
  "shapes": [ { "label", "points", "shape_type", "group_id", "description", "flags", "mask" } ],
  "imagePath": "<filename>",
  "imageData": null,
  "imageHeight": <int>,
  "imageWidth": <int>
}
```

Writes are **atomic** (temp file + `os.replace`), so auto-save on every navigation cannot truncate an existing file. `_load_sibling_annotations` auto-loads `<image-stem>.json`; malformed JSON is recorded in `_json_errors`, shown as `⚠` in the list and in the status bar, and a later save repairs the file. `_known_empty` tracks JSON files that exist but have zero shapes (not counted as annotated).

**Dirty tracking:** `_annotation_signature` (label, shape_type, rounded points, group_id, description, flags, mask) is compared to the per-image on-disk signature (`_saved_sig`). `_is_dirty()` drives the `●` prefix and auto-save. **Auto-save on navigate is ON by default** (`_auto_save`); when disabled, navigating a dirty image prompts (`_prepare_to_leave`). Toggle via View menu; persisted in QSettings. If auto-save fails (read-only folder), navigation continues with edits kept in memory (`_prepare_to_leave` returns True), but `_prepare_to_leave(for_close=True)` returns False so closing cannot silently discard unsaved work.

## Keyboard shortcuts

Handled in `MainWindow.keyPressEvent`; the focused widget gets events first, and while typing in the label box (`_is_typing`, focus on a `QLineEdit`) shortcuts pass through — never steal text-editing keys. Bindings are attached via bound methods (not lambdas — Qt drops lambda slots after GC).

| Keys | Action |
|------|--------|
| Ctrl+Z / Ctrl+Y, Ctrl+Shift+Z | Undo / redo. Per-image snapshot history in `MainWindow._history`; canvas mutations record via `before_change`, MainWindow mutations record directly — one snapshot per action. |
| Ctrl+C / Ctrl+X / Ctrl+V / Ctrl+D | Copy / cut / paste / duplicate selected annotation(s) (multi-select). Copy also writes LabelMe JSON to the system clipboard; paste accepts external LabelMe JSON. Paste offsets +12 px, clamped. |
| Ctrl+S | Quick-save sibling `<stem>.json` (no dialog). File → Save As… is the dialog version. |
| Ctrl+O / Ctrl+Shift+O | Open image / open folder. |
| Delete / BackSpace | Delete selected. Esc clears selection (or cancels polygon draft). Ctrl+A selects all. Ctrl+Tab / Ctrl+Shift+Tab cycle selection; plain Tab cycles only when the canvas has focus. |
| ←/→, PgUp/PgDn | Previous / next image. |
| N / Shift+N | Next / previous unannotated image. |
| 1–9 | Pick the Nth label in the combo (no 9th label → ignored). |
| R / P | Rectangle / polygon tool. |
| Ctrl+E | Edit description / group_id / flags of the selected shape(s). |
| Ctrl+I | AI Check: run the configured model on the current image and add its predictions as annotations (one undo step). Ctrl+Shift+I = AI Check Folder (batch). |
| F | Zoom/pan to the selected annotation(s). |
| H | Hide / show annotations (view only). |
| ] / [ / \\ | Brighten / darken / reset exposure (view only). |
| } / { / Ctrl+\\ | Raise / lower / reset contrast (view only). |
| Enter / double-click / click first point | Finish polygon. Backspace removes last vertex. |
| Ctrl+= / Ctrl+- / Ctrl+0 | Zoom in / out / reset to fit (View menu, pinch, Ctrl+wheel, sidebar `− % + Fit`). Loading a new image resets to fit unless **Lock Zoom Across Images** is on. |
| Wheel / two-finger scroll | Pan the image; Shift+wheel pans horizontally. |
| Ctrl+Q | Quit. |

## Folder / batch workflow

`_open_folder` lists top-level images only, natural-sorted (`img2` before `img10`). A left panel (`_image_list`) shows every image with search (`_search_edit`), filter (All / Not annotated / Annotated), a `✔` prefix for annotated rows and a `⚠` for broken JSON; `_progress_label` shows `n / total annotated`. `_has_annotations` uses live state for the current/visited image, `_known_empty`, else sibling-JSON presence. Per-image annotations persist in memory (`_annotations_by_image`) across navigation. Opening a single image exits folder mode. `_reset_label_set` clears the combo when a new folder opens so datasets don't leak labels into each other; a folder's `labels.txt` (one per line) is preloaded and new labels are appended **only if the file already exists** (never auto-created). Sibling JSON auto-loads and Save defaults to that filename.

## AI Check (optional)

- Backend A (preferred): a trained Detectron2 Mask R-CNN checkpoint run by an **external** interpreter. `_ai_defaults()` auto-detects `../AI/.venv/bin/python` and `../AI/E3FA/output/**/model_best.pth` (newest) so it works out of the box on this machine; settings (`ai_python`, `ai_model_path`, `ai_config`, `ai_score`, `ai_classes`, `ai_device`, `ai_thresholds`) are QSettings keys.
- `ai_infer.py` is the only torch/detectron2 consumer: one image in, one JSON object out (`ok`, `width`, `height`, `device`, `instances[{label, score, box, points}]`). `_mask_polygon` converts the predicted mask contour to a simplified polygon (falls back to the box). The app runs it with `Popen` inside `_AIWorker` (a `QThread`) and parses the last JSON line — it never imports torch. `_run_ai_command` pumps events while the worker runs, so the window stays responsive and Cancel kills the child; a `QProgressDialog.canceled` connection must be disconnected before `close()` (closing emits `canceled`, which would otherwise look like a user cancel).
- **Per-class thresholds**: `_ai_thresholds` (label → floor) is a JSON QSettings blob; `_ai_threshold_for(label)` falls back to `_ai_score`. The backend always runs at `_AI_BACKEND_FLOOR` (0.05) and `_clean_ai_instances` applies each class's floor client-side, so the dialog (**AI → Per-class Thresholds…**, `_ai_per_class_thresholds`) can set `ERASED 0.9` while `SCRATCH` stays low. On accept, `_reapply_ai_thresholds_live` re-filters the cached raw candidates for the current image (one undo step, no re-inference); lowering a floor on an unscanned image needs an AI Check. `_ai_cache_key` deliberately excludes thresholds.
- `_apply_ai_instances` inserts ordinary `Annotation`s (label = predicted class, `flags={"ai": true, "score": ...}`) in **one undo step**, selects them, and **replaces** previous `ai`-flagged shapes on that image instead of stacking. A clean scan removes stale AI shapes. Manual/loaded shapes are never touched. `_ai_apply_to_path` does the same for a sibling image and writes its JSON atomically via `_write_annotations_to`.
- AI-flagged shapes are painted distinctly: `ImageCanvas.ai_color_for_label()` assigns colours from the separate, bright `_AI_PALETTE` (never the manual `_PALETTE`) and `_draw_annotation` draws them with a dashed pen. The choice is derived from `flags.ai` at paint time via `shape_color()`, so it survives reload without changing `Annotation.color` or the JSON format.
- **AI Check Folder** (`Ctrl+Shift+I`, `_ai_check_folder`): iterates `_image_files`, reusing `_ai_cache` keyed by image+mtime+model+classes+device+config (thresholds excluded); each result replaces only `ai` shapes and is saved next to the image. Cancel stops the child and the loop. Only available with a checkpoint (not the OK-sample fallback).
- Backend B (fallback, dependency-free): `ai_model.py` per-pixel OK-sample mean/std model (`AI → Use OK Sample Folder…`), useful only when every OK frame is the same product/framing; on the shipped E3FA folders it over-fires because OK and NG are different products/lots.
- Models/checkpoints are not bundled; `main.py` only wires paths. Tests mock `subprocess.Popen` (not `run`) and the OK-sample path, so the suite stays offline and synchronous (the worker is awaited by the event-pump loop).

## Performance (don't regress)

- The canvas keeps the original `QPixmap` and a fit-to-view scaled copy (`_update_scaled_pixmap`, smooth transformation) rebuilt only when display size changes — drawing the original-size pixmap while annotations use `_scale` misaligns them.
- Window resize is debounced 90 ms with a single-shot `QTimer`; decoded pixmaps are cached (max 4 entries, ≤16 MP, keyed by path+mtime+size) so folder revisits skip re-decoding.
- During drags only the affected region repaints: the rubber-band rect or the moved shape's bounding box (`update(rect)`), not the whole canvas. `WA_OpaquePaintEvent`; label font/pens cached.
- Verified on the 652-image real dataset: folder list open ≈30 ms, full pass ≈4.6 s (~7 ms/image average load).

## Verified commands

- Syntax: `python3 -m py_compile main.py canvas.py annotation.py tests/test_app.py`
- Version/tag guard: `python3 scripts/check_version.py vX.Y.Z` (fails unless it equals `APP_VERSION`; release workflow runs it)
- Release notes: `python3 scripts/release_notes.py vX.Y.Z` (extracts that section from `CHANGELOG.md`)
- Regression suite: `QT_QPA_PLATFORM=offscreen python3 tests/test_app.py` (expects `73/73 passed`)
- Real dataset: `QT_QPA_PLATFORM=offscreen python3 tests/test_realdata.py` (skips if dataset absent; override with `LABELDRAG_DATA=/path`)
- Headless export: `python3 main.py --export coco <folder> <out.json>`, `python3 main.py --export yolo <folder> <outdir>`, `python3 main.py --export yolo-seg <folder> <outdir>`
- Launch: `python3 main.py [path]`
- Install deps: `pip3 install -r requirements.txt` (PyQt6 6.12.1 installed here)

## Notes

- The label combo **starts empty** (placeholder only, no default `"object"`). Labels auto-register when typed-and-committed (`editingFinished` → `_commit_typed_label`), used to create an annotation, applied via Set Label, or loaded from JSON (`_register_label`/`_sync_labels_from_annotations`). The box auto-shows the selected shape's label and, on navigation, the last-used label if present on that image else its first label (or `_last_label` when the image has none). Drawing with an empty box reuses `_last_label`, else `"unlabeled"`. All auto-showing respects the typing guard.
- `color` on `Annotation` is UI-only and **canonical per label**: `ImageCanvas.color_for_label()` uses a 20-colour palette in first-appearance order then golden-angle HSL hues — same label always same colour. Relabeling applies the new label's colour to every shape with it; loaded/pasted shapes get canonical colours. LabelMe JSON has no color field, so it is not exported. Shapes with `flags.ai` are painted from the separate `_AI_PALETTE` with a dashed outline via `ImageCanvas.shape_color()`, so `Annotation.color` is not used for AI shapes. Shape labels are drawn on a chip filled with the shape colour (`shape_color()`) and the text colour is picked by `text_color_for()` from the WCAG contrast ratio between `#000000` and `#ffffff` (always ≥4.58:1), so labels stay readable on bright and dark images alike.
- `ImageCanvas` signals: `annotation_created` (refresh list), `selection_changed` (sync listbox, signals blocked during rebuild), `before_change` (undo snapshot), `changed` (dirty UI), `cycle_requested` (Tab handling).
- QSettings org/app are both `LabelDrag` (window geometry, auto-save, lock-zoom, dark mode, last folder, AI settings). `APP_VERSION = "1.6.1"`.
- Release flow: bump `APP_VERSION`, add a `## [x.y.z]` section to `CHANGELOG.md`, merge, then push an annotated tag `vX.Y.Z`. `.github/workflows/release.yml` re-runs CI, checks tag == `APP_VERSION`, and creates the release from the changelog. Published tags/releases are immutable — never move one; ship the next patch tag instead.
- Qt gotcha: `QPushButton.clicked` and `QAction.triggered` pass a `checked: bool`. Slots with an optional first parameter (e.g. `_open_image(path=None)`, `_open_folder(folder=None)`) would receive `False` and must ignore non-`str`/`PathLike` values — otherwise the button silently does nothing. `tests/test_app.py::t_open_buttons_and_menu` clicks the real buttons to guard this.
- Shape metadata is edited via `ShapePropertiesDialog` (`Ctrl+E` / sidebar button). `_text_to_flags`/`_flags_to_text` parse/emit `key=value` lines (bool/int/float/string) or a JSON object; malformed input reopens the dialog rather than losing edits. Applying properties to a multi-selection records exactly one undo step and does not touch geometry/colours; list rows gain `✎`/`⚑`/`#id` markers.

## Rules for this file

Keep every line answering: "Would an agent likely miss this without help?" No generic Python/Qt advice, no tutorials, no speculative claims. If you can't verify it from an executable source, leave it out.
