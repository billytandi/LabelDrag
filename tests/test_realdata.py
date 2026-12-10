"""Real-dataset integration test (read-only against the source folder).

Run with:
    QT_QPA_PLATFORM=offscreen python3 tests/test_realdata.py

Override the dataset location with LABELDRAG_DATA=/path/to/folder.
Skipped automatically when the dataset is not present.  All writes happen
in a temp copy; the source directory is snapshotted before and after.
"""

import json, os, sys, tempfile, time
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from PyQt6.QtCore import Qt, QEvent, QPointF
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication

import main as main_mod

DATA = Path(os.environ.get(
    "LABELDRAG_DATA", "/home/billy/Documents/AI/E3FA/E3FA_DATA_BATCH1"
))
if not DATA.is_dir():
    print(f"SKIP: dataset not found: {DATA}")
    raise SystemExit(0)

app = QApplication(sys.argv)
win = main_mod.MainWindow()
win.show(); app.processEvents()
win._auto_save = True
win._lock_zoom = False
cv = win._canvas

def snapshot(d):
    return {str(p.relative_to(d)): (p.stat().st_size, p.stat().st_mtime_ns)
            for p in d.rglob("*") if p.is_file()}

before = snapshot(DATA)
t0 = time.perf_counter()
with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory", return_value=str(DATA)):
    win._open_folder()
app.processEvents()
open_ms = (time.perf_counter() - t0) * 1000
print(f"folder open (list 652): {open_ms:.1f} ms, position={win._position_label.text()!r}")
assert len(win._image_files) == 652, len(win._image_files)
names = [p.name for p in win._image_files]
assert names[:4] == sorted(names[:4], key=lambda s: [int(x) if x.isdigit() else x.casefold() for x in __import__('re').split(r'(\d+)', s)]), names[:4]

mismatches = []
labels_seen = set()
load_times = []
t_all = time.perf_counter()
for i in range(len(win._image_files)):
    path = win._image_files[i]
    t1 = time.perf_counter()
    ok = win._load_current(i)
    app.processEvents()
    load_times.append((time.perf_counter() - t1) * 1000)
    assert ok, path
    jf = path.with_suffix(".json")
    if jf.exists():
        exp = [(s["label"], len(s["points"])) for s in json.loads(jf.read_text(encoding="utf-8"))["shapes"]]
    else:
        exp = []
    got = [(a.label, len(a.points)) for a in cv.annotations]
    if got != exp:
        mismatches.append((path.name, exp[:3], got[:3], len(exp), len(got)))
    labels_seen.update(a.label for a in cv.annotations)
    if i % 150 == 0:
        print(f"  ...{i}/652 pos={win._position_label.text()!r} anns={len(cv.annotations)}", flush=True)
total_s = time.perf_counter() - t_all
load_times_sorted = sorted(load_times)
print(f"full pass: {total_s:.1f}s for 652 images | load avg={sum(load_times)/len(load_times):.1f}ms "
      f"p50={load_times_sorted[len(load_times)//2]:.1f}ms max={load_times_sorted[-1]:.1f}ms")
print(f"mismatches: {len(mismatches)}")
for m in mismatches[:5]: print("  MISMATCH", m)
assert not mismatches
assert labels_seen == {"ERASED", "STAIN", "SCRATCH"}, labels_seen
combo_items = [win._label_combo.itemText(i) for i in range(win._label_combo.count())]
print(f"combo items after pass: {combo_items}, current={win._label_combo.currentText()!r}")
assert {"ERASED", "STAIN", "SCRATCH"} <= set(combo_items)
cols = {lab: cv.color_for_label(lab) for lab in labels_seen}
assert len(set(cols.values())) == 3, cols
print("label colours:", cols)
print(f"last image: pos={win._position_label.text()!r} size={cv.image_size}")

# zoom/pinch/pan on a real annotated image (revb3_100.jpg has shapes)
idx100 = names.index("revb3_100.jpg")
win._load_current(idx100); app.processEvents()
n100 = len(cv.annotations)
assert n100 == 2, n100  # revb3_100.json: 2 shapes (file is large due to embedded imageData)
cx, cy = cv.image_to_widget(400, 500)
t1 = time.perf_counter()
cv.zoom_by(3.0, (cx, cy)); app.processEvents()
print(f"zoom 3x on real image: {(time.perf_counter()-t1)*1000:.1f}ms zoom={cv.zoom_factor} scaled={cv._scaled_pixmap.width()}x{cv._scaled_pixmap.height()}")
bx, by = cv.image_to_widget(400, 500)
assert abs(bx-cx) < 1.0 and abs(by-cy) < 1.0
cv.reset_zoom(); app.processEvents()
assert cv.zoom_factor == 1.0

# save workflow on a COPY (real dir must stay untouched)
copy_dir = Path(tempfile.mkdtemp(prefix="labeldrag_realcopy_"))
for name in ["revb3_100.jpg", "revb3_100.json", "revb3_103.jpg"]:
    (copy_dir / name).write_bytes((DATA / name).read_bytes())
with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory", return_value=str(copy_dir)):
    win._open_folder()
app.processEvents()
assert [p.name for p in win._image_files] == ["revb3_100.jpg", "revb3_103.jpg"]
assert len(cv.annotations) == n100  # sibling auto-loaded in copy
win._label_combo.setCurrentText("STAIN"); app.processEvents()
def drag_rect(x1, y1, x2, y2):
    def ev(kind, ix, iy):
        x, y = cv.image_to_widget(ix, iy); p = QPointF(x, y)
        typ = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove,
               "release": QEvent.Type.MouseButtonRelease}[kind]
        btn = Qt.MouseButton.LeftButton
        return QMouseEvent(typ, p, p, btn, btn if kind != "release" else Qt.MouseButton.NoButton,
                           Qt.KeyboardModifier.NoModifier)
    cv.mousePressEvent(ev("press", x1, y1)); cv.mouseMoveEvent(ev("move", (x1+x2)/2, (y1+y2)/2))
    cv.mouseReleaseEvent(ev("release", x2, y2)); app.processEvents()
drag_rect(100, 100, 200, 180)  # empty-ish top area; even if it overlaps, it must create or move
n_after = len(cv.annotations)
print(f"after drag on copy: annotations {n100} -> {n_after}")
win.keyPressEvent(__import__('PyQt6.QtGui', fromlist=['QKeyEvent']).QKeyEvent(
    QEvent.Type.KeyPress, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier))
app.processEvents()
saved = json.loads((copy_dir / "revb3_100.json").read_text(encoding="utf-8"))
assert len(saved["shapes"]) == n_after, (len(saved["shapes"]), n_after)
orig = json.loads((DATA / "revb3_100.json").read_text(encoding="utf-8"))
assert (saved["imageWidth"], saved["imageHeight"]) == (orig["imageWidth"], orig["imageHeight"]), (saved["imageWidth"], saved["imageHeight"], orig["imageWidth"], orig["imageHeight"])
assert saved["version"] == orig["version"], (saved["version"], orig["version"])
assert saved["imageData"] == orig["imageData"], "embedded imageData was dropped"
assert saved["flags"] == orig["flags"]
assert all("description" in s and "group_id" in s for s in saved["shapes"])
print(f"quick-save to copy OK: {len(saved['shapes'])} shapes, dims {saved['imageWidth']}x{saved['imageHeight']}, duplicate JSON lossless "
      f"(version {saved['version']}, imageData {len(orig['imageData']) or 0} chars preserved)")
win._next_image(); app.processEvents()
assert cv.annotations == []  # revb3_103.jpg has no json
win.keyPressEvent(__import__('PyQt6.QtGui', fromlist=['QKeyEvent']).QKeyEvent(
    QEvent.Type.KeyPress, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier))
app.processEvents()
assert (copy_dir / "revb3_103.json").exists()
print("next image (no json) + Ctrl+S created sibling in copy OK")

after = snapshot(DATA)
changed = [k for k in before if before.get(k) != after.get(k)]
added = [k for k in after if k not in before]
print(f"real dir untouched: changed={changed} added={added}")
assert not changed and not added
print("\nREAL-DATA TEST PASSED")
win.close()
