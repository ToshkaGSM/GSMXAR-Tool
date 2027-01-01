"""Vector artwork and transitions. No GPU requirement or full-window repaint loop."""
import math
import time
from PyQt6.QtCore import (QEasingCurve, QPointF, QRectF, QSize, Qt, QTimer,
                          QSettings, QVariantAnimation)
from PyQt6.QtGui import (QColor, QFont, QLinearGradient, QPainter, QPainterPath,
                         QPen, QPolygonF, QRadialGradient, QTransform)
from PyQt6.QtWidgets import QApplication, QStackedWidget, QWidget, QProgressBar


def motion():
    return getattr(QApplication.instance(), "_pro_motion", True)


def set_motion(enabled, persist=True):
    app = QApplication.instance()
    app._pro_motion = enabled
    if persist:
        QSettings("GSMXAR", "MTKClientPro").setValue("motion", enabled)
    for widget in app.allWidgets():
        if hasattr(widget, "gx_motion"):
            widget.gx_motion(enabled)
        if isinstance(widget, (ChipScene, TransferBar)):
            widget.sync()
        elif isinstance(widget, Deck) and not enabled:
            widget.end()


def fade(owner, milliseconds=240):
    anim = QVariantAnimation(owner)
    anim.setStartValue(0.0)
    anim.setEndValue(1.0)
    anim.setDuration(milliseconds)
    anim.setEasingCurve(QEasingCurve.Type.OutCubic)
    return anim


class TransferBar(QProgressBar):
    """Only paint the narrow track. A moving highlight never advances the measured value."""
    def __init__(self):
        super().__init__()
        self.active = False
        self.pulse = QTimer(self)
        self.pulse.setInterval(40)
        self.pulse.timeout.connect(self.update)
        self.started = 0

    def set_active(self, active):
        self.active = active
        self.started = time.monotonic()
        self.sync()

    def sync(self):
        if self.active and self.isVisible() and motion():
            self.pulse.start()
        else:
            self.pulse.stop()
        self.update()

    def showEvent(self, e):
        super().showEvent(e)
        self.sync()

    def hideEvent(self, e):
        super().hideEvent(e)
        self.pulse.stop()

    def paintEvent(self, e):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(0,0,w,h),h/2,h/2)
        painter.setClipPath(shape)
        painter.fillRect(self.rect(),QColor("#35373d"))
        at = max(0,self.value()-self.minimum()) / max(1,self.maximum()-self.minimum())
        if at:
            base = QLinearGradient(0,0,w,0)
            base.setColorAt(0,QColor("#ea5024"))
            base.setColorAt(.74,QColor("#ff7a39"))
            base.setColorAt(1,QColor("#ffab5d"))
            painter.fillRect(QRectF(0,0,at*w,h),base)
        if self.pulse.isActive():
            distance = w*at if at else w
            width = max(32, min(160, distance*.23))
            center = ((time.monotonic()-self.started)/1.8 % 1)*(distance+2*width)-width
            glow = QLinearGradient(center-width,0,center+width,0)
            glow.setColorAt(0,QColor(255,122,53,0))
            glow.setColorAt(.5,QColor(255,245,226,150) if at else QColor(255,125,55,215))
            glow.setColorAt(1,QColor(255,122,53,0))
            painter.fillRect(QRectF(0,0,distance,h),glow)
        painter.end()


class Deck(QStackedWidget):
    """Previous view slips away on a temporary transparent layer above live controls."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layer = _Transition(self)
        self.layer.hide()

    def setCurrentIndex(self, index):
        old = self.currentIndex()
        self.end()
        if motion() and old != index and self.isVisible() and 0 <= old < self.count():
            self.layer.previous = self.currentWidget().grab()
            self.layer.direction = 1 if index > old else -1
        super().setCurrentIndex(index)
        if self.layer.previous is not None:
            self.layer.setGeometry(self.rect())
            self.layer.raise_()
            self.layer.show()
            self.layer.animation.start()

    def end(self):
        self.layer.animation.stop()
        self.layer.hide()
        self.layer.previous = None
        self.layer.fraction = 0


class _Transition(QWidget):
    def __init__(self, deck):
        super().__init__(deck)
        self.previous = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.animation = fade(self, 245)
        self.animation.valueChanged.connect(self.draw)
        self.animation.finished.connect(deck.end)
        self.fraction = 0

    def draw(self, value):
        self.fraction = value
        self.update()

    def paintEvent(self, event):
        if self.previous is not None:
            p = QPainter(self)
            p.setOpacity(1-self.fraction)
            p.drawPixmap(0, -int(self.direction * 16 * self.fraction), self.previous)


def shade(text, alpha=255):
    color = QColor(text)
    color.setAlpha(alpha)
    return color


class ChipScene(QWidget):
    """Exploded processor package. Geometry, bonding pads and pulses are drawn in 3D."""
    def __init__(self, caption="MTK", parent=None, compact=False):
        super().__init__(parent)
        self.caption = caption
        self.compact = compact
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFixedHeight(104 if compact else 184)
        self.setMinimumWidth(140)
        self.timer = QTimer(self)
        self.timer.setInterval(45)
        self.timer.timeout.connect(self.tick)
        self.time = 0.0
        self.start = time.monotonic()

    def sizeHint(self):
        return QSize(150, 104) if self.compact else QSize(360, 184)

    def sync(self):
        if self.isVisible() and motion():
            self.timer.start()
        else:
            self.timer.stop()
            self.update()

    def tick(self):
        if not self.window().isMinimized() and self.isVisible():
            self.time = time.monotonic()-self.start
            self.update()

    def showEvent(self, e):
        self.sync()

    def hideEvent(self, e):
        self.timer.stop()

    def paintEvent(self, event):
        if self.width() < 5:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = min(self.width() / (235 if self.compact else 305), self.height()/190)
        p.translate(self.width()/2, self.height()/2+5*r)
        p.scale(r, r)
        t = self.time if motion() else 0
        a = 0.79 + math.sin(t*.61)*.095
        cos, sin = math.cos(a), math.sin(a)
        def project(x, y, z=0):
            return QPointF(x*cos-y*sin, (x*sin+y*cos)*.48 - z)

        def slab(size, h, depth, top_a, top_b, edge):
            corners = [(-size,-size),(size,-size),(size,size),(-size,size)]
            top = [project(x,y,h) for x,y in corners]
            bot = [project(x,y,h-depth) for x,y in corners]
            p.setPen(QPen(shade(edge,145), .8))
            for i, face in ((1,"#41271e"), (2,"#26262b")):
                p.setBrush(QColor(face))
                p.drawPolygon(QPolygonF([top[i], top[i+1], bot[i+1], bot[i]]))
            gradient = QLinearGradient(top[0], top[2])
            gradient.setColorAt(0, QColor(top_a))
            gradient.setColorAt(1, QColor(top_b))
            p.setBrush(gradient)
            p.setPen(QPen(QColor(edge), 1.05))
            p.drawPolygon(QPolygonF(top))
            return top

        glow = QRadialGradient(0, 0, 127)
        glow.setColorAt(0, shade("#ff793d", 46))
        glow.setColorAt(.62, shade("#8291a3", 16))
        glow.setColorAt(1, shade("#52413c",0))
        p.setBrush(glow)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QRectF(-128,-102,256,216))
        for sign in (-1, 1):
            for i in range(-4, 5):
                x = 89 - 7*abs(i)
                y = i*10+16
                path = QPainterPath(QPointF(sign*45,y))
                path.lineTo(sign*x,y)
                path.lineTo(sign*(x+20), y+5*i)
                path.lineTo(sign*(148 + (i*i%4)*19), y+5*i)
                c = "#ff9b62" if (i+sign)%3 else "#8fa2ba"
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(shade(c, 71 if i%2 else 43), .95))
                p.drawPath(path)
                p.setBrush(shade(c,116))
                p.drawEllipse(path.currentPosition(),1.7,1.7)
                if i%2:
                    b = (t*.30 + i*.27 + sign*.17)%1
                    pt = path.pointAtPercent(b)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(shade(c,51))
                    p.drawEllipse(pt, 4, 4)
                    p.setBrush(shade(c,209))
                    p.drawEllipse(pt,1.7,1.7)
        slab(55,-25,7,"#42454e","#15171a","#686f79")
        for i in range(-46,48,8):
            for j in range(-46,48,8):
                if abs(i) < 33 and abs(j) < 33:
                    continue
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(shade("#abb9c9",151))
                p.drawEllipse(project(i,j,-24),1.6,1.2)
        lift = math.sin(t*1.6)*3
        z = -4+lift*.48
        slab(51,z,8,"#633423","#3e2d27","#dc764e")
        p.setPen(QPen(QColor("#ff8b57"),2))
        for i in range(-44, 48, 7):
            p.drawLine(project(i,51,z-2),project(i,51,z-6))
            p.drawLine(project(51,i,z-2),project(51,i,z-6))
        z = 18+lift
        slab(46,z,8,"#50535c","#24262b","#99a1aa")
        slab(41,z+1,1,"#21252b","#26272d","#595e68")
        for i in range(-36,38,5):
            p.setPen(QPen(shade("#b67e5c",110),.8))
            p.drawLine(project(i,-41,z+1),project(i,-33,z+1))
            p.drawLine(project(-41,i,z+1),project(-33,i,z+1))
        z += 13+lift*.33
        slab(35,z,6,"#ffa56f","#ff5b24","#ffc697")
        p.setPen(QPen(shade("#68210d",140),.9))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPolygon(QPolygonF([project(x,y,z) for x,y in ((-31,-31),(31,-31),(31,31),(-31,31))]))
        p.save()
        p.setTransform(QTransform(cos, sin*.48, -sin, cos*.48, 0,-z),True)
        p.setPen(QColor("#59280d"))
        font=QFont("Segoe UI")
        font.setPixelSize(18 if len(self.caption)<4 else 15)
        font.setBold(True)
        p.setFont(font)
        p.drawText(QRectF(-34,-17,68,34),Qt.AlignmentFlag.AlignCenter,self.caption)
        p.drawEllipse(QPointF(-24,-24),1.5,1.5)
        p.restore()
        p.end()


def draw_mark(p, rect, tint="#ff6b34"):
    from .emblem import WIDTH, HEIGHT, contours
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    scale=min(rect.width()/WIDTH,rect.height()/HEIGHT)
    p.translate(rect.center().x()-WIDTH*scale/2,rect.center().y()-HEIGHT*scale/2)
    p.scale(scale,scale)
    g=QLinearGradient(0,0,WIDTH*42/47,HEIGHT*38/40)
    g.setColorAt(.04,QColor("#ff9453") if tint=="#ff6b34" else QColor(tint))
    g.setColorAt(.87,QColor("#ff5321") if tint=="#ff6b34" else QColor(tint))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(g)
    mark=QPainterPath()
    mark.setFillRule(Qt.FillRule.OddEvenFill)
    for outline in contours():
        mark.addPolygon(QPolygonF([QPointF(x,y) for x,y in outline]))
        mark.closeSubpath()
    p.drawPath(mark)
    p.restore()


class BrandMark(QWidget):
    def __init__(self, size=34):
        super().__init__()
        self.setFixedSize(size,size)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event):
        p = QPainter(self)
        draw_mark(p,QRectF(self.rect()))
        p.end()
