"""Headless regression suite for LabelDrag.

Run with:
    QT_QPA_PLATFORM=offscreen python3 tests/test_app.py

No pytest required (plain asserts + a tiny runner); Qt is real, every
dialog is mocked, and all files live in a throwaway temp directory.
"""

import json, os, sys, tempfile
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

from PyQt6.QtCore import Qt, QEvent, QPointF
from PyQt6.QtGui import QColor, QImage, QKeyEvent, QMouseEvent, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

import main as main_mod
import ai_model
from canvas import ImageCanvas
from annotation import Annotation

app = QApplication(sys.argv)
results = []
def check(name, fn):
    try:
        fn(); results.append((name, "PASS", "")); print(f"PASS  {name}", flush=True)
    except Exception as e:
        import traceback; traceback.print_exc()
        results.append((name, "FAIL", repr(e))); print(f"FAIL  {name}: {e!r}", flush=True)

tmp = Path(tempfile.mkdtemp(prefix="labeldrag_qt_"))
def make_image(path, w=400, h=300, color="#c83c3c", fmt="PNG"):
    pm = QPixmap(w, h); pm.fill(QColor(color))
    assert pm.save(str(path), fmt), f"save failed {path} {fmt}"
    return Path(path)

IMG = make_image(tmp / "test.png")
BIG = make_image(tmp / "big.png", 2000, 1500, "#3c3ce6")
BAD = tmp / "notimage.png"; BAD.write_text("hello")

win = main_mod.MainWindow()
win.show(); app.processEvents()
# Deterministic regardless of persisted QSettings from a previous run.
win._auto_save = True
win._lock_zoom = False
cv = win._canvas

def _mouse(kind, x, y):
    p = QPointF(x, y)
    if kind == "press":
        return QMouseEvent(QEvent.Type.MouseButtonPress, p, p,
                           Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
    if kind == "move":
        return QMouseEvent(QEvent.Type.MouseMove, p, p,
                           Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
    return QMouseEvent(QEvent.Type.MouseButtonRelease, p, p,
                       Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                       Qt.KeyboardModifier.NoModifier)

def press_at_image(ix, iy):
    x, y = cv.image_to_widget(ix, iy)
    cv.mousePressEvent(_mouse("press", x, y))
def move_to_image(ix, iy):
    x, y = cv.image_to_widget(ix, iy)
    cv.mouseMoveEvent(_mouse("move", x, y))
def release_at_image(ix, iy):
    x, y = cv.image_to_widget(ix, iy)
    cv.mouseReleaseEvent(_mouse("release", x, y))
def drag_rect(x1, y1, x2, y2):
    press_at_image(x1, y1); move_to_image((x1+x2)/2, (y1+y2)/2); release_at_image(x2, y2)
    app.processEvents()

def key(key_const, mods=Qt.KeyboardModifier.NoModifier):
    return QKeyEvent(QEvent.Type.KeyPress, key_const, mods)
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier

def approx_points(got, exp, tol=1.0):
    assert len(got) == len(exp), (got, exp)
    for p, q in zip(got, exp):
        assert abs(p[0]-q[0]) <= tol and abs(p[1]-q[1]) <= tol, (got, exp)

# ---------- core ----------
def t_combo_initial_empty():
    assert win._label_combo.currentText() == ""
    assert win._label_combo.count() == 0
    assert win._label_combo.placeholderText() != ""
check("label combo starts empty (no default 'object')", t_combo_initial_empty)

def t_shape():
    a = Annotation(label="car", points=[[1,2],[3,2],[3,4],[1,4]], color="#ff0000")
    s = a.to_labelme_shape()
    assert s["label"]=="car" and s["shape_type"]=="polygon" and "color" not in s and s["mask"] is None
check("Annotation.to_labelme_shape", t_shape)

def t_rect():
    assert ImageCanvas.rect_to_polygon(100,50,300,200)==[[100,50],[300,50],[300,200],[100,200]]
    assert ImageCanvas.rect_to_polygon(300,200,100,50)==[[100,50],[300,50],[300,200],[100,200]]
check("rect_to_polygon fwd/rev", t_rect)

def t_load():
    assert cv.load_image(str(IMG)) is True
    app.processEvents()
    assert cv.image_size==(400,300) and cv.annotations==[] and cv.selected_index is None
    assert cv.load_image(str(BAD)) is False
    # A failed load clears the canvas instead of showing the previous image.
    assert cv.image_size == (0, 0) and cv.annotations == []
    assert cv.load_image("/nonexistent/x.png") is False
    assert cv.image_size == (0, 0)
    assert cv.load_image(str(IMG)) is True; app.processEvents()
check("load_image ok/bad/missing (clears on failure)", t_load)

def t_mapping():
    cv._fit_to_view()
    for ix, iy in [(0,0),(400,300),(123,45)]:
        wx, wy = cv.image_to_widget(ix, iy)
        bx, by = cv.widget_to_image(wx, wy)
        assert abs(bx-ix)<1e-6 and abs(by-iy)<1e-6
    assert cv.widget_to_image(-9999,-9999)==(0.0,0.0)
    assert cv.widget_to_image(99999,99999)==(400.0,300.0)
check("coordinate mapping round-trip + clamp", t_mapping)

def t_fit_scaled():
    print(f"    scale={cv._scale} canvas={cv.width()}x{cv.height()} scaled={cv._scaled_pixmap.width()}x{cv._scaled_pixmap.height()}")
    dw = cv._scaled_pixmap.width()
    assert abs(dw - round(400*cv._scale)) <= 1
    assert dw <= cv.width()+1
check("fit-to-view scaled pixmap matches scale", t_fit_scaled)

def t_fit_big():
    assert cv.load_image(str(BIG)) is True; app.processEvents(); cv._fit_to_view()
    assert cv._scaled_pixmap.width() <= cv.width()+1
    assert abs(cv._scaled_pixmap.width() - round(2000*cv._scale)) <= 1
    assert cv.load_image(str(IMG)) is True; app.processEvents(); cv._fit_to_view()
check("fit-to-view big 2000x1500", t_fit_big)

def t_drag_create():
    drag_rect(50, 40, 250, 180)
    assert len(cv.annotations)==1, cv.annotations
    a=cv.annotations[0]
    approx_points(a.points, [[50,40],[250,40],[250,180],[50,180]])
    assert a.label=="unlabeled" and cv.selected_indices=={0}  # empty box, no last label yet
    assert win._label_combo.currentText()=="unlabeled"  # shown automatically
    assert win._label_combo.findText("unlabeled")!=-1  # and registered
    assert win._list_widget.count()==1  # signal sync
check("drag creates polygon + list sync", t_drag_create)

def t_reverse_and_tiny():
    drag_rect(300, 250, 10, 10)
    assert len(cv.annotations)==2
    approx_points(cv.annotations[-1].points, [[10,10],[300,10],[300,250],[10,250]])
    n=len(cv.annotations)
    press_at_image(380, 280); move_to_image(382, 282); release_at_image(382, 282)
    assert len(cv.annotations)==n
check("reverse drag + tiny drag ignored", t_reverse_and_tiny)

def t_label_colors():
    cv.annotations.clear(); app.processEvents()
    for i in range(3):
        cv.add_annotation_from_rect(10*i, 10, 10*i+5, 20)  # default label "object"
    assert len({a.color for a in cv.annotations}) == 1  # same label, same colour
    obj_color = cv.annotations[0].color
    cv.default_label = "person"
    ann = cv.add_annotation_from_rect(50, 50, 60, 60)
    assert ann.color != obj_color and ann.color == cv.color_for_label("person")
    ann2 = cv.add_annotation_from_rect(70, 70, 80, 80)
    assert ann2.color == ann.color
    cols = {cv.color_for_label(f"L{j}") for j in range(15)}
    assert len(cols) == 15  # 15 distinct labels -> 15 distinct colours
    cv.default_label = "object"
    cv.annotations.clear(); app.processEvents()
check("per-label colours: same label same, different labels different", t_label_colors)

def t_formats():
    for ext, fmt in [("jpg","JPEG"),("bmp","BMP"),("webp","WEBP"),("tiff","TIFF")]:
        p = make_image(tmp / f"f.{ext}", 60, 40, "#336699", fmt)
        assert cv.load_image(str(p)) is True, ext
        app.processEvents()
    assert cv.load_image(str(IMG)) is True; app.processEvents(); cv._fit_to_view()
check("formats png/jpg/bmp/webp/tiff load", t_formats)

# ---------- folder ----------
folder = tmp / "imgs"; folder.mkdir()
for i in [10,3,12,1,7,2,11,5,9,4,8,6]:
    make_image(folder / f"img{i}.png", 120, 90, "#5078a0")
(folder / "notes.txt").write_text("x")
sub = folder/"sub"; sub.mkdir(); make_image(sub/"nested.png", 10, 10)

def t_open_folder():
    assert win._position_label.text()=="No image opened"
    with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory", return_value=str(folder)):
        win._open_folder()
    app.processEvents()
    assert [p.name for p in win._image_files]==[f"img{i}.png" for i in range(1,13)]
    assert win._position_label.text()=="1 / 12 — img1.png"
    assert not win._btn_prev.isEnabled() and win._btn_next.isEnabled()
check("open folder natural sort + counter + btns", t_open_folder)

def t_folder_guards():
    empty = tmp/"empty"; empty.mkdir(exist_ok=True)
    with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory", return_value=str(empty)), \
         mock.patch.object(main_mod.QMessageBox, "warning"):
        win._open_folder()
    assert len(win._image_files)==12
    with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory", return_value=""):
        win._open_folder()
    assert len(win._image_files)==12
check("empty folder warns, cancel no-op", t_folder_guards)

def t_nav_memory():
    cv.add_annotation_from_rect(5,5,60,50); cv.annotations[0].label="cat"
    win._next_image(); app.processEvents()
    assert win._current_index==1 and cv.annotations==[]
    assert win._position_label.text()=="2 / 12 — img2.png"
    win._prev_image(); app.processEvents()
    assert len(cv.annotations)==1 and cv.annotations[0].label=="cat"
check("folder nav remembers per-image annotations", t_nav_memory)

def t_nav_clamp_keys():
    for _ in range(15): win._next_image()
    app.processEvents(); assert win._current_index==11 and not win._btn_next.isEnabled()
    win.keyPressEvent(key(Qt.Key.Key_Left)); assert win._current_index==10
    win.keyPressEvent(key(Qt.Key.Key_Right)); assert win._current_index==11
    for _ in range(15): win._prev_image()
    app.processEvents(); assert win._current_index==0
check("nav clamp + arrow keys", t_nav_clamp_keys)

def t_sibling():
    d = tmp/"sib"; d.mkdir(exist_ok=True)
    make_image(d/"a.png",100,80,"#ffffff"); make_image(d/"b.png",100,80,"#000000")
    shape={"label":"pre","points":[[1,1],[9,1],[9,9],[1,9]],"group_id":None,"description":"","shape_type":"polygon","flags":{},"mask":None}
    (d/"a.json").write_text(json.dumps({"version":"4.5.6","flags":{},"shapes":[shape],"imagePath":"a.png","imageData":None,"imageHeight":80,"imageWidth":100}))
    with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory", return_value=str(d)):
        win._open_folder()
    app.processEvents()
    assert len(cv.annotations)==1 and cv.annotations[0].label=="pre"
    win._next_image(); app.processEvents(); assert cv.annotations==[]
check("sibling json auto-load", t_sibling)

def t_single_reset():
    with mock.patch.object(main_mod.QFileDialog, "getOpenFileName", return_value=(str(IMG),"")):
        win._open_image()
    app.processEvents()
    assert win._image_files==[] and win._current_index==-1
    assert win._position_label.text()=="test.png"
    assert not win._btn_next.isEnabled()
check("single open exits folder mode", t_single_reset)

# ---------- undo/redo/shortcuts ----------
def t_undo_menu_states():
    drag_rect(50,40,150,100)
    assert len(cv.annotations)==1
    assert win._undo_action.isEnabled() and not win._redo_action.isEnabled()
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    assert len(cv.annotations)==0 and win._redo_action.isEnabled() and not win._undo_action.isEnabled()
    win.keyPressEvent(key(Qt.Key.Key_Y, CTRL))
    assert len(cv.annotations)==1
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL|SHIFT))
    assert len(cv.annotations)==1
check("undo/redo keys + menu enabled states", t_undo_menu_states)

def t_typing_guard():
    with mock.patch.object(win, "focusWidget", return_value=win._label_combo.lineEdit()):
        win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
        win.keyPressEvent(key(Qt.Key.Key_Delete))
    assert len(cv.annotations)==1
check("typing guard: shortcuts pass through in label entry", t_typing_guard)

def t_copy_paste():
    cv.annotations[0].label="car"; cv.selected_index=0; app.processEvents()
    win.keyPressEvent(key(Qt.Key.Key_C, CTRL))
    parsed=json.loads(QApplication.clipboard().text())
    assert isinstance(parsed,list) and parsed[0]["label"]=="car"
    win.keyPressEvent(key(Qt.Key.Key_V, CTRL))
    assert len(cv.annotations)==2
    approx_points(cv.annotations[1].points, [[62,52],[162,52],[162,112],[62,112]])
    assert cv.selected_indices=={1}
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL)); assert len(cv.annotations)==1
    win.keyPressEvent(key(Qt.Key.Key_Y, CTRL)); assert len(cv.annotations)==2
check("copy->system JSON, paste +12 offset, undo/redo paste", t_copy_paste)

def t_external_paste():
    ext=[{"label":"ext","points":[[10,10],[60,10],[60,60],[10,60]],"group_id":None,"description":"","shape_type":"polygon","flags":{},"mask":None}]
    QApplication.clipboard().setText(json.dumps(ext))
    win.keyPressEvent(key(Qt.Key.Key_V, CTRL))
    assert cv.annotations[-1].label=="ext"
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
check("paste external LabelMe JSON", t_external_paste)

def t_cut_dup_delete():
    cv.selected_index=0; app.processEvents()
    win.keyPressEvent(key(Qt.Key.Key_X, CTRL))
    assert len(cv.annotations)==1
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL)); assert len(cv.annotations)==2
    cv.selected_index=0; app.processEvents()
    win.keyPressEvent(key(Qt.Key.Key_D, CTRL))
    assert len(cv.annotations)==3
    win.keyPressEvent(key(Qt.Key.Key_Delete))
    assert len(cv.annotations)==2
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL)); assert len(cv.annotations)==3
    win.keyPressEvent(key(Qt.Key.Key_Backspace)); assert len(cv.annotations)==2
check("cut/duplicate/Delete/Backspace undoable", t_cut_dup_delete)

def t_select_cycle():
    win.keyPressEvent(key(Qt.Key.Key_A, CTRL))
    assert cv.selected_indices=={0,1}, cv.selected_indices
    win.keyPressEvent(key(Qt.Key.Key_Escape))
    assert cv.selected_indices==set()
    cv.selected_index=0; app.processEvents()
    win.keyPressEvent(key(Qt.Key.Key_Tab, CTRL))
    assert cv.selected_index==1
    # plain Tab on the canvas itself
    cv.keyPressEvent(key(Qt.Key.Key_Tab))
    assert cv.selected_index==0
    cv.keyPressEvent(key(Qt.Key.Key_Backtab))
    assert cv.selected_index==1
check("Ctrl+A/Esc/Ctrl+Tab/canvas Tab cycling", t_select_cycle)

def t_relabel():
    cv.selected_index=0; app.processEvents()
    # an existing "vehicle" shape with a wrong colour must be recoloured too
    cv.annotations[1].label="vehicle"; cv.annotations[1].color="#000000"
    win._label_combo.setCurrentText("vehicle")
    win._set_label_for_selected()
    exp = cv.color_for_label("vehicle")
    assert cv.annotations[0].label=="vehicle" and cv.annotations[0].color==exp
    assert cv.annotations[1].label=="vehicle" and cv.annotations[1].color==exp
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    assert cv.annotations[0].label=="car" and cv.annotations[1].color=="#000000"
    win.keyPressEvent(key(Qt.Key.Key_Y, CTRL))
    assert cv.annotations[0].label=="vehicle" and cv.annotations[1].color==exp
    cv.annotations[0].label="car"; app.processEvents()  # reset for later tests
check("relabel+recolor single undo step", t_relabel)

def t_move_select():
    cv.annotations=[cv.annotations[0]]; cv.selected_index=None; app.processEvents()
    press_at_image(100,70); release_at_image(100,70); app.processEvents()
    assert len(cv.annotations)==1 and cv.selected_indices=={0}
    press_at_image(100,70); move_to_image(130,90); release_at_image(130,90); app.processEvents()
    assert len(cv.annotations)==1
    approx_points(cv.annotations[0].points, [[80,60],[180,60],[180,120],[80,120]])
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    approx_points(cv.annotations[0].points, [[50,40],[150,40],[150,100],[50,100]])
    press_at_image(350,250); release_at_image(350,250); app.processEvents()
    assert cv.selected_indices==set() and len(cv.annotations)==1
check("click select, drag move + undo, click-empty deselect", t_move_select)

def t_move_clamp():
    press_at_image(100,70); move_to_image(9999,9999); release_at_image(9999,9999); app.processEvents()
    pts=cv.annotations[0].points
    assert max(p[0] for p in pts)==400 and max(p[1] for p in pts)==300, pts
    assert min(p[0] for p in pts)==300 and min(p[1] for p in pts)==240, pts
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
check("move clamps at edge preserving size", t_move_clamp)

def t_quick_save():
    sib = tmp/"test.json"
    if sib.exists(): sib.unlink()
    cv.annotations=[Annotation("qs",[[1,1],[9,1],[9,9],[1,9]],color="#112233")]; app.processEvents()
    win.keyPressEvent(key(Qt.Key.Key_S, CTRL))
    assert sib.exists()
    data=json.loads(sib.read_text())
    assert data["shapes"][0]["label"]=="qs" and data["imagePath"]=="test.png"
    assert "Saved test.json" in win.statusBar().currentMessage(), win.statusBar().currentMessage()
    sib.unlink()
check("Ctrl+S quick save sibling + status message", t_quick_save)

def t_ctrl_o():
    with mock.patch.object(main_mod.QFileDialog, "getOpenFileName", return_value=(str(IMG),"")):
        win.keyPressEvent(key(Qt.Key.Key_O, CTRL))
    app.processEvents(); assert win._current_image_path==str(IMG)
    with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory", return_value=str(folder)):
        win.keyPressEvent(key(Qt.Key.Key_O, CTRL|SHIFT))
    app.processEvents(); assert len(win._image_files)==12
    with mock.patch.object(main_mod.QFileDialog, "getOpenFileName", return_value=(str(IMG),"")):
        win._open_image()
    app.processEvents()
check("Ctrl+O / Ctrl+Shift+O", t_ctrl_o)

def t_save_load_dialogs():
    cv.annotations=[Annotation("car",[[10,20],[110,20],[110,120],[10,120]])]
    win._current_image_path=str(IMG); app.processEvents()
    out = tmp/"ann.json"
    with mock.patch.object(main_mod.QFileDialog, "getSaveFileName", return_value=(str(out),"")), \
         mock.patch.object(main_mod.QMessageBox, "information"):
        win._save_annotations()
    data=json.loads(out.read_text())
    assert data["shapes"][0]["points"]==[[10,20],[110,20],[110,120],[10,120]]
    cv.annotations.clear()
    with mock.patch.object(main_mod.QFileDialog, "getOpenFileName", return_value=(str(out),"")):
        win._load_annotations()
    app.processEvents()
    assert len(cv.annotations)==1 and cv.annotations[0].label=="car" and win._list_widget.count()==1
    # loaded replacements are undoable
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    assert len(cv.annotations)==0
check("Save As/Load dialogs round-trip + load undoable", t_save_load_dialogs)

def t_resize_debounce_and_cache():
    cv.resize(500,400); app.processEvents()
    assert cv._resize_timer.isActive() or cv.width()==500  # debounce scheduled (or already applied)
    # Layout settles asynchronously; fit against the final canvas width.
    app.processEvents()
    cv._apply_fit(); app.processEvents()
    cv._apply_fit()
    assert cv._scaled_pixmap.width() <= cv.width()+1
    assert cv.load_image(str(tmp/"img4.png" if (tmp/"img4.png").exists() else str(folder/"img4.png"))) is True
    app.processEvents()
    assert len(cv._image_cache) <= 4
    assert any(k[0].endswith("img4.png") for k in cv._image_cache)
check("resize debounce + image cache bounded", t_resize_debounce_and_cache)

def open_shot():
    # Forget pending state and any sibling JSON so the shot starts clean
    # (auto-save otherwise persists edits made by earlier tests).
    sibling = tmp / "test.json"
    if sibling.exists():
        sibling.unlink()
    win._current_image_path = ""
    with mock.patch.object(main_mod.QFileDialog, "getOpenFileName", return_value=(str(IMG),"")):
        win._open_image()
    app.processEvents(); cv._fit_to_view()
    assert cv.zoom_factor == 1.0 and cv.annotations == []

def t_loaded_get_colors():
    shapes = [
        {"label":"zebra","points":[[1,1],[9,1],[9,9],[1,9]],"group_id":None,"description":"","shape_type":"polygon","flags":{},"mask":None},
        {"label":"zebra","points":[[20,20],[30,20],[30,30],[20,30]],"group_id":None,"description":"","shape_type":"polygon","flags":{},"mask":None},
        {"label":"yak","points":[[40,40],[50,40],[50,50],[40,50]],"group_id":None,"description":"","shape_type":"polygon","flags":{},"mask":None},
    ]
    p = tmp/"colors.json"
    p.write_text(json.dumps({"version":"4.5.6","flags":{},"shapes":shapes,"imagePath":"test.png","imageData":None,"imageHeight":300,"imageWidth":400}))
    open_shot()
    with mock.patch.object(main_mod.QFileDialog, "getOpenFileName", return_value=(str(p),"")):
        win._load_annotations()
    app.processEvents()
    assert all(a.color for a in cv.annotations), cv.annotations
    assert cv.annotations[0].color == cv.annotations[1].color == cv.color_for_label("zebra")
    assert cv.annotations[2].color == cv.color_for_label("yak") != cv.annotations[0].color
    # labels from the JSON are saved into the dropdown and shown, no click needed
    assert win._label_combo.findText("zebra") != -1 and win._label_combo.findText("yak") != -1
    assert win._label_combo.currentText() == "zebra"
check("loaded colourless shapes get canonical per-label colours", t_loaded_get_colors)

def t_zoom_anchor_limits():
    open_shot()
    cx, cy = cv.image_to_widget(200, 150)
    cv.zoom_by(2.0, (cx, cy)); app.processEvents()
    assert abs(cv.zoom_factor - 2.0) < 1e-9
    bx, by = cv.image_to_widget(200, 150)
    assert abs(bx-cx) < 1.0 and abs(by-cy) < 1.0, ((bx,by),(cx,cy))  # focal point fixed
    assert cv._scaled_pixmap.width() == round(400 * cv._scale)
    drag_rect(60, 50, 80, 70)  # annotation creation still exact while zoomed
    assert len(cv.annotations) == 1
    approx_points(cv.annotations[0].points, [[60,50],[80,50],[80,70],[60,70]])
    cv.zoom_by(100.0, (cx, cy)); assert cv.zoom_factor == ImageCanvas._MAX_ZOOM
    cv.zoom_by(0.0001, (cx, cy)); assert cv.zoom_factor == ImageCanvas._MIN_ZOOM
    cv.reset_zoom(); app.processEvents()
    assert cv.zoom_factor == 1.0 and cv._scaled_pixmap.width() == round(400 * cv._fit_scale)
check("zoom: focal anchor, drag while zoomed, limits, reset", t_zoom_anchor_limits)

def t_wheel_zoom():
    open_shot()
    class FakeWheel:
        def __init__(self, dx, dy, mods, pixel=(0, 0)):
            self._d = QPointF(dx, dy); self._m = mods
            self._p = QPointF(*pixel)
        def position(self): return QPointF(*cv.image_to_widget(200, 150))
        def angleDelta(self): return self._d
        def pixelDelta(self): return self._p
        def modifiers(self): return self._m
        def accept(self): pass
    # Scroll pans; it must not zoom.
    cv.zoom_by(3.0); app.processEvents()
    ox, oy = cv._offset
    cv.wheelEvent(FakeWheel(0, 120, Qt.KeyboardModifier.NoModifier))
    assert abs(cv.zoom_factor - 3.0) < 1e-9
    assert abs(cv._offset[0] - ox) < 1e-6 and abs(cv._offset[1] - (oy + 60)) < 1e-6, (
        cv._offset, (ox, oy))
    # Shift+wheel pans horizontally.
    ox, oy = cv._offset
    cv.wheelEvent(FakeWheel(0, 120, SHIFT))
    assert abs(cv._offset[0] - (ox + 60)) < 1e-6 and abs(cv._offset[1] - oy) < 1e-6
    # Trackpad pixel deltas pan both axes.
    ox, oy = cv._offset
    cv.wheelEvent(FakeWheel(0, 0, Qt.KeyboardModifier.NoModifier, pixel=(10, -20)))
    assert abs(cv._offset[0] - (ox + 10)) < 1e-6 and abs(cv._offset[1] - (oy - 20)) < 1e-6
    # Ctrl+wheel still zooms for mouse-only users.
    cv.wheelEvent(FakeWheel(0, 120, CTRL))
    assert abs(cv.zoom_factor - 3.0 * 1.15) < 1e-6, cv.zoom_factor
    # The visible percentage tracks the canvas.
    assert win._zoom_label.text() == "345%", win._zoom_label.text()

    def click(text):
        btn = next(b for b in win.findChildren(main_mod.QPushButton) if b.text() == text)
        btn.click(); app.processEvents()
    click("Fit")
    assert cv.zoom_factor == 1.0 and win._zoom_label.text() == "100%"
    click("+")
    assert abs(cv.zoom_factor - 1.25) < 1e-6 and win._zoom_label.text() == "125%"
    click("−")
    assert abs(cv.zoom_factor - 1.0) < 1e-6 and win._zoom_label.text() == "100%"
check("wheel scrolls/pans; Ctrl+wheel and zoom controls zoom", t_wheel_zoom)

def t_native_pinch_zoom():
    open_shot()
    from PyQt6.QtGui import QNativeGestureEvent, QPointingDevice
    dev = QPointingDevice.primaryPointingDevice()
    centre = QPointF(*cv.image_to_widget(200, 150))
    ev = QNativeGestureEvent(
        Qt.NativeGestureType.ZoomNativeGesture, dev, 2,
        centre, centre, centre, 0.25, QPointF(0, 0),
    )
    assert cv.event(ev) is True
    assert abs(cv.zoom_factor - 1.25) < 1e-6, cv.zoom_factor
    ev2 = QNativeGestureEvent(
        Qt.NativeGestureType.ZoomNativeGesture, dev, 2,
        centre, centre, centre, -0.5, QPointF(0, 0),
    )
    assert cv.event(ev2) is True
    assert abs(cv.zoom_factor - 0.625) < 1e-6, cv.zoom_factor
    # Smart zoom (two-finger double-tap) resets to fit.
    ev3 = QNativeGestureEvent(
        Qt.NativeGestureType.SmartZoomNativeGesture, dev, 2,
        centre, centre, centre, 0.0, QPointF(0, 0),
    )
    assert cv.event(ev3) is True
    assert cv.zoom_factor == 1.0
check("native trackpad pinch/zoom gestures zoom at the cursor", t_native_pinch_zoom)

def t_pinch_zoom():
    open_shot()
    class FakePinch:
        def __init__(self, state, total): self._s = state; self._t = total
        def state(self): return self._s
        def totalScaleFactor(self): return self._t
        def centerPoint(self): return QPointF(*cv.image_to_widget(200, 150))
    cv._handle_pinch(FakePinch(Qt.GestureState.GestureStarted, 1.0))
    assert cv.zoom_factor == 1.0
    cv._handle_pinch(FakePinch(Qt.GestureState.GestureUpdated, 2.0))
    assert abs(cv.zoom_factor - 2.0) < 1e-9
    cv._handle_pinch(FakePinch(Qt.GestureState.GestureUpdated, 3.0))
    assert abs(cv.zoom_factor - 3.0) < 1e-9
    cv._handle_pinch(FakePinch(Qt.GestureState.GestureFinished, 3.0))
    assert cv._pinch_start_zoom is None and abs(cv.zoom_factor - 3.0) < 1e-9
check("pinch gesture: cumulative totalScaleFactor from gesture start", t_pinch_zoom)

def t_pan():
    open_shot()
    cv.zoom_by(3.0)
    def qme(kind, x, y, btn):
        p = QPointF(x, y)
        typ = {"press": QEvent.Type.MouseButtonPress, "move": QEvent.Type.MouseMove,
               "release": QEvent.Type.MouseButtonRelease}[kind]
        buttons = Qt.MouseButton.NoButton if kind == "release" else btn
        return QMouseEvent(typ, p, p, btn, buttons, Qt.KeyboardModifier.NoModifier)
    start = cv._offset
    # middle-drag pan by (+40,-30)
    cv.mousePressEvent(qme("press", 100, 100, Qt.MouseButton.MiddleButton))
    cv.mouseMoveEvent(qme("move", 140, 70, Qt.MouseButton.MiddleButton))
    cv.mouseReleaseEvent(qme("release", 140, 70, Qt.MouseButton.MiddleButton))
    app.processEvents()
    assert abs(cv._offset[0]-start[0]-40) < 1.0 and abs(cv._offset[1]-start[1]+30) < 1.0, (start, cv._offset)
    assert cv.annotations == []
    # Space + left-drag pan by (-20,+10), creates nothing
    before = cv._offset
    cv.keyPressEvent(key(Qt.Key.Key_Space))
    assert cv._space_down
    cv.mousePressEvent(qme("press", 200, 200, Qt.MouseButton.LeftButton))
    cv.mouseMoveEvent(qme("move", 180, 210, Qt.MouseButton.LeftButton))
    cv.mouseReleaseEvent(qme("release", 180, 210, Qt.MouseButton.LeftButton))
    cv.keyReleaseEvent(QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))
    app.processEvents()
    assert not cv._space_down and cv.annotations == []
    assert abs(cv._offset[0]-before[0]+20) < 1.0 and abs(cv._offset[1]-before[1]-10) < 1.0, (before, cv._offset)
check("pan: middle-drag and Space+drag, no accidental annotations", t_pan)

def t_zoom_keys_load_reset():
    open_shot()
    win.keyPressEvent(key(Qt.Key.Key_Equal, CTRL))
    assert abs(cv.zoom_factor - 1.25) < 1e-9
    win.keyPressEvent(key(Qt.Key.Key_Minus, CTRL))
    assert abs(cv.zoom_factor - 1.0) < 1e-9
    cv.zoom_by(4.0)
    win.keyPressEvent(key(Qt.Key.Key_0, CTRL))
    assert cv.zoom_factor == 1.0
    cv.zoom_by(4.0)
    open_shot()  # loading a new image resets zoom to fit
    assert cv.zoom_factor == 1.0
check("Ctrl+=/-/0 zoom keys; load resets zoom", t_zoom_keys_load_reset)

def t_zoom_offset_clamped():
    open_shot()
    cv.zoom_by(8.0, (5, 5)); app.processEvents()
    sw, sh = cv._scaled_pixmap.width(), cv._scaled_pixmap.height()
    assert cv._offset[0] <= 0.001 and cv._offset[0] >= cv.width() - sw - 1, (cv._offset, sw, cv.width())
    assert cv._offset[1] <= 0.001 and cv._offset[1] >= cv.height() - sh - 1, (cv._offset, sh, cv.height())
check("zoomed offset clamped so image covers viewport", t_zoom_offset_clamped)

def t_combo_autoregister_show():
    open_shot()
    win._label_combo.setCurrentText("cat"); app.processEvents()
    drag_rect(20, 20, 60, 60)
    assert cv.annotations[-1].label == "cat"
    assert win._label_combo.findText("cat") != -1  # registered on creation, no Enter needed
    win._label_combo.setCurrentText("dog"); app.processEvents()
    drag_rect(100, 100, 140, 140)
    assert cv.annotations[-1].label == "dog" and win._label_combo.findText("dog") != -1
    # selecting the cat shape shows "cat" automatically
    cv.selected_index = 0; win._sync_selection_ui(); app.processEvents()
    assert win._label_combo.currentText() == "cat"
    # in-progress typing is never overwritten by selection sync
    win._label_combo.setCurrentText("parrot")
    with mock.patch.object(win, "focusWidget", return_value=win._label_combo.lineEdit()):
        win._sync_selection_ui()
    assert win._label_combo.currentText() == "parrot"
    # finishing typing registers the new label in the dropdown
    win._label_combo.lineEdit().editingFinished.emit()
    assert win._label_combo.findText("parrot") != -1
    # drawing with an empty box reuses the last label, then shows it
    win._label_combo.setCurrentText(""); app.processEvents()
    assert cv.default_label == ""
    drag_rect(200, 200, 240, 240)
    assert cv.annotations[-1].label == "parrot", cv.annotations[-1].label
    assert win._label_combo.currentText() == "parrot"
check("combo: auto-register typed/created labels, auto-show on select, empty-box reuses last", t_combo_autoregister_show)

def t_navigate_shows_labels():
    d = tmp / "navlabels"; d.mkdir(exist_ok=True)
    make_image(d / "c.png", 100, 80, "#ffffff"); make_image(d / "e.png", 100, 80, "#000000")
    shape = {"label":"fox","points":[[1,1],[9,1],[9,9],[1,9]],"group_id":None,"description":"","shape_type":"polygon","flags":{},"mask":None}
    (d / "c.json").write_text(json.dumps({"version":"4.5.6","flags":{},"shapes":[shape],"imagePath":"c.png","imageData":None,"imageHeight":80,"imageWidth":100}))
    with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory", return_value=str(d)):
        win._open_folder()
    app.processEvents()
    assert win._label_combo.findText("fox") != -1
    assert win._label_combo.currentText() == "fox"  # from c.json, without opening dropdown
    win._next_image(); app.processEvents()  # e.png has no annotations/json
    assert win._label_combo.currentText() == "fox"  # last label stays shown
    win._prev_image(); app.processEvents()
    assert win._label_combo.currentText() == "fox"
check("folder nav: JSON labels registered+shown; empty image keeps last label", t_navigate_shows_labels)

def t_direct_path_args():
    win._open_image(str(IMG)); app.processEvents()  # no dialog (CLI arg path)
    assert win._current_image_path == str(IMG)
    win._open_folder(str(folder)); app.processEvents()
    assert len(win._image_files) == 12 and win._current_index == 0
    win._open_image(str(IMG)); app.processEvents()
check("direct path args (CLI launch) open image/folder without dialogs", t_direct_path_args)

# ---------- auto-save / dirty tracking ----------
def t_autosave_on_navigate():
    d = tmp / "autosave"; d.mkdir(exist_ok=True)
    make_image(d / "a.png", 160, 120, "#ffffff")
    make_image(d / "b.png", 160, 120, "#000000")
    win._open_folder(str(d)); app.processEvents()
    win._label_combo.setCurrentText("part"); app.processEvents()
    drag_rect(10, 10, 60, 50)
    assert cv.annotations and win._is_dirty()
    assert win._position_label.text().startswith("● ")
    assert win._image_items[str(d / "a.png")].text().startswith("✔ ")
    win._next_image(); app.processEvents()
    sibling = d / "a.json"
    assert sibling.exists(), "dirty image was not auto-saved on navigate"
    data = json.loads(sibling.read_text())
    assert len(data["shapes"]) == 1 and data["shapes"][0]["label"] == "part"
    assert not win._is_dirty()
    assert "●" not in win._position_label.text()
    # Coming back loads the auto-saved JSON, not an empty canvas.
    win._prev_image(); app.processEvents()
    assert len(cv.annotations) == 1 and cv.annotations[0].label == "part"
check("auto-save dirty image on navigate + dirty marker + list check", t_autosave_on_navigate)

def t_quick_save_clears_dirty():
    win._open_image(str(IMG)); app.processEvents()
    drag_rect(10, 10, 60, 50)
    assert win._is_dirty()
    win.keyPressEvent(key(Qt.Key.Key_S, CTRL)); app.processEvents()
    assert not win._is_dirty() and "●" not in win._position_label.text()
    (tmp / "test.json").unlink()
check("Ctrl+S clears the dirty marker", t_quick_save_clears_dirty)

def t_lossless_roundtrip():
    d = tmp / "lossless"; d.mkdir(exist_ok=True)
    make_image(d / "c.png", 100, 80, "#223344")
    original = {
        "version": "5.2.1",
        "flags": {"reviewed": True},
        "shapes": [{
            "label": "X",
            "points": [[60, 10], [90, 10], [90, 70], [60, 70]],
            "group_id": 3,
            "description": "scratch here",
            "shape_type": "polygon",
            "flags": {"occluded": True},
            "mask": None,
        }],
        "imagePath": "c.png",
        "imageData": "QkFTRTY0REFUQQ==",
        "imageHeight": 80,
        "imageWidth": 100,
    }
    (d / "c.json").write_text(json.dumps(original))
    win._open_folder(str(d)); app.processEvents()
    ann = cv.annotations[0]
    assert ann.group_id == 3 and ann.description == "scratch here"
    assert ann.flags == {"occluded": True}
    drag_rect(5, 5, 30, 30)  # second shape, empty corner
    win.keyPressEvent(key(Qt.Key.Key_S, CTRL)); app.processEvents()
    saved = json.loads((d / "c.json").read_text())
    assert saved["version"] == "5.2.1"
    assert saved["flags"] == {"reviewed": True}
    assert saved["imageData"] == "QkFTRTY0REFUQQ=="  # embedded image survives
    assert saved["imagePath"] == "c.png"
    assert (saved["imageWidth"], saved["imageHeight"]) == (100, 80)
    assert len(saved["shapes"]) == 2
    kept = saved["shapes"][0]
    assert kept["group_id"] == 3 and kept["description"] == "scratch here"
    assert kept["flags"] == {"occluded": True}
    assert "color" not in kept
check("lossless save keeps version/imageData/group/description/flags", t_lossless_roundtrip)

# ---------- editing handles ----------
def t_rect_handles():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    drag_rect(50, 40, 250, 180)
    assert cv.selected_indices == {0}
    # corner drag: bottom-right -> (300, 220)
    press_at_image(250, 180); move_to_image(280, 200); release_at_image(300, 220)
    app.processEvents()
    approx_points(cv.annotations[0].points, [[50, 40], [300, 40], [300, 220], [50, 220]])
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    approx_points(cv.annotations[0].points, [[50, 40], [250, 40], [250, 180], [50, 180]])
    win.keyPressEvent(key(Qt.Key.Key_Y, CTRL))
    # edge midpoint: top edge (midpoint of 50..300) up to y=20
    press_at_image(175, 40); move_to_image(175, 30); release_at_image(175, 20)
    app.processEvents()
    pts = cv.annotations[0].points
    assert max(p[1] for p in pts) == 220 and min(p[1] for p in pts) == 20, pts
    assert cv.is_rect_polygon(cv.annotations[0]) if hasattr(cv, "is_rect_polygon") else True
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("rectangle handles: corner and edge resize, one undo step each", t_rect_handles)

def t_vertex_drag_and_delete():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    poly = [[30, 30], [120, 20], [140, 100], [40, 120]]
    cv.annotations = [Annotation("poly", [list(p) for p in poly], color="#00ff00")]
    cv._select({0}, primary=0); app.processEvents()
    # drag vertex 2
    press_at_image(140, 100); move_to_image(150, 110); release_at_image(160, 120)
    app.processEvents()
    assert cv.annotations[0].points[2] == [160, 120], cv.annotations[0].points
    assert cv.annotations[0].points[0] == [30, 30]
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    assert cv.annotations[0].points[2] == [140, 100]

    def alt_press(ix, iy):
        wx, wy = cv.image_to_widget(ix, iy); p = QPointF(wx, wy)
        cv.mousePressEvent(QMouseEvent(
            QEvent.Type.MouseButtonPress, p, p, Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.AltModifier))
    alt_press(30, 30)
    app.processEvents()
    assert len(cv.annotations[0].points) == 3, cv.annotations[0].points
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL))
    assert len(cv.annotations[0].points) == 4
    cv.annotations = []; app.processEvents()
check("polygon vertex drag + Alt+click delete, undoable", t_vertex_drag_and_delete)

# ---------- batch workflow ----------
def t_number_key_labels():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    win._label_combo.clear(); win._label_combo.setCurrentIndex(-1)
    for name in ("ERASED", "STAIN", "SCRATCH"):
        win._register_label(name, persist=False)
    win.keyPressEvent(key(Qt.Key.Key_2)); app.processEvents()
    assert win._label_combo.currentText() == "STAIN"
    drag_rect(10, 10, 60, 50)
    assert cv.annotations[-1].label == "STAIN"
    win.keyPressEvent(key(Qt.Key.Key_3)); app.processEvents()
    drag_rect(70, 10, 120, 50)
    assert cv.annotations[-1].label == "SCRATCH"
    win.keyPressEvent(key(Qt.Key.Key_9)); app.processEvents()  # no 9th label: ignored
    assert win._label_combo.currentText() == "SCRATCH"
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("number keys 1..9 switch labels", t_number_key_labels)

def t_progress_and_next_unannotated():
    d = tmp / "progress"; d.mkdir(exist_ok=True)
    for i in range(1, 4):
        make_image(d / f"p{i}.png", 120, 90, "#445566")
    win._open_folder(str(d)); app.processEvents()
    assert win._progress_label.text() == "0 / 3 annotated"
    drag_rect(10, 10, 50, 50)  # annotate p1
    assert win._progress_label.text() == "1 / 3 annotated"
    win._next_image(); app.processEvents()
    assert win._current_index == 1
    win.keyPressEvent(key(Qt.Key.Key_N)); app.processEvents()
    assert win._current_index == 2, win._current_index
    assert cv.annotations == []
    win.keyPressEvent(key(Qt.Key.Key_N, SHIFT)); app.processEvents()
    assert win._current_index == 1, win._current_index
    win._filter_combo.setCurrentIndex(2); app.processEvents()  # annotated only
    assert win._image_list.count() == 1
    win._filter_combo.setCurrentIndex(1); app.processEvents()  # not annotated
    assert win._image_list.count() == 2
    win._filter_combo.setCurrentIndex(0); app.processEvents()
    win._search_edit.setText("p2"); app.processEvents()
    assert win._image_list.count() == 1
    win._search_edit.setText(""); app.processEvents()
check("progress counter, image list filters/search, N / Shift+N jump", t_progress_and_next_unannotated)

def t_broken_json_warns():
    d = tmp / "broken"; d.mkdir(exist_ok=True)
    make_image(d / "ok.png", 100, 80, "#ffffff")
    make_image(d / "bad.png", 100, 80, "#000000")
    (d / "bad.json").write_text("{not valid json")
    win._open_folder(str(d)); app.processEvents()
    # natural order puts bad.png first, so it loads (and fails) immediately
    assert win._current_index == 0
    assert str(d / "bad.png") in win._json_errors
    assert "Could not read bad.json" in win.statusBar().currentMessage()
    assert cv.annotations == []
    assert win._image_items[str(d / "bad.png")].text().startswith("⚠ ")
    win._next_image(); app.processEvents()  # the healthy image is unaffected
    assert cv.annotations == [] and win._json_errors.get(str(d / "ok.png")) is None
    win._prev_image(); app.processEvents()
    # A valid save replaces the broken file without losing the image.
    win._label_combo.setCurrentText("recovered"); app.processEvents()
    drag_rect(5, 5, 40, 40)
    win.keyPressEvent(key(Qt.Key.Key_S, CTRL)); app.processEvents()
    assert json.loads((d / "bad.json").read_text())["shapes"][0]["label"] == "recovered"
check("broken JSON warns, is marked in the list, and save recovers it", t_broken_json_warns)

def t_lock_zoom_navigation():
    d = tmp / "zoomlock"; d.mkdir(exist_ok=True)
    make_image(d / "z1.png", 200, 150, "#ffffff")
    make_image(d / "z2.png", 200, 150, "#000000")
    win._open_folder(str(d)); app.processEvents()
    win._lock_zoom = True
    cv.zoom_by(3.0, cv.image_to_widget(100, 75)); app.processEvents()
    win._next_image(); app.processEvents()
    assert abs(cv.zoom_factor - 3.0) < 1e-9, cv.zoom_factor
    win._lock_zoom = False
    win._prev_image(); app.processEvents()
    assert cv.zoom_factor == 1.0
check("lock zoom keeps the viewport across same-size images", t_lock_zoom_navigation)

def t_labels_txt():
    d = tmp / "labeltxt"; d.mkdir(exist_ok=True)
    make_image(d / "l1.png", 100, 80, "#ffffff")
    (d / "labels.txt").write_text("ERASED\nSTAIN\n")
    win._label_combo.clear(); win._label_combo.setCurrentIndex(-1)
    win._open_folder(str(d)); app.processEvents()
    assert win._label_combo.findText("ERASED") != -1
    assert win._label_combo.findText("STAIN") != -1
    win._register_label("SCRATCH")  # opt-in labels.txt: new label appended
    content = (d / "labels.txt").read_text().splitlines()
    assert "SCRATCH" in content and len(content) == 3, content
check("labels.txt preloads labels and records new ones (opt-in)", t_labels_txt)

def t_polygon_tool():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    # Start from an empty canvas so a click never lands on a shape left over
    # from an earlier test (the polygon tool now selects shapes on click).
    cv.annotations = []
    cv._select(set(), primary=None)
    win._refresh_list()
    win._label_combo.setCurrentText("poly"); app.processEvents()
    win._set_tool("polygon"); app.processEvents()
    assert cv.tool == "polygon"
    # click-to-place vertices, then Enter commits
    for x, y in [(20, 20), (120, 20), (120, 100), (20, 100)]:
        press_at_image(x, y); release_at_image(x, y)
    assert cv._poly_active and len(cv._poly_points) == 4
    cv.keyPressEvent(key(Qt.Key.Key_Return)); app.processEvents()
    assert not cv._poly_active
    assert len(cv.annotations) == 1 and len(cv.annotations[0].points) == 4
    assert cv.annotations[0].label == "poly"
    assert win._list_widget.count() == 1
    # saved as a real polygon (not a bounding rectangle)
    win.keyPressEvent(key(Qt.Key.Key_S, CTRL)); app.processEvents()
    saved = json.loads((tmp / "test.json").read_text())
    assert saved["shapes"][0]["shape_type"] == "polygon"
    assert len(saved["shapes"][0]["points"]) == 4

    # Esc cancels the draft (start outside the committed shape: with the
    # polygon tool, a click on an existing shape selects/moves it).
    for x, y in [(150, 150), (200, 150), (200, 200)]:
        press_at_image(x, y); release_at_image(x, y)
    cv.keyPressEvent(key(Qt.Key.Key_Escape)); app.processEvents()
    assert not cv._poly_active and cv._poly_points == []
    assert len(cv.annotations) == 1

    # Backspace removes the last vertex
    for x, y in [(250, 150), (300, 150), (300, 200)]:
        press_at_image(x, y); release_at_image(x, y)
    cv.keyPressEvent(key(Qt.Key.Key_Backspace))
    assert len(cv._poly_points) == 2
    cv.keyPressEvent(key(Qt.Key.Key_Escape))

    # Double-click finishes
    for x, y in [(30, 180), (80, 180), (80, 230)]:
        press_at_image(x, y); release_at_image(x, y)
    dbl = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        QPointF(*cv.image_to_widget(80, 230)),
        QPointF(*cv.image_to_widget(80, 230)),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    cv.mouseDoubleClickEvent(dbl); app.processEvents()
    assert len(cv.annotations) == 2 and len(cv.annotations[1].points) == 3
    # Finishing by clicking the first vertex also works
    for x, y in [(200, 30), (250, 30), (250, 80), (200, 80), (200, 30)]:
        press_at_image(x, y); release_at_image(x, y)
    app.processEvents()
    assert len(cv.annotations) == 3 and len(cv.annotations[2].points) == 4
    # Undo removes the committed polygon in one step
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL)); app.processEvents()
    assert len(cv.annotations) == 2
    # Switching tool cancels a draft in progress
    press_at_image(300, 200); release_at_image(300, 200)
    assert cv._poly_active
    win.keyPressEvent(key(Qt.Key.Key_R)); app.processEvents()
    assert cv.tool == "rectangle" and not cv._poly_active
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("polygon tool: clicks, Enter/Esc/Backspace/double-click, close on first point", t_polygon_tool)

def t_validate():
    import contextlib, io
    d = tmp / "validate"; d.mkdir(exist_ok=True)
    make_image(d / "v.png", 100, 80, "#ffffff")
    good = {"version": "4.5.6", "flags": {}, "imagePath": "v.png", "imageData": None,
            "imageHeight": 80, "imageWidth": 100,
            "shapes": [{"label": "A", "points": [[1, 1], [9, 1], [9, 9]], "shape_type": "polygon"}]}
    (d / "v.json").write_text(json.dumps(good))
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main_mod.validate_folder(str(d))
    assert code == 0, buffer.getvalue()
    assert "annotation files: 1" in buffer.getvalue()

    bad = dict(good)
    bad["shapes"] = [{"label": "", "points": []}]
    (d / "v.json").write_text(json.dumps(bad))
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main_mod.validate_folder(str(d))
    assert code == 1
    assert "empty label" in buffer.getvalue() and "no points" in buffer.getvalue()

    (d / "v.json").write_text("{broken")
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = main_mod.validate_folder(str(d))
    assert code == 1 and "invalid JSON" in buffer.getvalue()
check("validate_folder reports clean, invalid shapes, invalid JSON", t_validate)

def t_view_aids():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    assert cv.cursor().shape() == Qt.CursorShape.CrossCursor
    # Hide/show annotations (H) is view-only and does not touch the data.
    drag_rect(10, 10, 80, 60)
    assert len(cv.annotations) == 1
    win.keyPressEvent(key(Qt.Key.Key_H)); app.processEvents()
    assert cv._annotations_visible is False
    assert len(cv.annotations) == 1
    win.keyPressEvent(key(Qt.Key.Key_H)); app.processEvents()
    assert cv._annotations_visible is True
    # Brightness nudges are clamped to [-1, 1] and reset with backslash.
    for _ in range(20):
        win.keyPressEvent(key(Qt.Key.Key_BracketRight))
    assert cv._brightness == 1.0
    for _ in range(30):
        win.keyPressEvent(key(Qt.Key.Key_BracketLeft))
    assert cv._brightness == -1.0
    win.keyPressEvent(key(Qt.Key.Key_Backslash)); app.processEvents()
    assert cv._brightness == 0.0
    # Rendering with brightness/hidden annotations must not raise.
    cv.set_brightness(0.5); cv._annotations_visible = False; cv.repaint()
    cv.set_brightness(-0.5); cv.repaint()
    cv.reset_brightness(); cv._annotations_visible = True
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("view aids: crosshair cursor, hide annotations, brightness clamp/reset", t_view_aids)

def t_contrast_view_aid():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    assert cv._contrast == 1.0
    win.keyPressEvent(key(Qt.Key.Key_BraceRight)); app.processEvents()
    assert cv._contrast > 1.0
    for _ in range(40):
        win.keyPressEvent(key(Qt.Key.Key_BraceRight))
    assert cv._contrast == 5.0
    for _ in range(60):
        win.keyPressEvent(key(Qt.Key.Key_BraceLeft))
    assert abs(cv._contrast - 0.2) < 1e-9
    win.keyPressEvent(key(Qt.Key.Key_Backslash, CTRL)); app.processEvents()
    assert cv._contrast == 1.0
    # Pixel-level LUT transform (gain 1.5 around mid-grey 128).
    pm = QPixmap(20, 20); pm.fill(QColor(100, 60, 200))
    cv._pixmap = pm; cv._image_size = (20, 20); cv._image_path = "x"
    cv._contrast = 1.0; cv._scaled_pixmap = None; cv._scaled_size = None
    cv._fit_to_view(); app.processEvents()
    center = (cv._scaled_pixmap.width() // 2, cv._scaled_pixmap.height() // 2)
    base = cv._scaled_pixmap.toImage().pixelColor(*center)
    assert (base.red(), base.green(), base.blue()) == (100, 60, 200)
    cv.set_contrast(1.5); cv._apply_contrast()
    got = cv._contrast_pixmap.toImage().pixelColor(*center)
    assert (got.red(), got.green(), got.blue()) == (86, 26, 236), (
        got.red(), got.green(), got.blue())
    # The cached transform is dropped when the display copy changes (zoom).
    cv.zoom_by(1.15)
    assert cv._contrast_key is None
    cv.reset_contrast(); cv.repaint()
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("contrast aid: keys clamp/reset, exact LUT, cache invalidation", t_contrast_view_aid)

def t_save_failure_does_not_trap_navigation():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    drag_rect(10, 10, 60, 50)
    assert win._is_dirty()
    with mock.patch.object(win, "_write_annotations_json", side_effect=OSError("read-only")), \
         mock.patch.object(main_mod.QMessageBox, "warning"):
        # Navigation must continue; edits stay in memory and remain dirty.
        assert win._prepare_to_leave() is True
        assert win._is_dirty()
        # Closing must block, so a failed save can't silently lose work.
        assert win._prepare_to_leave(for_close=True) is False
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("read-only save failure keeps working but blocks close", t_save_failure_does_not_trap_navigation)

def t_empty_folder_and_bad_image():
    d = tmp / "emptyfolder"; d.mkdir(exist_ok=True)
    with mock.patch.object(main_mod.QMessageBox, "warning"):
        win._open_folder(str(d)); app.processEvents()
    assert win._image_files == []
    win._next_image(); win._prev_image()  # no crash

    bad = tmp / "corrupt.png"
    bad.write_bytes(b"this is not an image")
    with mock.patch.object(main_mod.QMessageBox, "warning"):
        win._open_image(str(bad)); app.processEvents()
    # A failed load must not leave the previous image visible.
    assert cv.image_size == (0, 0) and cv.image_path == ""
    assert cv.annotations == []
check("empty folder and corrupt image do not crash", t_empty_folder_and_bad_image)

def t_export_coco_yolo():
    d = tmp / "export"; d.mkdir(exist_ok=True)
    make_image(d / "a.png", 100, 80, "#ffffff")
    make_image(d / "b.png", 200, 100, "#000000")
    (d / "a.json").write_text(json.dumps({
        "version": "4.5.6", "flags": {}, "imagePath": "a.png", "imageData": None,
        "imageHeight": 80, "imageWidth": 100,
        "shapes": [{
            "label": "cat", "shape_type": "polygon",
            "points": [[10, 10], [50, 10], [50, 40], [10, 40]],
        }],
    }))
    out_json = tmp / "out" / "coco.json"
    assert main_mod.export_coco(str(d), str(out_json)) == 0
    coco = json.loads(out_json.read_text())
    assert len(coco["images"]) == 2 and len(coco["annotations"]) == 1
    assert coco["categories"] == [{"id": 1, "name": "cat"}]
    ann = coco["annotations"][0]
    assert ann["bbox"] == [10, 10, 40, 30] and ann["area"] == 1200
    assert ann["segmentation"] == [[10, 10, 50, 10, 50, 40, 10, 40]]

    out_dir = tmp / "out_yolo"
    assert main_mod.export_yolo(str(d), str(out_dir)) == 0
    assert (out_dir / "classes.txt").read_text().strip() == "cat"
    line = (out_dir / "a.txt").read_text().strip()
    assert line == "0 0.300000 0.312500 0.400000 0.375000", line
    assert (out_dir / "b.txt").read_text() == ""  # unannotated image -> empty file

    # Same export via the GUI menu uses the currently open folder.
    win._open_folder(str(d)); app.processEvents()
    gui_coco = tmp / "out" / "gui_coco.json"
    with mock.patch.object(
        main_mod.QFileDialog, "getSaveFileName", return_value=(str(gui_coco), "")
    ):
        win._export_coco()
    assert gui_coco.exists()
    assert "COCO export" in win.statusBar().currentMessage()
    gui_yolo = tmp / "out_gui_yolo"
    with mock.patch.object(
        main_mod.QFileDialog, "getExistingDirectory", return_value=str(gui_yolo)
    ):
        win._export_yolo()
    assert (gui_yolo / "classes.txt").exists()
check("export: COCO (bbox/area/segmentation) and YOLO (normalized cx cy w h)", t_export_coco_yolo)

def t_flags_text_roundtrip():
    f = main_mod._text_to_flags
    assert f("") == {}
    assert f("occluded=true\nscore=3\nratio=0.5\nnote=text\n# comment\n") == {
        "occluded": True, "score": 3, "ratio": 0.5, "note": "text",
    }
    assert f('{"occluded": true, "n": 2}') == {"occluded": True, "n": 2}
    assert main_mod._flags_to_text({"a": True, "b": 2, "c": "x"}) == "a=true\nb=2\nc=x"
    for bad in ("broken", "=nokey", "{not json"):
        try:
            f(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"malformed flags not rejected: {bad!r}")
check("flags text <-> dict parsing (bool/int/float/JSON + errors)", t_flags_text_roundtrip)

def t_shape_properties_apply():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    drag_rect(10, 10, 60, 50)
    drag_rect(80, 10, 130, 50)
    cv._select({0, 1}, primary=0)
    assert len(cv.annotations) == 2 and not cv.annotations[0].flags

    class FakeDialog:
        def __init__(self, parent, shapes):
            assert len(shapes) == 2  # multi-selection is passed through

        def exec(self):
            return main_mod.QDialog.DialogCode.Accepted

        def values(self):
            return ("scratch region", 7, {"occluded": True, "score": 3})

    with mock.patch.object(main_mod, "ShapePropertiesDialog", FakeDialog):
        win.keyPressEvent(key(Qt.Key.Key_E, CTRL)); app.processEvents()
    for ann in cv.annotations:
        assert ann.description == "scratch region"
        assert ann.group_id == 7
        assert ann.flags == {"occluded": True, "score": 3}
    assert win._is_dirty()
    row = win._list_widget.item(0).text()
    assert "✎" in row and "⚑" in row and "#7" in row, row
    # One undo step reverts all selected shapes.
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL)); app.processEvents()
    assert all(a.description == "" and a.group_id is None and not a.flags
               for a in cv.annotations)
    win.keyPressEvent(key(Qt.Key.Key_Y, CTRL)); app.processEvents()
    assert all(a.description == "scratch region" for a in cv.annotations)

    # The metadata survives the lossless save into LabelMe JSON.
    win.keyPressEvent(key(Qt.Key.Key_S, CTRL)); app.processEvents()
    saved = json.loads((tmp / "test.json").read_text())
    assert saved["shapes"][0]["description"] == "scratch region"
    assert saved["shapes"][0]["group_id"] == 7
    assert saved["shapes"][0]["flags"] == {"occluded": True, "score": 3}

    # No selection: inform, do not crash.
    cv._select(set(), primary=None)
    with mock.patch.object(main_mod.QMessageBox, "information") as info:
        win.keyPressEvent(key(Qt.Key.Key_E, CTRL)); app.processEvents()
    assert info.called
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("shape properties: edit selected, list marks, undo, lossless save", t_shape_properties_apply)

def t_shape_properties_dialog_widget():
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    drag_rect(10, 10, 60, 50)
    ann = cv.annotations[0]
    ann.description, ann.group_id, ann.flags = "old", 2, {"a": True}
    dlg = main_mod.ShapePropertiesDialog(win, [ann])
    # Fields are prefilled from the shape.
    assert dlg.description_edit.toPlainText() == "old"
    assert dlg.group_edit.text() == "2"
    assert dlg.flags_edit.toPlainText() == "a=true"
    dlg.description_edit.setPlainText("new")
    dlg.group_edit.setText("")
    dlg.flags_edit.setPlainText("occluded=false\nn=4")
    dlg._try_accept()
    assert dlg.result() == main_mod.QDialog.DialogCode.Accepted
    assert dlg.values() == ("new", None, {"occluded": False, "n": 4})
    # Bad flags keep the editor open instead of discarding the input.
    dlg2 = main_mod.ShapePropertiesDialog(win, [ann])
    dlg2.flags_edit.setPlainText("broken")
    with mock.patch.object(main_mod.QMessageBox, "warning") as warn:
        dlg2._try_accept()
    assert warn.called
    assert dlg2.result() != main_mod.QDialog.DialogCode.Accepted
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("shape properties dialog widget prefill/validate", t_shape_properties_dialog_widget)

def t_open_buttons_and_menu():
    # Regression: QPushButton.clicked / QAction.triggered pass a bool
    # "checked" argument.  Optional path parameters must ignore it instead
    # of treating False as a filename and silently doing nothing.
    d = tmp / "openbtn"; d.mkdir(exist_ok=True)
    make_image(d / "one.png", 120, 90, "#ffffff")
    btn_folder = next(
        b for b in win.findChildren(main_mod.QPushButton) if b.text() == "Open Folder"
    )
    with mock.patch.object(
        main_mod.QFileDialog, "getExistingDirectory", return_value=str(d)
    ) as dlg:
        btn_folder.click(); app.processEvents()
    assert dlg.called
    assert [p.name for p in win._image_files] == ["one.png"]

    btn_open = next(
        b for b in win.findChildren(main_mod.QPushButton) if b.text() == "Open Image"
    )
    with mock.patch.object(
        main_mod.QFileDialog, "getOpenFileName", return_value=(str(IMG), "")
    ) as dlg2:
        btn_open.click(); app.processEvents()
    assert dlg2.called and cv.image_path == str(IMG)

    # The raw bool the signals deliver (and menu actions deliver) must ask too.
    with mock.patch.object(
        main_mod.QFileDialog, "getExistingDirectory", return_value=str(d)
    ) as dlg3:
        win._open_folder(False)
    assert dlg3.called
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("Open Image/Folder buttons ignore the signal's checked bool", t_open_buttons_and_menu)

def t_polygon_tool_still_selects_and_moves():
    # Regression: with the polygon tool active, clicking inside an existing
    # shape must select/drag it instead of placing a new vertex.
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
    cv.set_tool("polygon")
    cv.annotations = [Annotation("tri", [[100, 100], [250, 100], [175, 220]])]
    cv._select(set(), primary=None); app.processEvents()
    before = [list(p) for p in cv.annotations[0].points]
    drag_rect(175, 140, 205, 170)
    assert cv.selected_indices == {0}, cv.selected_indices
    assert cv.annotations[0].points != before, "shape did not move"
    assert not cv._poly_active

    # A plain click also selects and does not start a polygon draft.
    cv._select(set(), primary=None); app.processEvents()
    press_at_image(175, 170); release_at_image(175, 170); app.processEvents()
    assert cv.selected_indices == {0} and not cv._poly_active

    # Empty space still begins a polygon draft.
    press_at_image(20, 20); move_to_image(40, 20); release_at_image(40, 20)
    app.processEvents()
    assert cv._poly_active and len(cv._poly_points) == 1, cv._poly_points
    cv._cancel_polygon()

    # Shift+click over a shape forces a vertex (draw on top of it).
    cv._select(set(), primary=None); app.processEvents()
    cv.mousePressEvent(
        QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(*cv.image_to_widget(175, 140)),
            QPointF(*cv.image_to_widget(175, 140)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            SHIFT,
        )
    )
    app.processEvents()
    assert cv._poly_active and len(cv._poly_points) == 1
    cv._cancel_polygon()

    # Vertex handles are draggable while the polygon tool is active too.
    cv._select({0}, primary=0); app.processEvents()
    before = [list(p) for p in cv.annotations[0].points]
    drag_rect(205, 250, 230, 290)
    assert [list(p) for p in cv.annotations[0].points] != before
    assert abs(cv.annotations[0].points[2][0] - 230) < 1 and abs(
        cv.annotations[0].points[2][1] - 290
    ) < 1, cv.annotations[0].points
    cv.set_tool("rectangle")
    win._open_image(str(IMG)); app.processEvents()
    (tmp / "test.json").unlink(missing_ok=True)
check("polygon tool still selects/moves shapes; Shift draws on top",
      t_polygon_tool_still_selects_and_moves)

def t_ai_model_detects_synthetic_defect():
    ok = tmp / "ai_ok_samples"
    ok.mkdir(exist_ok=True)
    for i in range(4):
        pm = QPixmap(200, 150); pm.fill(QColor("#909090"))
        painter = QPainter(pm); painter.setPen(QColor("#606060"))
        for x in range(0, 200, 25):
            painter.drawLine(x, 0, x, 150)
        painter.end()
        assert pm.save(str(ok / f"ok{i}.png"), "PNG")
    defect = tmp / "ai_defect.png"
    pm = QPixmap(200, 150); pm.fill(QColor("#909090"))
    painter = QPainter(pm); painter.setPen(QColor("#606060"))
    for x in range(0, 200, 25):
        painter.drawLine(x, 0, x, 150)
    painter.fillRect(60, 40, 60, 60, QColor("#101010"))
    painter.end(); assert pm.save(str(defect), "PNG")

    model = ai_model.OKSampleModel()
    info = model.train(ok)
    assert info["used"] == 4 and model.ready, info
    assert (model.width, model.height) == (200, 150)
    suggestions = model.detect(defect)
    assert len(suggestions) == 1, suggestions
    x1, y1, x2, y2 = suggestions[0].box
    assert x1 <= 61 and y1 <= 41 and x2 >= 119 and y2 >= 99, suggestions[0].box
    assert suggestions[0].score > 3.5
    assert suggestions[0].as_flags()["ai"] is True
    # A known-good sample must be clean.
    assert model.detect(ok / "ok0.png") == []
    # Higher threshold can only reduce detections.
    assert len(model.detect(defect, sigma=5000.0)) == 0
    # Bad folders are rejected with a user message.
    empty = tmp / "ai_empty"; empty.mkdir(exist_ok=True)
    for bad in (empty, tmp / "does_not_exist"):
        try:
            ai_model.OKSampleModel().train(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"empty/missing folder not rejected: {bad}")
check("AI model: learns OK samples, finds one NG blob, ignores OK images",
      t_ai_model_detects_synthetic_defect)

def t_ai_check_flow():
    ok = tmp / "ai_ok_samples"
    defect = tmp / "ai_defect.png"
    (tmp / "ai_defect.json").unlink(missing_ok=True)
    win._ai_weights = ""
    win._ai_config = ""
    win._settings.remove("ai_folder")
    win._settings.remove("ai_model_path")
    win._ai_model = ai_model.OKSampleModel()
    win._update_ai_status()
    assert "No AI model" in win._ai_status_label.text()

    with mock.patch.object(
        main_mod.QFileDialog, "getExistingDirectory", return_value=str(ok)
    ) as dialog:
        win._choose_ai_samples(False)  # QPushButton passes a bool
    assert dialog.called
    assert win._ai_model.ready and win._ai_model.sample_count == 4
    assert "OK model: 4 images" in win._ai_status_label.text()

    win._open_image(str(defect)); app.processEvents()
    cv.annotations = []; win._refresh_list(); app.processEvents()
    before = len(cv.annotations)
    win._ai_check(); app.processEvents()
    assert len(cv.annotations) == before + 1
    ann = cv.annotations[-1]
    assert ann.label == "NG"
    assert ann.description.startswith("AI suggested NG")
    assert ann.flags.get("ai") is True and ann.flags.get("score", 0) > 3.5
    assert 0 in cv.selected_indices or cv.selected_index == 0
    assert win._is_dirty()
    assert "AI Check: 1 NG" in win.statusBar().currentMessage()

    # Undo/redo is a single step, and the suggestion saves losslessly.
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL)); app.processEvents()
    assert len(cv.annotations) == 0
    win.keyPressEvent(key(Qt.Key.Key_Y, CTRL)); app.processEvents()
    assert len(cv.annotations) == 1
    win.keyPressEvent(key(Qt.Key.Key_S, CTRL)); app.processEvents()
    saved = json.loads((tmp / "ai_defect.json").read_text())
    assert saved["shapes"][0]["label"] == "NG"
    assert saved["shapes"][0]["flags"]["ai"] is True
    assert saved["shapes"][0]["flags"]["score"] > 3.5

    # A threshold change is persisted and reflected in the status text.
    with mock.patch.object(
        main_mod.QInputDialog, "getDouble", return_value=(5.0, True)
    ):
        win._ai_sensitivity()
    assert win._ai_sigma == 5.0
    assert "5.0σ" in win._ai_status_label.text()

    # Without a model/folder, AI Check explains what to do instead of crashing.
    win._clear_ai_model()
    win._settings.remove("ai_folder")
    with mock.patch.object(main_mod.QMessageBox, "information") as info:
        win._ai_check()
    assert info.called

    win._open_image(str(IMG)); app.processEvents()
    (tmp / "ai_defect.json").unlink(missing_ok=True)
    (tmp / "test.json").unlink(missing_ok=True)
    win._ai_sigma = 3.5
    win._settings.setValue("ai_sigma", 3.5)
check("AI Check: set OK folder, suggest NG, undo, save, sensitivity, no-model",
      t_ai_check_flow)

def t_ai_model_backend():
    defect = tmp / "ai_defect.png"
    weights = tmp / "fake_model.pth"
    weights.write_bytes(b"fake")
    win._ai_weights = str(weights)
    win._ai_python = sys.executable
    win._ai_config = ""
    win._ai_score = 0.5
    win._ai_classes = "ERASED,SCRATCH,STAIN"
    win._update_ai_status()
    assert "fake_model.pth" in win._ai_status_label.text()
    assert win._ai_model_configured()

    win._open_image(str(defect)); app.processEvents()
    cv.annotations = []; win._refresh_list(); app.processEvents()
    payload = {
        "ok": True,
        "width": 200,
        "height": 150,
        "instances": [
            {"label": "ERASED", "score": 0.93,
             "points": [[10, 10], [60, 10], [60, 40], [10, 40]]},
            {"label": "STAIN", "score": 0.71,
             "points": [[100, 80], [120, 80], [120, 100], [100, 100]]},
        ],
    }

    captured = {}

    def make_popen(payload_obj, returncode=0, capture=False):
        class _FakePopen:
            def __init__(self, cmd, **kwargs):
                if capture:
                    captured["argv"] = list(cmd)
                self.returncode = returncode

            def communicate(self, timeout=None):
                return json.dumps(payload_obj), ""

            def kill(self):
                pass

        return _FakePopen

    def run_ai(payload_obj, returncode=0):
        with mock.patch.object(
            main_mod.subprocess,
            "Popen",
            make_popen(payload_obj, returncode),
        ):
            win._ai_check()

    with mock.patch.object(
        main_mod.subprocess, "Popen", make_popen(payload, capture=True)
    ):
        win._ai_check()
    assert "argv" in captured
    argv = captured["argv"]
    assert str(weights) in argv and "--weights" in argv
    assert "--score" in argv and "--classes" in argv
    assert len(cv.annotations) == 2
    assert [a.label for a in cv.annotations] == ["ERASED", "STAIN"]
    assert cv.annotations[0].flags == {"ai": True, "score": 0.93}
    assert cv.annotations[1].flags["score"] == 0.71

    # AI shapes use a dedicated bright palette + dashed outline, so they stay
    # visually distinct from a manual shape that happens to share the label.
    erased, stain = cv.annotations[0], cv.annotations[1]
    manual = Annotation(
        label="ERASED",
        points=[[0, 0], [10, 0], [10, 10]],
        color=cv.color_for_label("ERASED"),
    )
    assert cv._is_ai(erased) and not cv._is_ai(manual)
    assert cv.shape_color(erased) == cv.ai_color_for_label(erased.label)
    assert cv.shape_color(erased) != cv.color_for_label(erased.label)
    assert cv.ai_color_for_label("ERASED") != cv.ai_color_for_label("STAIN")
    # Manual shapes keep the old canonical per-label colour, solid outline.
    assert cv.shape_color(manual) == cv.color_for_label("ERASED")
    assert cv.shape_color(manual) != cv.shape_color(erased)
    assert cv._pen_for(cv.shape_color(erased), False, True).style() == Qt.PenStyle.DashLine
    assert cv._pen_for(cv.shape_color(manual), False).style() == Qt.PenStyle.SolidLine
    # The AI palette is unique, disjoint from _PALETTE, and always bright.
    ai_palette = ImageCanvas._AI_PALETTE
    assert len(set(ai_palette)) == len(ai_palette)
    manual_palette = set(ImageCanvas._PALETTE)
    for hexcolor in ai_palette:
        assert hexcolor not in manual_palette
        c = QColor(hexcolor)
        chans = [c.red(), c.green(), c.blue()]
        assert max(chans) >= 240, hexcolor
        assert max(chans) - min(chans) >= 60, hexcolor
    # Label text on the chip must contrast with the chip fill.  The colour is
    # picked by max contrast (not a luminance threshold), so every palette
    # colour must clear the 4.5:1 minimum for 9pt text.
    def relative_luminance(hexcolor):
        col = QColor(hexcolor)
        linear = [
            v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
            for v in (col.redF(), col.greenF(), col.blueF())
        ]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    def contrast_ratio(hex_a, hex_b):
        la, lb = relative_luminance(hex_a), relative_luminance(hex_b)
        return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

    manual_palette_list = list(ImageCanvas._PALETTE)
    assert len(manual_palette_list) == 20
    for hexcolor in list(ai_palette) + manual_palette_list:
        chip_text = cv.text_color_for(hexcolor)
        assert chip_text in ("#000000", "#ffffff"), (hexcolor, chip_text)
        ratio = contrast_ratio(hexcolor, chip_text)
        assert ratio >= 4.5, (hexcolor, chip_text, round(ratio, 2))
    assert cv.text_color_for("#fff200") == "#000000"   # bright AI yellow
    assert cv.text_color_for("#00e5ff") == "#000000"   # bright AI cyan
    assert cv.text_color_for("#000000") == "#ffffff"   # dark manual black
    assert cv.text_color_for("#336699") == "#ffffff"   # dark manual blue
    # Mid-luminance red (#e41a1c, L~0.172) is actually more readable with
    # white text; the old 0.15 threshold wrongly chose dark and scored ~4.0:1.
    assert cv.text_color_for("#e41a1c") == "#ffffff"
    for bad in ("not-a-color", ""):
        assert cv.text_color_for(bad) == "#ffffff"     # invalid -> safe

    # Visual headless check: a white image plus an AI chip must still show
    # dark glyph pixels.  The old always-white text rendered nothing here.
    white = make_image(tmp / "label_chip_white.png", 400, 300, "#ffffff")
    chip_cv = ImageCanvas()
    chip_cv.resize(400, 300)
    chip_cv.load_image(str(white))
    chip_cv.annotations = [Annotation(
        label="AIX",
        points=[[50, 50], [200, 50], [200, 150], [50, 150]],
        flags={"ai": True},
    )]
    shot = QImage(400, 300, QImage.Format.Format_RGB32)
    shot.fill(QColor("#ffffff"))
    shot_painter = QPainter(shot)
    chip_cv.render(shot_painter)
    shot_painter.end()
    dark_px = chip_px = 0
    for y in range(20, 70):          # around the chip at image y=50
        for x in range(40, 200):      # label starts at image x=50
            c = shot.pixelColor(x, y)
            if (c.red() + c.green() + c.blue()) / 3 < 100:
                dark_px += 1
            if c.red() < 120 and c.green() > 200 and c.blue() > 200:
                chip_px += 1
    assert dark_px >= 10, dark_px
    assert chip_px >= 10, chip_px
    chip_cv.deleteLater()
    assert "ERASED 1, STAIN 1" in win.statusBar().currentMessage()
    assert win._is_dirty()

    # One undo step removes every AI suggestion.
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL)); app.processEvents()
    assert len(cv.annotations) == 0

    # Re-running replaces previous AI suggestions instead of stacking them.
    run_ai(payload)
    assert len(cv.annotations) == 2
    one = dict(payload)
    one["instances"] = payload["instances"][:1]
    run_ai(one)
    assert len(cv.annotations) == 1 and cv.annotations[0].label == "ERASED"

    # A clean scan removes stale AI suggestions.
    run_ai({"ok": True, "instances": []})
    assert len(cv.annotations) == 0
    assert "previous AI suggestions removed" in win.statusBar().currentMessage()

    # A backend error is reported, not crashes, and adds nothing.
    with mock.patch.object(
        main_mod.subprocess,
        "Popen",
        make_popen({"ok": False, "error": "boom"}, returncode=1),
    ):
        with mock.patch.object(main_mod.QMessageBox, "warning") as warn:
            win._ai_check()
    assert warn.called
    assert len(cv.annotations) == 0

    # An empty result is a clean image.
    run_ai({"ok": True, "instances": []})
    assert "looks OK" in win.statusBar().currentMessage()

    # A model threshold can be edited and is used for the next run.
    with mock.patch.object(
        main_mod.QInputDialog, "getDouble", return_value=(0.8, True)
    ):
        win._ai_sensitivity()
    assert abs(win._ai_score - 0.8) < 1e-9
    assert "0.80" in win._ai_status_label.text()

    win._ai_weights = ""
    win._ai_config = ""
    win._ai_python = ""
    weights.unlink(missing_ok=True)
    (tmp / "ai_defect.json").unlink(missing_ok=True)
    win._ai_score = 0.5
    win._settings.setValue("ai_score", 0.5)
    win._open_image(str(IMG)); app.processEvents()
check("AI model backend: checkpoint scan, parse suggestions, undo, errors",
      t_ai_model_backend)


def t_per_class_thresholds():
    win._ai_score = 0.5
    win._ai_thresholds = {"ERASED": 0.9, "SCRATCH": 0.3}
    inst = [
        {"label": "ERASED", "score": 0.80, "points": [[0, 0], [1, 0], [1, 1]]},
        {"label": "ERASED", "score": 0.95, "points": [[0, 0], [2, 0], [2, 2]]},
        {"label": "SCRATCH", "score": 0.40, "points": [[0, 0], [3, 0], [3, 3]]},
        {"label": "STAIN", "score": 0.40, "points": [[0, 0], [4, 0], [4, 4]]},
    ]
    cleaned = win._clean_ai_instances(inst)
    # ERASED 0.80 is below its 0.90 floor; STAIN falls back to 0.50.
    assert [c[0] for c in cleaned] == ["ERASED", "SCRATCH"]
    assert cleaned[0][2] == 0.95
    assert win._ai_threshold_for("STAIN") == 0.5
    assert abs(win._ai_floor() - 0.3) < 1e-9
    # Persistence round-trip (the dialog writes this JSON string).
    win._settings.setValue("ai_thresholds", json.dumps({"A": 0.7}))
    assert win._load_ai_thresholds() == {"A": 0.7}
    win._settings.remove("ai_thresholds")
    win._ai_thresholds = {}
    win._ai_score = 0.5
check("per-class thresholds filter instances and persist", t_per_class_thresholds)


def t_threshold_hot_reload():
    win._open_image(str(IMG)); app.processEvents()
    win._canvas.annotations = []
    win._refresh_list(); app.processEvents()
    win._ai_score = 0.5
    win._ai_thresholds = {}
    win._ai_cache = {}
    raw = [
        {"label": "ERASED", "score": 0.90,
         "points": [[10, 10], [40, 10], [40, 40], [10, 40]]},
        {"label": "ERASED", "score": 0.60,
         "points": [[50, 50], [80, 50], [80, 80], [50, 80]]},
    ]
    # The backend always runs at the fixed low floor; changing a class
    # threshold must not change the cache identity (no re-inference).
    win._ai_python = sys.executable
    win._ai_weights = str(tmp / "hot.pth")
    win._ai_config = ""
    win._ai_classes = "ERASED,SCRATCH,STAIN"
    cache_key = win._ai_cache_key(win._current_image_path)
    win._ai_cache[cache_key] = raw

    cmd = win._ai_command_for(IMG)
    assert cmd[cmd.index("--score") + 1] == "0.050"
    win._ai_thresholds = {"ERASED": 0.8}
    assert win._ai_cache_key(win._current_image_path) == cache_key

    assert win._reapply_ai_thresholds_live() is True
    assert [a.label for a in win._canvas.annotations] == ["ERASED"]
    assert win._canvas.annotations[0].flags["score"] == 0.9

    # Lowering the floor restores the cached 0.60 candidate instantly.
    win._ai_thresholds = {"ERASED": 0.5}
    assert win._reapply_ai_thresholds_live() is True
    assert len(win._canvas.annotations) == 2

    # Raising it above both removes every AI shape (one undo step).
    win._ai_thresholds = {"ERASED": 0.95}
    assert win._reapply_ai_thresholds_live() is True
    assert win._canvas.annotations == []
    win.keyPressEvent(key(Qt.Key.Key_Z, CTRL)); app.processEvents()
    assert len(win._canvas.annotations) == 2

    # No cache and no AI shapes: nothing to do.
    win._ai_cache = {}
    win._canvas.annotations = []
    assert win._reapply_ai_thresholds_live() is False

    win._ai_thresholds = {}
    win._ai_score = 0.5
    win._ai_weights = ""
    win._ai_python = ""
    win._open_image(str(IMG)); app.processEvents()
check("threshold changes hot-reload cached AI suggestions", t_threshold_hot_reload)


def t_zoom_to_selection():
    win._open_image(str(BIG)); app.processEvents()
    cv.annotations = [Annotation("a", [[100, 100], [300, 100], [300, 200], [100, 200]])]
    cv._select({0}, primary=0)
    cv.reset_zoom(); app.processEvents()
    before = cv.zoom_factor
    assert cv.zoom_to_selection() is True
    assert cv.zoom_factor > before
    cv._select(set())
    assert cv.zoom_to_selection() is False
    win._open_image(str(IMG)); app.processEvents()
check("zoom to selection (F) fits the selected shape", t_zoom_to_selection)


def t_validation_extra_checks():
    import contextlib, io
    d = tmp / "val_extra"
    d.mkdir(exist_ok=True)
    make_image(d / "a.png", 100, 100)
    plain = {"shape_type": "polygon", "group_id": None,
             "description": "", "flags": {}, "mask": None}
    shapes = [
        dict(plain, label="X", points=[[10, 10], [40, 10], [40, 40], [10, 40]]),
        dict(plain, label="X", points=[[10, 10], [40, 10], [40, 40], [10, 40]]),
        dict(plain, label="Y", points=[[50, 50], [50, 50], [50, 50]]),
        dict(plain, label="Z", points=[[0, 0], [80, 80], [80, 0], [0, 80]]),
    ]
    (d / "a.json").write_text(json.dumps({
        "version": "4.5.6", "flags": {}, "imagePath": "a.png",
        "imageData": None, "imageHeight": 100, "imageWidth": 100,
        "shapes": shapes,
    }), encoding="utf-8")
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = main_mod.validate_folder(str(d))
    text = buf.getvalue()
    assert code == 0  # warnings, not errors
    assert "duplicate of shape" in text
    assert "zero area" in text
    assert "self-intersecting" in text
check("validation flags duplicates, zero-area and self-intersections",
      t_validation_extra_checks)


def t_yolo_seg_export():
    import contextlib, io
    d = tmp / "seg_src"
    d.mkdir(exist_ok=True)
    make_image(d / "a.png", 200, 100)
    (d / "a.json").write_text(json.dumps({
        "version": "4.5.6", "flags": {}, "imagePath": "a.png",
        "imageData": None, "imageHeight": 100, "imageWidth": 200,
        "shapes": [{
            "label": "ERASED",
            "points": [[0, 0], [200, 0], [200, 100], [0, 100]],
            "shape_type": "polygon", "group_id": None,
            "description": "", "flags": {}, "mask": None,
        }],
    }), encoding="utf-8")
    out = tmp / "seg_out"
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert main_mod.export_yolo_seg(str(d), str(out)) == 0
    line = (out / "a.txt").read_text().strip()
    vals = [float(v) for v in line.split()[1:]]
    assert line.split()[0] == "0"
    assert len(vals) == 8
    assert vals[0] == 0.0 and vals[2] == 1.0 and vals[3] == 0.0
    assert vals[5] == 1.0  # bottom edge normalised
    assert (out / "classes.txt").read_text().strip() == "ERASED"
check("YOLO segmentation export writes normalised polygons", t_yolo_seg_export)


def t_dark_mode_and_last_folder():
    win._set_dark_mode(False)
    assert win.styleSheet() == ""
    win._set_dark_mode(True)
    assert win.styleSheet() != ""
    assert win._settings.value("dark_mode", type=bool) is True
    win._set_dark_mode(False)
    assert win.styleSheet() == ""

    d = tmp / "reopen"
    d.mkdir(exist_ok=True)
    make_image(d / "a.png", 60, 60)
    with mock.patch.object(main_mod.QFileDialog, "getExistingDirectory",
                           return_value=str(d)):
        win._open_folder()
    assert win._settings.value("last_folder", type=str) == str(d)
    # Reopen uses the stored folder (no dialog needed).
    win._image_files = []
    win._reopen_last_folder(); app.processEvents()
    assert Path(win._current_image_path).name == "a.png"
check("dark mode toggles stylesheet; last folder reopens", t_dark_mode_and_last_folder)


def t_batch_ai_folder():
    d = tmp / "batch_ai"
    d.mkdir(exist_ok=True)
    for name in ("a.png", "b.png"):
        make_image(d / name, 200, 100)
    weights = tmp / "batch_model.pth"
    weights.write_bytes(b"x")
    win._ai_weights = str(weights)
    win._ai_python = sys.executable
    win._ai_config = ""
    win._ai_classes = "ERASED,SCRATCH,STAIN"
    win._ai_score = 0.5
    win._ai_thresholds = {}
    win._ai_cache = {}
    win._open_folder(str(d)); app.processEvents()

    payload = {"ok": True, "instances": [{
        "label": "ERASED", "score": 0.9,
        "points": [[10, 10], [50, 10], [50, 40], [10, 40]],
    }]}

    def make(payload_obj):
        class P:
            def __init__(self, cmd, **kw):
                self.returncode = 0
            def communicate(self, timeout=None):
                return json.dumps(payload_obj), ""
            def kill(self):
                pass
        return P

    with mock.patch.object(main_mod.subprocess, "Popen", make(payload)):
        with mock.patch.object(
            main_mod.QMessageBox, "question",
            return_value=main_mod.QMessageBox.StandardButton.Yes,
        ), mock.patch.object(main_mod.QMessageBox, "information"):
            win._ai_check_folder()

    for name in ("a", "b"):
        data = json.loads((d / f"{name}.json").read_text(encoding="utf-8"))
        assert [s["label"] for s in data["shapes"]] == ["ERASED"]
        assert data["shapes"][0]["flags"]["ai"] is True
    assert win._ai_cache  # results cached for revisits
    win._ai_weights = ""
    win._ai_python = ""
    win._ai_cache = {}
    win._open_image(str(IMG)); app.processEvents()
check("AI Check Folder scans every image and saves siblings", t_batch_ai_folder)

print("\n=== SUMMARY ===")
passed=sum(1 for _,s,_ in results if s=="PASS")
for n,s,e in results: print(f"{s:4} {n}" + (f"  -> {e}" if e else ""))
print(f"\n{passed}/{len(results)} passed")
win.close()
sys.exit(0 if passed==len(results) else 1)
