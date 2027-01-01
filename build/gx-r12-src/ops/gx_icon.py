"""Render the native EXE and taskbar identity at all standard Windows sizes."""
from pathlib import Path
import struct
from PyQt6.QtCore import QBuffer, QIODevice, QRectF, Qt
from PyQt6.QtGui import QImage, QColor, QLinearGradient, QPainter, QPen
from pro3.graphics import draw_mark
from pro3.emblem import WIDTH, HEIGHT, contours

def mark(n):
    im=QImage(n,n,QImage.Format.Format_ARGB32_Premultiplied)
    im.fill(Qt.GlobalColor.transparent)
    p=QPainter(im)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(n/256.,n/256.)
    g=QLinearGradient(64,0,180,220)
    g.setColorAt(0,QColor("#303134"))
    g.setColorAt(1,QColor("#0e1014"))
    p.setBrush(g)
    p.setPen(QPen(QColor("#47474b"),4))
    p.drawRoundedRect(QRectF(5,5,246,246),60,60)
    draw_mark(p,QRectF(25,25,206,206))
    p.end()
    out=QBuffer()
    out.open(QIODevice.OpenModeFlag.WriteOnly)
    assert im.save(out,'PNG')
    return bytes(out.data())

def svg():
    parts=[]
    for outline in contours():
        parts.append("M"+"L".join(f"{x:.3f} {y:.3f}" for x,y in outline)+"Z")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{HEIGHT}" viewBox="0 0 {WIDTH} {HEIGHT}">
<title>GSMXAR Tool</title>
<defs><linearGradient id="orange" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="{WIDTH*42/47:.4f}" y2="{HEIGHT*38/40:.4f}">
<stop offset=".04" stop-color="#ff9453"/><stop offset=".87" stop-color="#ff5321"/>
</linearGradient></defs>
<path d="{' '.join(parts)}" fill="url(#orange)" fill-rule="evenodd"/>
</svg>
"""

def main():
    sizes=(16,20,24,32,40,48,64,96,128,256)
    blob=bytearray(struct.pack("<HHH",0,1,len(sizes)))
    body=bytearray()
    for n in sizes:
        png=mark(n)
        blob.extend(struct.pack("<BBBBHHII",n%256,n%256,0,0,1,32,len(png),6+16*len(sizes)+len(body)))
        body.extend(png)
    path=Path(__file__).resolve().parents[1]/"GSMXARTool.ico"
    path.write_bytes(blob+body)
    print(path,len(blob+body))

if __name__=="__main__":
    main()
