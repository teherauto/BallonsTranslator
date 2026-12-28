import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from qtpy.QtCore import QPointF, QRectF, Qt
from qtpy.QtGui import QImage, QPainter
from qtpy.QtWidgets import QApplication, QGraphicsScene

from ballontranslator.ui.text_engine.item import TextBlkItem
from ballontranslator.utils.fontformat import FontFormat, TextTransformStack
from ballontranslator.utils.textblock import TextBlock


class HorizontalInkBoundsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_zero_slant_keeps_native_accents_above_the_logical_frame(self) -> None:
        frame = [0, 0, 320, 100]
        block = TextBlock(frame.copy(), _bounding_rect=frame.copy(), translation='ŐÉŰ',
                          fontformat=FontFormat(font_family='DejaVu Sans', font_size=56))
        item = TextBlkItem(block, 0)
        scene = QGraphicsScene()
        scene.addItem(item)
        area = QRectF(-20, -24, 360, 150)

        def render(native: bool = False) -> QImage:
            image = QImage(360, 150, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            try:
                if native:
                    item.document().firstBlock().layout().draw(painter, QPointF(20, 24))
                else:
                    scene.render(painter, QRectF(image.rect()), area)
            finally:
                painter.end()
            return image.copy(0, 0, 360, 23)

        reference = render(native=True)
        if not any(reference.pixelColor(x, y).alpha() for y in range(23) for x in range(360)):
            self.skipTest('Installed font does not overhang the top of the frame')
        self.assertEqual(render(), reference)
        item.set_text_transform(TextTransformStack(glyph_slant_angle=.1))
        self.assertLess(item.boundingRect().top(), 0)
        item.set_text_transform(TextTransformStack())
        self.assertEqual(render(), reference)
        item.setPlainText('AAA')
        self.assertEqual(item.boundingRect().top(), 0)
        item.setPlainText('ŐÉŰ')
        self.assertEqual(render(), reference)
        self.assertEqual(item.absBoundingRect(), frame)
        self.assertEqual(item.document().firstBlock().layout().lineCount(), 1)
