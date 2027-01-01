"""Verify Windows text rendering in a fresh QApplication, independent of offscreen tests."""
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from PyQt6.QtGui import QFont, QRawFont
from PyQt6.QtWidgets import QApplication

from pro_ui import FitLabel, create_application, label, setup_theme


class Typography(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["Typography"])
        setup_theme(cls.app)

    def test_text_faces_and_weights(self):
        for role in ("muted", "eyebrow", "note", "warning", "ready", "err", "strong", "section"):
            with self.subTest(role=role):
                item = label("Подключите телефон", role)
                item.ensurePolished()
                font = item.font()
                self.assertEqual(item.fontInfo().family(), "Manrope")
                self.assertGreaterEqual(font.pixelSize(), 13)
                self.assertGreaterEqual(font.weight(), QFont.Weight.Medium)
                self.assertTrue(font.styleStrategy() & QFont.StyleStrategy.NoSubpixelAntialias)
                raw = QRawFont.fromFont(font)
                self.assertTrue(all(raw.supportsCharacter(c) for c in "АЖЙЛфцщыё123"))
        for role in ("key", "mono", "micro", "navVersion", "overline", "metric"):
            item = label("123", role)
            item.ensurePolished()
            self.assertEqual(item.fontInfo().family(), "JetBrains Mono")

    def test_elided_value_survives_font_change(self):
        value = "В папку программы   ·   boot.img"
        item = FitLabel(value, middle=True)
        item.ensurePolished()
        item.resize(item.fontMetrics().horizontalAdvance(value) + 10, 40)
        item.grab()
        self.assertEqual(item.text(), value)
        item.setStyleSheet("font-size:20px")
        self.assertIn("…", item.text())
        self.assertEqual(item.toolTip(), value)
        self.assertEqual(item.accessibleName(), value)
        item.setStyleSheet("")
        self.assertEqual(item.text(), value)

    def test_platform_override_is_preserved(self):
        with patch("pro_ui.QApplication") as ctor, patch("pro_ui.setup_theme"):
            with patch.dict(os.environ, {"QT_QPA_PLATFORM": "offscreen"}):
                create_application(["test", "--offline"])
                ctor.assert_called_with(["test", "--offline"])
            with patch.dict(os.environ, {"QT_QPA_PLATFORM": ""}):
                create_application(["test", "-platform", "offscreen"])
                ctor.assert_called_with(["test", "-platform", "offscreen"])

    @unittest.skipUnless(sys.platform == "win32", "Native Windows rasterizer")
    def test_windows_grayscale_edges(self):
        # A regular offscreen test cannot reproduce DirectWrite colour fringes.
        root = Path(__file__).resolve().parents[1]
        env = dict(os.environ, PYTHONPATH=str(root))
        env.pop("QT_QPA_PLATFORM", None)
        for scale in ("1", "1.25", "1.5", "1.75", "2"):
            with self.subTest(scale=scale):
                subprocess.run([sys.executable, "-B", str(Path(__file__).resolve()), "--render"],
                               cwd=root, env=dict(env, QT_SCALE_FACTOR=scale), check=True, timeout=30)


def render():
    app = create_application(["Text probe"])
    if app.platformName() != "windows":
        raise AssertionError("Windows rendering was not tested")
    for role, text in (("muted", "Загрузите Android и подключите кабель с передачей данных."),
                       ("muted", "После перезапуска показывать до 8 недавних файлов."),
                       ("strong", "Запоминать пути к файлам"), ("mono", "Занято /data")):
        item = label(text, role, True)
        item.setStyleSheet("color:#ccc; background-color:#111")
        item.setFixedWidth(308)
        item.adjustSize()
        image = item.grab().toImage()
        shades = set()
        for y in range(image.height()):
            for x in range(image.width()):
                rgb = image.pixelColor(x, y).getRgb()[:3]
                if max(rgb) - min(rgb) > 1:
                    raise AssertionError((role, "colour fringe", rgb))
                shades.add(rgb[0])
        if len(shades) < 16 or max(shades) < 140:
            raise AssertionError((role, "missing or aliased text"))


if __name__ == "__main__":
    if sys.argv[1:] == ["--render"]:
        render()
    else:
        unittest.main()
