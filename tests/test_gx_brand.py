"""Shape, transparency and Windows icon consistency at different scales."""
from pathlib import Path
import struct
import unittest

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtSvg import QSvgRenderer

from pro3.emblem import contours, CENTER, WIDTH, HEIGHT, ORIGIN
from pro3.graphics import draw_mark
from ops.gx_icon import mark, svg


class Brand(unittest.TestCase):
    def test_reference_contours(self):
        shape=contours()
        self.assertEqual(len(shape), 6)
        for points in shape:
            self.assertTrue(all(-.01<=x<=WIDTH+.01 and -.01<=y<=HEIGHT+.01 for x,y in points))
        self.assertAlmostEqual(min(x for x,_ in shape[0]),0)
        self.assertAlmostEqual(max(x for x,_ in shape[2]),WIDTH)
        self.assertAlmostEqual(max(y for _,y in shape[4]),HEIGHT)
        self.assertTrue(QSvgRenderer(svg().encode()).isValid())

    def test_negative_space_and_orange_gradient(self):
        image=QImage(640,640,QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        p=QPainter(image)
        draw_mark(p,QRectF(*ORIGIN,WIDTH,HEIGHT))
        p.end()
        for x,y in ((133,140),(322,256),(421,160),(471,160),CENTER,(375,456),(461,383)):
            self.assertEqual(image.pixelColor(round(x),round(y)).alpha(),0,(x,y))
        for x,y in ((350,160),(450,160),(493,160),(160,330),(470,300),(445,396),(400,460),(354,478)):
            color=image.pixelColor(x,y)
            self.assertEqual(color.alpha(),255,(x,y))
            self.assertEqual(color.red(),255)
            self.assertGreater(color.green(),color.blue())
        self.assertGreater(image.pixelColor(183,198).green(),image.pixelColor(460,310).green())

    def test_windows_icon_matches_vector(self):
        data=(Path(__file__).resolve().parents[1]/"GSMXARTool.ico").read_bytes()
        self.assertEqual(struct.unpack_from("<HHH",data),(0,1,10))
        for i, size in enumerate((16,20,24,32,40,48,64,96,128,256)):
            w,h,_,_,planes,bits,n,pos=struct.unpack_from("<BBBBHHII",data,6+16*i)
            self.assertEqual((w or 256,h or 256,planes,bits),(size,size,1,32))
            rgba=QImage.fromData(data[pos:pos+n],"PNG")
            self.assertFalse(rgba.isNull())
            self.assertEqual((rgba.width(),rgba.height()),(size,size))
            self.assertTrue(rgba==QImage.fromData(mark(size),"PNG"))
