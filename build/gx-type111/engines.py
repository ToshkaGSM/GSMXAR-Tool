from pathlib import Path
import sys
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QFont, QFontInfo, QColor, QPainter, QImage, QPixmap
from PyQt6.QtWidgets import QApplication, QFrame, QVBoxLayout, QWidget
import pro_ui
app=QApplication(['test','-platform',sys.argv[1]])
pro_ui.setup_theme(app)
t1='Загрузите Android и подключите кабель с передачей данных.'
t2='После перезапуска показывать до 8 недавних файлов.'
target=Path(__file__).parent
H=56
colors=[QColor('#a0a4ad'),QColor('#b6bac1')]
S=QFont.StyleStrategy
F=QFont.HintingPreference
opts=[(S.PreferDefault,F.PreferDefaultHinting), (S.PreferAntialias|S.NoSubpixelAntialias,F.PreferDefaultHinting),(S.PreferAntialias|S.NoSubpixelAntialias,F.PreferVerticalHinting),(S.PreferAntialias|S.NoSubpixelAntialias,F.PreferFullHinting),(S.PreferAntialias|S.NoSubpixelAntialias,F.PreferNoHinting)]
faces=[('Manrope',12,400),('Manrope',13,400),('Manrope',13,500),('Manrope',13,600),('Segoe UI',12,400),('Segoe UI',13,400),('Segoe UI',13,600),('Segoe UI',14,400),('Segoe UI Variable',13,400),('Segoe UI Variable Small',13,400),('Tahoma',13,400),('Arial',13,400), ('JetBrains Mono',12,400),('Consolas',13,400)]
for ncol, variants in enumerate(([0,1,2],[3,4])):
    screen=QPixmap(215+len(variants)*460,(len(faces)+1)*H)
    screen.fill(QColor('#111216'))
    p=QPainter(screen)
    def draw(title,x=10,y=30):
        f=QFont("Segoe UI")
        f.setPixelSize(14)
        f.setWeight(QFont.Weight.DemiBold)
        f.setStyleStrategy(S.PreferAntialias|S.NoSubpixelAntialias)
        p.setFont(f)
        p.setPen(QColor('#ff8a55'))
        p.drawText(x,y,title)
    for k,i in enumerate(variants):
        draw(['Default', 'Grayscale · Default','Grayscale · Vertical','Grayscale · Full','Grayscale · No hinting'][i],215+k*460,33)
        for num,(name,px,w) in enumerate(faces):
            top=H*(num+1)
            if k==0: draw(f'{name} {px} / {w}',10,top+30)
            font=QFont(name)
            font.setPixelSize(px)
            font.setWeight(QFont.Weight(w))
            font.setStyleStrategy(opts[i][0])
            font.setHintingPreference(opts[i][1])
            p.setFont(font)
            p.setPen(colors[0])
            p.drawText(215+k*460,top+21,t1)
            p.setPen(colors[1])
            p.drawText(215+k*460,top+41,t2)
    p.end()
    screen.save(str(target/f'{sys.argv[2]}{ncol}.png'))


