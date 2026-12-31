"""Real-window test of the animation and app flow, with its own data folder."""
import os, sys, tempfile, time
from pathlib import Path
tmp = Path(tempfile.mkdtemp(prefix="fs-gui-"))
os.environ["FILESHELF_HOME"] = str(tmp / "home")
installed = Path.home() / ".fileshelf" / "tools"  # converters the app downloaded itself
if installed.is_dir() and sys.platform != "win32":
    (tmp / "home").mkdir(); (tmp / "home" / "tools").symlink_to(installed)
bare = bool(os.environ.get("FILESHELF_BARE"))  # run before any converters are installed
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
OUT = tmp
from PySide6.QtCore import QSettings, QMimeData, QPointF, QRect, QRectF, Qt, QUrl
from PySide6.QtGui import QColor, QDropEvent, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QSystemTrayIcon, QMessageBox
import animation, converters, storage, shelf_window
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
loader = SourceFileLoader("fileshelf", str(Path(__file__).resolve().parents[1] / "fileshelf.pyw"))
fileshelf = module_from_spec(spec_from_loader("fileshelf", loader)); loader.exec_module(fileshelf)
from make_icon import make_icon
QSettings.setDefaultFormat(QSettings.Format.IniFormat)
QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp / "prefs"))
app = QApplication([])
fails = []
def check(name, ok, info=""):
    print("ok  " if ok else "FAIL", name, info)
    if not ok: fails.append(name)
def wait(cond, secs=5):
    end = time.time() + secs
    while time.time() < end and not cond():
        app.processEvents(); time.sleep(0.002)
    return cond()
def pause(s): wait(lambda: False, s)

print("animations on in Windows:", __import__("system").animations_enabled())
shelf_window.animations_enabled = lambda: True
tray = QSystemTrayIcon(make_icon()); tray.show(); pause(0.4)
w = shelf_window.ShelfWindow(tray.geometry)
w.open_settings()
prefs = w._settings_window
check("settings dialog opens", prefs.isVisible())
prefs.show_shelf.setChecked(False)
check("launch preference saved", not w.show_shelf_on_launch())
prefs.show_shelf.setChecked(True)
if sys.platform == "darwin":
    prefs.glass.setValue(70)
    check("glass slider updates shelf", w._glass == 70 and w._glass_settings.value("glass", type=int) == 70)
    prefs.glass.setValue(0)
prefs.close()
print("tray icon at", tray.geometry(), "used", w._icon_rect(), "screens", [(s.geometry(), s.devicePixelRatio()) for s in app.screens()])

# a real drop event from outside adds files
for n in ("holiday photo.png", "notes.md"):
    (tmp / n).write_text("hello")
make_icon().pixmap(64, 64).save(str(tmp / "holiday photo.png"))
mime = QMimeData(); mime.setUrls([QUrl.fromLocalFile(str(tmp / n)) for n in ("holiday photo.png", "notes.md")])
w.list.dropEvent(QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
check("drop adds files", wait(lambda: w.list.count() == 2 and not w.jobs), w.status.text())

A = w._animator; log = []; orig = A._step
def spy(v): orig(v); log.append((time.perf_counter(), float(v)))
A._step = spy
def ms(name, fn):
    t = time.perf_counter(); r = fn(); print(f"  cost {name}: {(time.perf_counter()-t)*1000:.0f}ms"); return r
ms("tool check", converters.missing_tools); ms("tool check again", converters.missing_tools)
ms("icon rect", w._icon_rect); ms("first grab", w.grab); ms("second grab", w.grab)
def record(fn, done):
    log.clear(); t = time.perf_counter(); fn(); check("  finishes", wait(done, 3))
    pause(0.1)
    return [(a - t, v) for a, v in log]
def speeds(f):
    return [(f[i][1] - f[i-1][1]) / max(1e-4, f[i][0] - f[i-1][0]) for i in range(1, len(f))]

for attempt in range(3):
    o = record(w.open_shelf, lambda: w.isVisible() and not A.running)
    check("open takes its full time", 300 <= (o[-1][0]-o[0][0])*1000 + 20 <= (900 if os.environ.get("CI") else 420), f"first frame at {o[0][0]*1000:.0f}ms")
    check("open", w._open and not A.ghost.isVisible(), f"{len(o)} frames {o[-1][0]*1000:.0f}ms longest gap {max(b[0]-a[0] for a,b in zip(o,o[1:]))*1000:.0f}ms")
    c = record(w.close_shelf, lambda: not A.running and not A.ghost.isVisible())
    check("close", not w.isVisible(), f"{len(c)} frames {c[-1][0]*1000:.0f}ms longest gap {max(b[0]-a[0] for a,b in zip(c,c[1:]))*1000:.0f}ms")
ic, wi = QRect(w._icon_rect()), QRect(w.geometry())
A.ghost.icon_rect, A.ghost.window_rect = QRectF(ic), QRectF(wi)
A.ghost.value = 0.0
check("starts exactly on icon", (A.ghost.current_rect().center() - QRectF(ic).center()).manhattanLength() < 2)
oc, cc = animation.open_curve(), animation.close_curve()
d = lambda k, x: k.valueForProgress(x + .05) - k.valueForProgress(x)
check("open speeds up from the icon", d(oc, 0) < d(oc, .1) < d(oc, .2), f"{d(oc,0):.3f} {d(oc,.1):.3f} {d(oc,.2):.3f}")
check("close keeps speeding up", all(d(cc, i/20) < d(cc, (i+1)/20) for i in range(18)))

# click again mid-animation: turns round without a jump
log.clear(); w.toggle(); wait(lambda: log and log[-1][1] > 0.4); before = log[-1][1]; n = len(log); w.toggle()
wait(lambda: not A.running and not A.ghost.isVisible())
check("reverses smoothly", abs(log[n][1] - before) < 0.2 and not w.isVisible() and not w._open, f"{before:.2f}->{log[n][1]:.2f}")
w.toggle(); wait(lambda: w.isVisible()); pause(.1)
w.grab().save(str(OUT / "shelf.png"))
img = w.grab().toImage(); r = img.devicePixelRatio()
check("background solid, corners round", img.pixelColor(int(170*r), int(5*r)).name() == "#1f2329" and img.pixelColor(0, 0).alpha() == 0)
w.toggle(); wait(lambda: not A.running and not A.ghost.isVisible())

# contact sheet of both directions
sheet = QPixmap(1500, 560); sheet.fill(QColor("#7a8aa0")); p = QPainter(sheet)
for row, curve, a, b in ((0, oc, 0, 1), (1, cc, 1, 0)):
    for i in range(6):
        A.ghost.value = a + (b - a) * curve.valueForProgress(i / 5)
        pm = A.ghost.grab(); p.drawPixmap(QRect(i * 250 + 5, row * 280 + 5, 240 * pm.width() // max(pm.width(), pm.height()), 270 * pm.height() // max(pm.width(), pm.height())), pm)
p.end(); sheet.save(str(OUT / "frames.png"))

# taskbar on any side, and any screen
area = QGuiApplication.primaryScreen().availableGeometry(); g = QGuiApplication.primaryScreen().geometry()
for name, (x, y) in {"bottom right": (g.right()-200, g.bottom()-20), "top right": (g.right()-200, g.top()+5), "left": (g.left()+5, g.bottom()-60), "right": (g.right()-20, g.bottom()-60)}.items():
    check(f"fits, taskbar {name}", area.contains(w._target_rect(QRect(x, y, 16, 16))))
w._icon_geometry = QRect
check("unknown icon position has fallback", w._icon_rect().isValid() and area.contains(w._target_rect(w._icon_rect())))

# other PC: no converters yet
real = converters.missing_tools
check("offers setup on a bare computer" if bare else "finds all tools here", bool(real()) == bare and w.setup_btn.isVisibleTo(w) == bare, [t.name for t in real()])
state = {"left": list(converters.TOOLS.values())}
converters.missing_tools = lambda: list(state["left"])
w._update_setup_button(); check("setup button offered", w.setup_btn.isVisibleTo(w))
shelf_window.QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
seen = []; shelf_window.QMessageBox.warning = staticmethod(lambda *a, **k: seen.append(a[2]))
def fake(args, env=None):
    tool = next(t for t in converters.TOOLS.values() if t.winget_id in args or t.brew[-1] in args)
    if tool.name == "Pandoc": raise converters.ConversionError("declined")
    state["left"].remove(tool)
converters._run = lambda *a, **k: fake(*a, **k) or ""
def declined(): raise converters.ConversionError("declined")
converters._install_pandoc_intel_mac = declined
def fake_media(tool):
    state["left"].remove(tool)
converters._install_mac_media = fake_media
# a machine without Homebrew or winget would stop earlier, with its own message
w.set_up_converters(); check("setup runs once", w._installing and not w.setup_btn.isEnabled())
wait(lambda: not w.jobs)
check("setup reports the one that failed", len(seen) == 1 and "Pandoc" in seen[0] and len(state["left"]) == 1, seen)
check("can retry setup", w.setup_btn.isEnabled() and w.setup_btn.isVisibleTo(w))
shelf_window.animations_enabled = lambda: False
w.toggle(); a = w.isVisible(); w.toggle(); check("no animation when Windows has it off", a and not w.isVisible())
print("FAILED: " + ", ".join(fails) if fails else "ALL OK"); sys.stdout.flush(); tray.hide(); os._exit(bool(fails))
