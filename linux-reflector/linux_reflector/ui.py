"""The iPhone-shaped floating window (PySide6): shows the mirrored screen.

Drag the window anywhere to move it, double-click to switch between big and normal size,
Ctrl+wheel (or Ctrl+Plus / Ctrl+Minus) to resize. Right-click for the menu.
"""
import logging
import re
import time
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QIcon,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QTransform,
)
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon, QToolTip, QWidget

log = logging.getLogger(__name__)

SHADOW = 22  # px around the phone for the drop shadow
BAR = 40  # px above the phone for the hover bar
DEFAULT_ASPECT = 1179 / 2556  # iPhone portrait
HINT_S = 2.6  # how long a status hint stays in the top bar

# Ctrl+wheel resizing: per 120 units of wheel delta (one notch). Touchpad pinches and smooth
# scrolling send many small deltas, which are summed and applied at most every ZOOM_MS.
ZOOM_PER_NOTCH = 1.06
ZOOM_MS = 30

# Physical key positions (Linux evdev code + 8, which is what Qt reports as nativeScanCode on
# both X11 and Wayland): shortcuts must also work with non-Latin keyboard layouts
SC_M = 58
SC_MINUS, SC_EQUAL, SC_KP_ADD, SC_KP_SUBTRACT = 20, 21, 86, 82


class Bridge(QObject):
    """Carries callbacks from worker threads to the GUI thread (queued signals)."""

    frame = Signal(object, int, int)
    event = Signal(str, dict)


ICON_DIR = Path(__file__).resolve().parent / "icons"


def app_icon(size: int = 64) -> QIcon:
    """The app icon, from the PNG files made by tools/make_icon.py (the system theme's copy as a fallback)."""
    icon = QIcon()
    for s in (512, 256, 128, 64, 48, 32):
        f = ICON_DIR / f"icon-{s}.png"
        if f.exists():
            icon.addFile(str(f))
    return icon if not icon.isNull() else QIcon.fromTheme("linux-reflector")


def screen_cutout(model: str) -> str:
    """'island', 'notch' or 'none' for an AirPlay model id such as 'iPhone14,7' (iPhone 14).

    Unknown or empty ids give 'none': nothing is drawn unless the model is known.
    """
    m = re.fullmatch(r"iPhone(\d+),(\d+)", model or "")
    if not m:
        return "none"
    ver = (int(m[1]), int(m[2]))
    if ver == (17, 5) or ver[0] == 11 or ver[0] == 13 or (ver[0] == 12 and ver[1] != 8):
        return "notch"  # iPhone 16e, XS/XR/11, 12 and 13 families (SE 2 is 12,8: home button)
    if ver in ((10, 3), (10, 6), (14, 2), (14, 4), (14, 5), (14, 7), (14, 8)):
        return "notch"  # iPhone X, 13 Pro/Pro Max/mini/13, 14, 14 Plus
    if ver >= (15, 2):
        return "island"  # 14 Pro and later, except the 16e above
    return "none"  # home-button iPhones, SE 3 (14,6) and anything older


def is_key(event, keys, scancodes=()) -> bool:
    return event.key() in keys or (bool(scancodes) and event.nativeScanCode() in scancodes)


class PhoneWindow(QWidget):
    def __init__(self, settings, receiver_ref):
        super().__init__()
        self.settings = settings
        self.rx = receiver_ref  # set later by main
        self.setWindowTitle("Linux Reflector")
        self.setWindowIcon(app_icon())
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMouseTracking(True)
        self._apply_flags()

        self.image = None  # QImage of the current frame (device pixels)
        self._array = None  # keeps the ndarray behind self.image alive
        self.src_size = None
        self.aspect = DEFAULT_ASPECT
        self.state = "starting"
        self.info = {}
        self.client = None
        self.hover = False
        self.drag_offset = None
        self.fps = 0.0
        self._frames = 0
        self._fps_t = time.time()
        self._hide_bar = QTimer(self, singleShot=True, interval=1200, timeout=self._bar_off)
        self._hover_btn = None
        self._hint_text = ""
        self._hint_until = 0.0
        self._zoom_acc = 0  # Ctrl+wheel delta not applied yet
        self._zoom_timer = QTimer(self, singleShot=True, interval=ZOOM_MS, timeout=self._apply_zoom)

        screen = QApplication.primaryScreen().availableGeometry()
        ph = int(settings.get("phone_height") or 0) or int(screen.height() * 0.72)
        self.phone_h = max(320, min(ph, screen.height() - BAR - 2 * SHADOW))
        self._relayout(keep_center=False)
        x, y = settings.get("x"), settings.get("y")
        if x is not None and y is not None:
            c = QPoint(int(x) + self.width() // 2, int(y) + self.height() // 2)
            if QApplication.screenAt(c) is None:  # saved position is off-screen now
                x = y = None
        if x is None or y is None:
            x = screen.right() - self.width() - 40
            y = screen.top() + (screen.height() - self.height()) // 2
        self.move(int(x), int(y))

        self._tray = None
        self._setup_tray()

    # ------------------------------------------------------------ geometry
    def _apply_flags(self):
        flags = Qt.FramelessWindowHint | Qt.Window
        if self.settings.get("always_on_top", True):
            flags |= Qt.WindowStaysOnTopHint
        self.setWindowFlags(flags)

    def phone_size(self):
        if self.aspect <= 1:  # portrait: height is the reference
            h = self.phone_h
            w = round(h * self.aspect)
        else:  # landscape: keep the same long side
            w = self.phone_h
            h = round(w / self.aspect)
        return w, h

    def phone_rect(self) -> QRectF:
        w, h = self.phone_size()
        return QRectF(SHADOW, SHADOW + BAR, w, h)

    def corner_radius(self) -> float:
        w, h = self.phone_size()
        return min(w, h) * 0.135

    def _relayout(self, keep_center=True):
        w, h = self.phone_size()
        center = self.geometry().center()
        self.setFixedSize(w + 2 * SHADOW, h + 2 * SHADOW + BAR)
        if keep_center:
            g = self.geometry()
            g.moveCenter(center)
            self.move(g.topLeft())
        self._update_target()
        self.update()

    def _update_target(self):
        if self.rx is None:
            return
        w, h = self.phone_size()
        dpr = self.devicePixelRatioF()
        self.rx.decoder.target = (round(w * dpr), round(h * dpr))

    def set_phone_height(self, h):
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        self.phone_h = int(max(320, min(h, screen.height() + 400)))
        self._relayout()
        self.settings["phone_height"] = self.phone_h

    def _toggle_size(self):
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        target = int((screen.height() - BAR - 2 * SHADOW) * (0.97 if self.aspect <= 1 else 0.55))
        if abs(self.phone_h - target) < 20:
            target = int(screen.height() * 0.6)
        self.set_phone_height(target)

    # ------------------------------------------------------------ data from the receiver
    def on_frame(self, arr, src_w, src_h):
        h, w = arr.shape[:2]
        self._array = arr
        self.image = QImage(arr.data, w, h, arr.strides[0], QImage.Format_RGB32)
        aspect = src_w / src_h
        if self.src_size != (src_w, src_h):
            self.src_size = (src_w, src_h)
            if abs(aspect - self.aspect) > 0.01:
                self.aspect = aspect
                self._relayout()
        if self.state != "mirroring":
            self.state = "mirroring"
        self._frames += 1
        now = time.time()
        if now - self._fps_t >= 1:
            self.fps = self._frames / (now - self._fps_t)
            self._frames, self._fps_t = 0, now
        self.update()

    def on_event(self, event, info):
        log.debug("ui event %s %s", event, info)
        if event == "listening":
            self.info = info
            if self.state in ("starting", "error"):
                self.state = "waiting"
        elif event == "connecting":
            self.client = info.get("name")
            self.state = "connecting"
            model = info.get("model") or ""
            if model and model != self.settings.get("last_model"):
                self.settings["last_model"] = model
                self.settings.save()
        elif event == "format":
            if self.state != "mirroring":
                self.state = "connecting"
        elif event == "paused":
            self.state = "paused"
        elif event == "mirror_stopped":
            self.state = "waiting"
            self.image = None
            self._array = None
            self.src_size = None
            if abs(self.aspect - DEFAULT_ASPECT) > 0.01:
                self.aspect = DEFAULT_ASPECT
                self._relayout()
        elif event == "decrypt_error":
            self.state = "decrypt_error"
        elif event == "error":
            self.state = "error"
            self.info = dict(self.info, message=info.get("message", ""))
        self.update()

    # ------------------------------------------------------------ painting
    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = self.phone_rect()
        r = self.corner_radius()

        # soft shadow
        p.setPen(Qt.NoPen)
        for i in range(SHADOW, 0, -2):
            a = int(34 * (1 - i / SHADOW) ** 2) + 2
            p.setBrush(QColor(0, 0, 0, a))
            p.drawRoundedRect(rect.adjusted(-i, -i + 6, i, i + 6), r + i, r + i)

        if self.image is not None and self.state in ("mirroring", "paused", "connecting"):
            brush = QBrush(self.image)
            dpr = self.devicePixelRatioF()
            t = QTransform()
            t.translate(rect.x(), rect.y())
            t.scale(rect.width() / (self.image.width() / dpr) / dpr, rect.height() / (self.image.height() / dpr) / dpr)
            brush.setTransform(t)
            p.setBrush(brush)
            p.drawRoundedRect(rect, r, r)
            if self.state == "paused":
                p.setBrush(QColor(0, 0, 0, 150))
                p.drawRoundedRect(rect, r, r)
                self._center_text(p, rect, "iPhone is locked", "Unlock your iPhone to continue")
        else:
            self._paint_placeholder(p, rect, r)

        # bezel
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 46), 1.2))
        p.drawRoundedRect(rect.adjusted(0.6, 0.6, -0.6, -0.6), r, r)
        p.setPen(QPen(QColor(0, 0, 0, 120), 1))
        p.drawRoundedRect(rect.adjusted(-0.5, -0.5, 0.5, 0.5), r + 0.5, r + 0.5)

        if self.hover:
            self._paint_bar(p)
        p.end()

    def _paint_placeholder(self, p, rect, r):
        g = QLinearGradient(rect.topLeft(), rect.bottomRight())
        g.setColorAt(0.0, QColor("#2b1d3f"))
        g.setColorAt(0.55, QColor("#16131f"))
        g.setColorAt(1.0, QColor("#0b0b10"))
        p.setPen(Qt.NoPen)
        p.setBrush(g)
        p.drawRoundedRect(rect, r, r)
        glow = QRadialGradient(rect.center() + QPointF(0, -rect.height() * 0.12), rect.width() * 0.6)
        glow.setColorAt(0, QColor(140, 110, 255, 70))
        glow.setColorAt(1, QColor(140, 110, 255, 0))
        p.setBrush(glow)
        p.drawRoundedRect(rect, r, r)

        # screen cutout of the connected iPhone model (nothing for unknown / home-button models)
        cutout = screen_cutout(self.settings.get("last_model", ""))
        p.setBrush(QColor("#000000"))
        if cutout == "island":
            iw, ih = rect.width() * 0.32, rect.width() * 0.09
            p.drawRoundedRect(QRectF(rect.center().x() - iw / 2, rect.y() + rect.width() * 0.035, iw, ih), ih / 2, ih / 2)
        elif cutout == "notch":
            nw, nh = rect.width() * 0.42, rect.width() * 0.085
            clip = QPainterPath()
            clip.addRoundedRect(rect, r, r)
            p.save()
            p.setClipPath(clip)
            p.drawRoundedRect(QRectF(rect.center().x() - nw / 2, rect.y() - nh, nw, nh * 2), nh * 0.45, nh * 0.45)
            p.restore()

        self._paint_airplay_glyph(p, rect)
        name = self.info.get("name") or self.settings["name"]
        if self.state == "starting":
            title, sub = "Starting...", "Preparing the AirPlay receiver"
        elif self.state == "connecting":
            title, sub = "Connecting...", f"{self.client or 'iPhone'} is starting Screen Mirroring"
        elif self.state == "decrypt_error":
            title = "Could not decrypt the video"
            sub = (
                "Stop Screen Mirroring and connect again. If it keeps happening, "
                "send the log (right-click > Open Log)."
            )
        elif self.state == "error":
            title, sub = "Error", self.info.get("message", "")
        else:
            title = "Waiting for iPhone"
            sub = f'On your iPhone open Control Center > Screen Mirroring and choose "{name}"'
        self._center_text(p, rect, title, sub)

        addrs = self.info.get("addresses") or []
        if addrs:
            f = QFont("Segoe UI", 8)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 90))
            p.drawText(
                QRectF(rect.x(), rect.bottom() - rect.width() * 0.16, rect.width(), 20),
                Qt.AlignHCenter,
                "PC: " + ", ".join(addrs) + "  -  iPhone and PC must be on the same Wi-Fi",
            )

    def _paint_airplay_glyph(self, p, rect):
        s = rect.width() * 0.2
        cx, cy = rect.center().x(), rect.y() + rect.height() * 0.36
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(255, 255, 255, 220), max(2.0, s * 0.07), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        top = cy - s * 0.5
        p.drawRoundedRect(QRectF(cx - s * 0.62, top, s * 1.24, s * 0.75), s * 0.08, s * 0.08)
        tri = QPainterPath()
        tri.moveTo(cx, cy + s * 0.05)
        tri.lineTo(cx + s * 0.3, cy + s * 0.45)
        tri.lineTo(cx - s * 0.3, cy + s * 0.45)
        tri.closeSubpath()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 230))
        p.drawPath(tri)

    def _center_text(self, p, rect, title, sub):
        w = rect.width()
        tf = QFont("Segoe UI Semibold", max(11, int(w * 0.055)))
        p.setFont(tf)
        p.setPen(QColor(255, 255, 255, 240))
        y = rect.y() + rect.height() * 0.5
        p.drawText(QRectF(rect.x() + w * 0.08, y, w * 0.84, w * 0.12), Qt.AlignHCenter | Qt.AlignTop, title)
        sf = QFont("Segoe UI", max(9, int(w * 0.034)))
        p.setFont(sf)
        p.setPen(QColor(255, 255, 255, 170))
        p.drawText(
            QRectF(rect.x() + w * 0.1, y + w * 0.12, w * 0.8, rect.height() * 0.3),
            Qt.AlignHCenter | Qt.AlignTop | Qt.TextWordWrap,
            sub,
        )

    # hover bar: [label .......... pin  -  x]
    def _bar_rect(self) -> QRectF:
        rect = self.phone_rect()
        return QRectF(rect.x() + 6, SHADOW + 2, rect.width() - 12, BAR - 10)

    def _buttons(self):
        b = self._bar_rect()
        names = ("pin", "min", "close")
        s = min(b.height(), max(18.0, (b.width() - 40) / len(names)))
        y = b.center().y() - s / 2
        right = b.right() - max(0.0, (b.height() - s) / 2)
        return {n: QRectF(right - (len(names) - i) * s, y, s, s) for i, n in enumerate(names)}

    def _button_at(self, pos):
        for name, r in self._buttons().items():
            if r.contains(pos):
                return name
        return None

    def _bar_labels(self) -> list:
        """Top bar label, most detailed first; the painter uses the first one that fits."""
        if self._hint_text and time.monotonic() < self._hint_until:
            return [self._hint_text]
        name = self.client or "iPhone"
        fps = f"{self.fps:.0f} fps" if self.state == "mirroring" and self.fps else ""
        sep = "  ·  "
        labels = [sep.join(x for x in (name, fps) if x)]
        if fps:
            labels.append(name)
        return labels

    def _paint_bar(self, p):
        b = self._bar_rect()
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(30, 30, 34, 225))
        p.drawRoundedRect(b, b.height() / 2, b.height() / 2)
        btn = self._buttons()

        font = QFont("Segoe UI Semibold", 9)
        p.setFont(font)
        text_rect = QRectF(b.x() + 14, b.y(), max(0.0, btn["pin"].left() - b.x() - 18), b.height())
        fm = QFontMetrics(font)
        labels = self._bar_labels()
        label = next((t for t in labels if fm.horizontalAdvance(t) <= text_rect.width()), None)
        if label is None:
            label = fm.elidedText(labels[-1], Qt.ElideRight, int(text_rect.width()))
        p.setPen(QColor(255, 255, 255, 220))
        p.drawText(text_rect, Qt.AlignVCenter | Qt.AlignLeft, label)

        s = btn["close"].width()
        k = s / 30  # glyph scale
        if self._hover_btn in btn:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawEllipse(btn[self._hover_btn].center(), s * 0.42, s * 0.42)

        white = QColor(255, 255, 255, 220)
        d = 4.5 * k
        pen = QPen(white, 1.6, Qt.SolidLine, Qt.RoundCap)
        p.setPen(pen)
        c = btn["close"].center()
        p.drawLine(QPointF(c.x() - d, c.y() - d), QPointF(c.x() + d, c.y() + d))
        p.drawLine(QPointF(c.x() - d, c.y() + d), QPointF(c.x() + d, c.y() - d))
        c = btn["min"].center()
        p.drawLine(QPointF(c.x() - d, c.y()), QPointF(c.x() + d, c.y()))
        c = btn["pin"].center()
        on = self.settings.get("always_on_top", True)
        p.setBrush(white if on else Qt.NoBrush)
        p.drawEllipse(QPointF(c.x(), c.y() - 1.6 * k), 3.6 * k, 3.6 * k)
        p.drawLine(QPointF(c.x(), c.y() + 2.0 * k), QPointF(c.x(), c.y() + 6.4 * k))

    def _bar_off(self):
        self.hover = False
        self._hover_btn = None
        self.update()

    def _flash_bar(self, seconds=HINT_S):
        """Show the top bar for a moment (hints) even if the mouse is elsewhere."""
        self.hover = True
        if not self.underMouse():
            self._hide_bar.start(int(seconds * 1000))
        self.update()

    def _hint(self, text):
        self._hint_text = text
        self._hint_until = time.monotonic() + HINT_S
        self._flash_bar()
        QTimer.singleShot(int(HINT_S * 1000) + 50, self.update)

    # ------------------------------------------------------------ input
    def enterEvent(self, e):
        self._hide_bar.stop()
        self.hover = True
        self.update()

    def leaveEvent(self, e):
        self._hide_bar.start(1200)
        if self._hover_btn:
            self._hover_btn = None
            self.update()

    def event(self, e):
        if e.type() == QEvent.ToolTip:
            name = self._button_at(QPointF(e.pos())) if self.hover else None
            if name:
                QToolTip.showText(e.globalPos(), self._button_tip(name), self)
            else:
                QToolTip.hideText()
                e.ignore()
            return True
        return super().event(e)

    @staticmethod
    def _button_tip(name):
        return {"pin": "Always on top", "min": "Minimize", "close": "Close"}[name]

    def mousePressEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        pos = e.position()
        if self.hover:
            name = self._button_at(pos)
            if name:
                self._button(name)
                return
        if QApplication.platformName().startswith("wayland"):
            # a Wayland client cannot place its own window: ask the compositor to move it
            handle = self.windowHandle()
            if handle is not None and handle.startSystemMove():
                return
        self.drag_offset = e.globalPosition().toPoint() - self.frameGeometry().topLeft()

    def mouseMoveEvent(self, e):
        pos = e.position()
        if self.drag_offset is not None and e.buttons() & Qt.LeftButton:
            self.move(e.globalPosition().toPoint() - self.drag_offset)
            return
        name = self._button_at(pos) if self.hover else None
        if name != self._hover_btn:
            self._hover_btn = name
            self.update()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self.drag_offset is not None:
            self.drag_offset = None
            self._save_pos()

    def mouseDoubleClickEvent(self, e):
        if e.button() != Qt.LeftButton:
            return
        if self.hover and self._button_at(e.position()):
            return  # the first click already pressed the button
        self._toggle_size()

    def _apply_zoom(self):
        """Resize by the Ctrl+wheel delta collected so far, then wait ZOOM_MS before the next step."""
        dy, self._zoom_acc = self._zoom_acc, 0
        if dy:
            self.set_phone_height(round(self.phone_h * ZOOM_PER_NOTCH ** (dy / 120)))
            self._zoom_timer.start()

    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if e.modifiers() & Qt.ControlModifier and dy:
            self._zoom_acc += dy  # proportional: a touchpad pinch sends many small deltas
            if not self._zoom_timer.isActive():
                self._apply_zoom()

    def keyPressEvent(self, e):
        mods = e.modifiers()
        if (mods & Qt.ControlModifier) and not (mods & Qt.AltModifier):
            if is_key(e, (Qt.Key_Plus, Qt.Key_Equal), (SC_EQUAL, SC_KP_ADD)):
                self.set_phone_height(self.phone_h * 1.1)
            elif is_key(e, (Qt.Key_Minus,), (SC_MINUS, SC_KP_SUBTRACT)):
                self.set_phone_height(self.phone_h / 1.1)
            elif e.isAutoRepeat():
                pass  # toggles: once per key press
            elif is_key(e, (Qt.Key_M,), (SC_M,)):
                self._toggle_mute()
            else:
                super().keyPressEvent(e)
            return
        super().keyPressEvent(e)

    def _set_stream_size(self, width, height):
        """Size requested from the iPhone. It is read when the iPhone connects, so it takes effect
        after Screen Mirroring is stopped and started again on the phone."""
        self.settings["width"], self.settings["height"] = width, height
        self.settings.save()
        QToolTip.showText(self.mapToGlobal(QPoint(12, 12)),
                          f"{height}p requested: stop and start Screen Mirroring on the iPhone to apply", self)

    def contextMenuEvent(self, e):
        m = QMenu(self)
        top = QAction("Always on Top", m, checkable=True, checked=self.settings.get("always_on_top", True))
        top.triggered.connect(lambda: self._button("pin"))
        m.addAction(top)
        snd = QAction("Sound\tCtrl+M", m, checkable=True, checked=not (self.rx and self.rx.muted))
        snd.triggered.connect(self._toggle_mute)
        m.addAction(snd)
        size = m.addMenu("Size")
        screen = (self.screen() or QApplication.primaryScreen()).availableGeometry()
        for label, k in (("Small", 0.5), ("Medium", 0.72), ("Large", 0.92)):
            size.addAction(label, lambda k=k: self.set_phone_height(screen.height() * k))
        quality = m.addMenu("Picture quality (next connection)")
        for label, w, h in (("Standard 1080p", 1920, 1080), ("Sharp 1440p", 2560, 1440), ("Ultra 2160p", 3840, 2160)):
            act = quality.addAction(label, lambda w=w, h=h: self._set_stream_size(w, h))
            act.setCheckable(True)
            act.setChecked(int(self.settings["height"]) == h)
        m.addSeparator()
        m.addAction("Save Screenshot", self.screenshot)
        m.addAction("Rename PC...", self._rename)
        m.addAction("Open Log", self._open_log)
        m.addSeparator()
        m.addAction("Quit", QApplication.quit)
        m.exec(e.globalPos())

    def _button(self, name):
        if name == "close":
            QApplication.quit()
        elif name == "min":
            self.showMinimized()
        elif name == "pin":
            on = not self.settings.get("always_on_top", True)
            self.settings["always_on_top"] = on
            self.settings.save()
            pos = self.pos()
            self._apply_flags()
            self.move(pos)
            self.show()
        self.update()

    def _rename(self):
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(
            self, "PC Name", "Name of this PC in Screen Mirroring on the iPhone:", text=self.settings["name"]
        )
        name = name.strip()
        if ok and name and self.rx:
            self.rx.rename(name)
            self.info = dict(self.info, name=name)
            self.update()

    def _toggle_mute(self):
        if self.rx:
            self.rx.set_muted(not self.rx.muted)
            self._hint("Sound off" if self.rx.muted else "Sound on")

    def _open_log(self):
        from .config import LOG_FILE

        if LOG_FILE.exists():
            from PySide6.QtCore import QUrl
            from PySide6.QtGui import QDesktopServices

            QDesktopServices.openUrl(QUrl.fromLocalFile(str(LOG_FILE)))

    def screenshot(self):
        frame = getattr(self.rx.decoder, "last_frame", None) if self.rx else None
        if frame is None:
            self._hint("Nothing to save yet")
            return
        try:
            arr = frame.to_ndarray(format="bgra")
            img = QImage(arr.data, arr.shape[1], arr.shape[0], arr.strides[0], QImage.Format_RGB32).copy()
            folder = Path.home() / "Pictures" / "Linux Reflector"
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / time.strftime("iPhone %Y-%m-%d %H-%M-%S.png")
            img.save(str(path))
            if self._tray:
                self._tray.showMessage("Screenshot saved", str(path), app_icon(), 3000)
            else:
                self._hint("Screenshot saved")
        except Exception:
            log.exception("screenshot failed")

    def _save_pos(self):
        self.settings["x"], self.settings["y"] = self.x(), self.y()
        self.settings.save()

    def moveEvent(self, e):
        self._update_target()

    def closeEvent(self, e):
        self._save_pos()
        super().closeEvent(e)

    # ------------------------------------------------------------ tray
    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(app_icon(), self)
        tray.setToolTip("Linux Reflector")
        menu = QMenu()
        menu.addAction("Show Window", self._show_front)
        menu.addAction("Quit", QApplication.quit)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda reason: self._show_front() if reason == QSystemTrayIcon.Trigger else None)
        tray.show()
        self._tray = tray
        self._tray_menu = menu  # the tray does not take ownership of the menu

    def _show_front(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()
