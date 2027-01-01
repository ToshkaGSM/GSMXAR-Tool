"""A small, on-demand sequence of pre-rendered 3D assembly frames, composited in Qt."""
from functools import lru_cache
from pathlib import Path
from PyQt6.QtCore import Qt, QPointF, QRectF, QTimer, QSize
from PyQt6.QtGui import (QColor, QPainter, QPainterPath, QLinearGradient, QRadialGradient,
                         QPen, QPixmap, QImageReader)
from PyQt6.QtWidgets import QFrame
from pro_ui import Button
from .graphics import motion

FRAMES = 24
ROOT = Path(__file__).parent / "assets" / "device"


@lru_cache(maxsize=6)
def frame(i):
    image = QImageReader(str(ROOT / f"gx-{i:02}.webp")).read()
    return QPixmap.fromImage(image)


class Scene(QFrame):
    def __init__(self, portrait=False, interactive=True):
        super().__init__()
        self.portrait = portrait
        self.step = self.target = FRAMES - 1
        self.animated = False
        self.highlighted = False
        self.timer = QTimer(self)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.setInterval(38)
        self.timer.timeout.connect(self.advance)
        self.replay = None
        if interactive:
            self.replay = Button("", "secondary", self, symbol="layers")
            self.replay.setObjectName("circle")
            self.replay.setFixedSize(32, 32)
            self.replay.setIconSize(QSize(16, 16))
            self.replay.clicked.connect(self.toggle)
            self.describe()

    def describe(self):
        if self.replay:
            text = "Собрать 3D-модель" if self.target else "Разобрать 3D-модель"
            self.replay.setToolTip(text)
            self.replay.setAccessibleName(text)

    def toggle(self):
        self.target = 0 if self.target else FRAMES - 1
        self.describe()
        if motion():
            self.timer.start()
        else:
            self.gx_motion(False)

    def gx_motion(self, enabled):
        if not enabled:
            self.timer.stop()
            self.step = self.target
            self.update()

    def advance(self):
        if self.step != self.target:
            self.step += 1 if self.step < self.target else -1
            self.update()
        if self.step == self.target:
            self.timer.stop()

    def showEvent(self, e):
        super().showEvent(e)
        if not self.animated and motion():
            self.step = 0
        if self.step != self.target and motion():
            self.timer.start()
        self.animated = True

    def hideEvent(self, e):
        self.timer.stop()
        self.step = self.target
        super().hideEvent(e)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.replay:
            self.replay.move(self.width() - 48, self.height() - 48)
            self.replay.raise_()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        w, h = self.width(), self.height()
        box = QRectF(.6, .6, w-1.2, h-1.2)
        clip = QPainterPath()
        clip.addRoundedRect(box, 16, 16)
        p.setClipPath(clip)
        cx = w * (.5 if self.portrait else .741)
        cy = h * (.505 if self.portrait else .47)
        space = min(.997*w, h*.76) if self.portrait else min(w*.487, h*1.75)
        base = QLinearGradient(0, 0, w, h)
        base.setColorAt(.04, QColor("#1e1f24"))
        base.setColorAt(.4, QColor("#191a1f"))
        base.setColorAt(1, QColor("#141519"))
        p.fillPath(clip, base)
        light = QRadialGradient(cx+space*.04, cy-space*.11, space*.73)
        light.setColorAt(0, QColor(213, 106, 52, 86))
        light.setColorAt(.58, QColor(157, 83, 54, 37))
        light.setColorAt(1, QColor(138, 72, 39, 0))
        p.fillPath(clip, light)
        p.save()
        p.translate(cx, cy)
        # Fine registration lattice and perspective guides sit behind the phone.
        grid = QLinearGradient(-space*.75, 0, space*.8, 0)
        grid.setColorAt(0, QColor(245, 196, 159, 0))
        grid.setColorAt(.42, QColor(255, 216, 180, 17))
        grid.setColorAt(1, QColor(245, 224, 214, 8))
        p.setPen(QPen(grid, .8))
        gap = max(24, int(space/14))
        for i in range(-18, 19):
            p.drawLine(0-gap*17, i*gap, 17*gap, i*gap)
            p.drawLine(i*gap, -gap*10, i*gap, gap*10)
        p.setPen(QPen(QColor(246, 202, 184, 96), 1))
        for a,b in ((-6,-3),(-7,1),(3,-5),(6,2),(7,-2),(-2,4),(1,5),(-4,-5)):
            x, y = gap*a, gap*b
            p.drawLine(x-3, y, x+3, y)
            p.drawLine(x, y-3, x, y+3)
        p.rotate(-11)
        for radius, alpha in ((.42, 34), (.525, 36), (.55, 24), (.63, 23)):
            p.setPen(QPen(QColor(255, 174, 123, alpha), 1))
            p.drawEllipse(QPointF(0, 0), space*radius, space*radius*.54)
        p.setPen(QPen(QColor(255, 146, 83, 150), 1.3))
        p.drawArc(QRectF(-.525*space,-.2835*space,1.05*space,.567*space), 178*16, 32*16)
        p.drawArc(QRectF(-.55*space,-.297*space,1.10*space,.594*space), 1*16, 40*16)
        p.restore()
        shot = frame(self.step)
        if not shot.isNull():
            size = max(1, space)
            rect = QRectF(cx-size/2, cy-size*.307, size, size*.614)
            p.drawPixmap(rect, shot, QRectF(shot.rect()))
        if not self.portrait:
            left = QLinearGradient(0, 0, w*.5, 0)
            left.setColorAt(.05, QColor(29, 30, 35, 155))
            left.setColorAt(.74, QColor(26, 27, 32, 176))
            left.setColorAt(1, QColor(25, 26, 31, 0))
            p.fillRect(QRectF(0,0,w*.5,h), left)
        p.setClipping(False)
        p.setPen(QPen(QColor("#ff8148" if self.highlighted else "#38383d"), 1.2))
        p.drawRoundedRect(box, 16, 16)
        p.end()
