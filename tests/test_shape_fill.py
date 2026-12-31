import json
import os
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from PIL import Image
from dataclasses import asdict
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
from qtpy.QtCore import QCoreApplication, QEvent, QPointF, QRect, Qt
from qtpy.QtGui import QColor, QKeySequence, QMouseEvent
from qtpy.QtTest import QSignalSpy, QTest
from qtpy.QtWidgets import QApplication, QHBoxLayout, QShortcut, QWidget

from ballontranslator.ui.canvas import Canvas
from ballontranslator.ui.drawingpanel import DrawingPanel
from ballontranslator.ui.image_edit import ImageEditMode, PenShape
from ballontranslator.ui.mainwindow import MainWindow
from ballontranslator.ui.misc import pixmap2ndarray
from ballontranslator.utils.config import DrawPanelConfig, pcfg
from ballontranslator.utils.proj_imgtrans import ProjImgTrans


class _CanvasWindow(QWidget):
    shortcutEscape = MainWindow.shortcutEscape


class ShapeFillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.old_config = pcfg.drawpanel
        pcfg.drawpanel = DrawPanelConfig(shape_fill_color='#e02846')
        self.canvas = Canvas()
        self.project = ProjImgTrans()
        self.project.img_array = np.full((100, 100, 3), 240, np.uint8)
        self.project.inpainted_array = np.full((100, 100, 3), 180, np.uint8)
        self.project.mask_array = np.full((100, 100), 127, np.uint8)
        self.canvas.imgtrans_proj = self.project
        self.panel = DrawingPanel(self.canvas)
        self.panel.module_manager = Mock()
        self.panel.set_config(pcfg.drawpanel)
        self.window = _CanvasWindow()
        self.window.canvas = self.canvas
        self.escape_shortcut = QShortcut(QKeySequence('Escape'), self.window)
        self.escape_shortcut.activated.connect(self.window.shortcutEscape)
        layout = QHBoxLayout(self.window)
        layout.addWidget(self.canvas.gv)
        layout.addWidget(self.panel)
        self.window.resize(800, 500)
        self.window.show()
        self.canvas.updateCanvas()
        self.canvas.setPaintMode(True)
        self.panel.setCurrentToolByName('shape')
        self.app.processEvents()

    def tearDown(self) -> None:
        self.panel.module_manager.canvas_inpaint.assert_not_called()
        self.window.close()
        self.window.deleteLater()
        self.canvas.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        pcfg.drawpanel = self.old_config

    def move_pointer(self, pos: QPointF, button: Qt.MouseButton) -> None:
        viewport = self.canvas.gv.viewport()
        pos = self.canvas.gv.mapFromScene(self.canvas.baseLayer.mapToScene(pos))
        move = QMouseEvent(
            QEvent.Type.MouseMove, QPointF(pos), QPointF(viewport.mapToGlobal(pos)),
            Qt.MouseButton.NoButton, button,
            Qt.KeyboardModifier.NoModifier,
        )
        self.app.sendEvent(viewport, move)

    def drag(
        self, start: QPointF, end: QPointF, release: bool = True,
        button: Qt.MouseButton = Qt.MouseButton.LeftButton,
    ) -> None:
        viewport = self.canvas.gv.viewport()
        start = self.canvas.gv.mapFromScene(self.canvas.baseLayer.mapToScene(start))
        QTest.mousePress(viewport, button, pos=start)
        self.move_pointer(end, button)
        if release:
            end = self.canvas.gv.mapFromScene(self.canvas.baseLayer.mapToScene(end))
            QTest.mouseRelease(viewport, button, pos=end)

    def rendered(self) -> np.ndarray:
        return pixmap2ndarray(self.canvas.render_result_img())

    def test_connected_chain_render_move_detach_and_reload(self) -> None:
        from dataclasses import replace
        from ballontranslator.ui.speech_bubbles import page_paths
        with TemporaryDirectory() as directory:
            Image.fromarray(self.project.img_array).save(Path(directory) / 'a.png')
            self.project.load(directory)
            self.canvas.updateCanvas()
            combo = self.panel.shapePanel.shapeCombobox
            combo.setCurrentIndex(combo.findData('speech_rect'))
            editor = self.canvas.balloons
            for y in (4, 40, 76):
                editor.clear()
                self.drag(QPointF(15, y), QPointF(85, y + 18))
                editor.change(replace(editor.records[-1], width=10, radius=0, border=2, tail=y != 76))
            for i in (0, 1):
                editor.select(i)
                self.drag(editor.handles['tip'], QPointF(50, 49 + 36 * i))
                self.assertEqual(editor.records[i].connections[0][1], editor.records[i + 1].bubble_id)
            editor.clear()
            pixels = self.rendered()
            for y in (22, 30, 40, 58, 65, 76):
                np.testing.assert_array_equal(pixels[y, 50], (224, 40, 70, 255))
            self.assertEqual(sum(not p.isEmpty() for p in page_paths(editor.records)[0]), 1)
            self.drag(QPointF(36, 49), QPointF(42, 49))
            self.assertEqual(editor.index, 1)
            editor.select(0)
            self.assertEqual(editor.handles['tip'], QPointF(56, 49))
            self.project.save()
            reopened = ProjImgTrans(directory)
            self.assertEqual(reopened.speech_bubbles, self.project.speech_bubbles)
            self.canvas.imgtrans_proj = reopened
            self.canvas.updateCanvas()
            editor.select(0)
            self.assertEqual(editor.handles['tip'], QPointF(56, 49))
            self.drag(editor.handles['tip'], QPointF(6, 31))
            self.assertFalse(editor.records[0].connections)
            self.canvas.undo()
            self.assertTrue(editor.records[0].connections)
            editor.select(1)
            editor.action('delete')
            self.assertFalse(editor.records[0].connections)
            self.canvas.undo()
            self.assertEqual(editor.records[0].connections[0][1], editor.records[1].bubble_id)
            self.assertEqual(len(editor.records), 3)

    def test_extra_tail_connection_preview_and_copy(self) -> None:
        editor = self.canvas.balloons
        self.panel.shapePanel.shapeCombobox.setCurrentIndex(2)
        self.drag(QPointF(10, 5), QPointF(70, 30))
        editor.clear()
        self.drag(QPointF(20, 60), QPointF(90, 90))
        editor.select(0)
        editor.action('add_tail')
        saved = self.rendered()
        editor.press(editor.handles['1:tip'])
        editor.move(QPointF(55, 75))
        editor.cancel()
        np.testing.assert_array_equal(self.rendered(), saved)
        editor.press(editor.handles['1:tip'])
        editor.release(QPointF(55, 75))
        self.assertEqual(editor.records[0].connections[0][:2], (1, editor.records[1].bubble_id))
        editor.action('duplicate')
        self.assertFalse(editor.records[-1].connections)
        self.assertNotEqual(editor.records[0].bubble_id, editor.records[-1].bubble_id)
        editor.select(0)
        editor.action('remove_tail')
        self.assertFalse(editor.records[0].connections)

    def test_ctrl_drag_rect_corners(self) -> None:
        from dataclasses import replace
        from ballontranslator.ui.speech_bubbles import CORNER_KEYS, text_shape
        from ballontranslator.utils.speech_bubble import load_speech_bubbles
        combo = self.panel.shapePanel.shapeCombobox
        combo.setCurrentIndex(combo.findData('speech_rect'))
        editor = self.canvas.balloons
        self.drag(QPointF(15, 15), QPointF(75, 55))
        editor.change(replace(editor.records[0], radius=0, angle=15, tail=False))
        view = self.canvas.gv
        for key in CORNER_KEYS:
            before = editor.records[0]
            old = editor.handles.copy()
            start = view.mapFromScene(self.canvas.baseLayer.mapToScene(old[key]))
            end = start + QPointF(key[1] * 5, key[0] * 3).toPoint()
            QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton,
                             Qt.KeyboardModifier.ControlModifier, start)
            QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=end)
            after = editor.records[0]
            self.assertTrue(after.corners)
            self.assertEqual(len(text_shape(after).nodes), 4)
            for corner in CORNER_KEYS:
                expected = old[corner] + (QPointF(end - start) if corner == key else QPointF())
                self.assertLess((editor.handles[corner] - expected).manhattanLength(), .001)
            self.canvas.undo()
            self.assertEqual(editor.records[0], before)
            self.canvas.redo()
            self.assertEqual(editor.records[0], after)
        record = json.loads(json.dumps(asdict(after)))
        self.assertEqual(load_speech_bubbles({'p': [record]})['p'], [after])
        record['corners'] = [[0, 0], [1, 1], [0, 1], [1, 0]]
        self.assertEqual(load_speech_bubbles({'p': [record]})['p'], [replace(after, corners=())])

    def test_balloon_geometry_history_and_export(self) -> None:
        editor = self.canvas.balloons
        panel = self.panel.shapePanel
        for kind in ('speech_ellipse', 'speech_rect'):
            with self.subTest(kind=kind):
                panel.shapeCombobox.setCurrentIndex(panel.shapeCombobox.findData(kind))
                self.assertTrue(panel.bubble_tools.isVisible())
                before = self.rendered()
                self.drag(QPointF(15, 15), QPointF(75, 55))
                self.assertTrue(editor.selected())
                self.assertEqual(editor.records[0].kind, kind)
                self.assertTrue(self.canvas.projstate_unsaved)
                self.assertFalse(self.canvas.drawingLayer.drawed())
                painted = self.rendered()
                np.testing.assert_array_equal(painted[35, 45], (224, 40, 70, 255))
                editor.clear()
                np.testing.assert_array_equal(self.rendered(), painted)
                self.drag(QPointF(45, 35), QPointF(50, 40))
                self.assertAlmostEqual(editor.records[0].x, 20)
                self.drag(editor.handles['tip'], QPointF(80, 90))
                self.assertAlmostEqual(editor.records[0].ty, 90)
                self.drag(editor.handles[1, 1], QPointF(90, 70))
                self.assertAlmostEqual(editor.records[0].w, 70)
                self.canvas.undo()
                self.assertAlmostEqual(editor.records[0].w, 60)
                self.canvas.redo()
                self.assertAlmostEqual(editor.records[0].w, 70)
                editor.action('delete')
                np.testing.assert_array_equal(before, self.rendered())
                self.assertFalse(editor.records)

    def test_thought_shout_multiple_tails_and_styles(self) -> None:
        from qtpy.QtWidgets import QInputDialog
        from ballontranslator.ui.speech_bubbles import text_shape
        from ballontranslator.utils.speech_bubble import load_speech_bubbles
        editor = self.canvas.balloons
        combo = self.panel.shapePanel.shapeCombobox
        for kind in ('speech_thought', 'speech_shout'):
            combo.setCurrentIndex(combo.findData(kind))
            self.drag(QPointF(15, 15), QPointF(75, 55))
            self.assertTrue(editor.selected())
            self.assertGreater(len(text_shape(editor.records[0]).nodes), 3)
            editor.action('add_tail')
            self.drag(editor.handles['1:tip'], QPointF(10, 90))
            b = editor.records[0]
            self.assertEqual(b.tails[0][:2], (10, 90))
            self.assertEqual(load_speech_bubbles(json.loads(json.dumps({'p': [asdict(b)]})))['p'], [b])
            self.drag(QPointF(45, 35), QPointF(50, 40))
            self.assertEqual(editor.records[0].tails[0][:2], (15, 95))
            editor.action('remove_tail')
            self.assertFalse(editor.records[0].tails)
            self.canvas.undo()
            self.assertTrue(editor.records[0].tails)
            with patch.object(QInputDialog, 'getText', return_value=(kind, True)):
                editor.action('save_style')
            editor.action('delete')
        combo.setCurrentIndex(2)
        self.drag(QPointF(15, 15), QPointF(75, 55))
        picker = self.panel.shapePanel.stylePicker
        picker.activated.emit(picker.findText('speech_shout'))
        self.assertEqual(editor.records[0].kind, 'speech_shout')
        self.canvas.undo()
        self.assertEqual(editor.records[0].kind, 'speech_ellipse')

    def test_saved_corners_apply_from_picker_to_different_size(self) -> None:
        from qtpy.QtWidgets import QInputDialog, QMessageBox
        editor = self.canvas.balloons
        panel = self.panel.shapePanel
        picker = panel.stylePicker
        panel.shapeCombobox.setCurrentIndex(panel.shapeCombobox.findData('speech_rect'))
        self.drag(QPointF(10, 10), QPointF(90, 50))
        self.assertFalse(picker.isEnabled())
        editor.press(editor.handles[1, 1], ctrl=True)
        editor.release(QPointF(82, 40))
        source = editor.records[0]
        with patch.object(QInputDialog, 'getText', return_value=('Ferde', True)):
            editor.action('save_style')
        self.assertTrue(picker.isEnabled())
        editor.action('delete')
        self.assertFalse(picker.isEnabled())
        self.drag(QPointF(20, 20), QPointF(60, 80))
        original = editor.records[0]
        self.assertFalse(original.corners)
        self.assertEqual(picker.itemText(0), 'Ferde')
        QTest.keyClick(picker, Qt.Key.Key_Down)
        self.assertEqual(editor.records[0].corners, source.corners)
        self.assertEqual(editor.handles[1, 1], QPointF(56, 65))
        self.canvas.undo()
        self.assertEqual(editor.records[0], original)
        self.canvas.redo()
        self.assertEqual(editor.records[0].corners, source.corners)
        with patch.object(QInputDialog, 'getItem', return_value=('Ferde', True)), \
                patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            editor.action('delete_style')
        self.assertEqual(picker.count(), 0)
        self.assertFalse(picker.isEnabled())
        self.assertEqual(editor.records[0].corners, source.corners)

    def test_lightning_tail_selection_history_and_legacy_records(self) -> None:
        from ballontranslator.utils.speech_bubble import load_speech_bubbles
        from qtpy.QtWidgets import QInputDialog
        panel = self.panel.shapePanel
        editor = self.canvas.balloons
        panel.shapeCombobox.setCurrentIndex(2)
        self.drag(QPointF(15, 15), QPointF(75, 55))
        plain = self.rendered()
        self.assertFalse(panel.lightning.isChecked())
        panel.lightning.click()
        self.assertTrue(editor.records[0].lightning)
        self.assertFalse(np.array_equal(self.rendered(), plain))
        self.canvas.undo()
        np.testing.assert_array_equal(self.rendered(), plain)
        self.canvas.redo()
        self.assertTrue(panel.lightning.isChecked())
        editor.action('add_tail')
        self.assertEqual(panel.tailPicker.currentIndex(), 1)
        panel.lightning.click()
        self.assertFalse(editor.records[0].tails[0][4])
        self.assertTrue(editor.records[0].lightning)
        self.drag(editor.handles['tip'], QPointF(82, 91))
        self.assertEqual(panel.tailPicker.currentIndex(), 0)
        self.assertTrue(panel.lightning.isChecked())
        self.drag(editor.handles['1:tip'], QPointF(9, 94))
        self.assertFalse(panel.lightning.isChecked())
        record = json.loads(json.dumps(asdict(editor.records[0])))
        self.assertEqual(load_speech_bubbles({'p': [record]})['p'], editor.records)
        del record['lightning']
        record['tails'][0].pop()
        old = load_speech_bubbles({'p': [record]})['p'][0]
        self.assertFalse(old.lightning or old.tails[0][4])
        with patch.object(QInputDialog, 'getText', return_value=('Bolt', True)):
            editor.action('save_style')
        self.assertTrue(pcfg.drawpanel.bubble_styles['Bolt']['lightning'])

    def test_balloon_numeric_tail_and_style(self) -> None:
        from qtpy.QtWidgets import QDialog, QSpinBox
        from ballontranslator.ui.speech_bubbles import center
        self.panel.shapePanel.shapeCombobox.setCurrentIndex(2)
        editor = self.canvas.balloons
        self.drag(QPointF(15, 15), QPointF(75, 55))

        def accept(dialog):
            for name, value in (('direction', 90), ('length', 26), ('width', 15), ('curve', 25)):
                dialog.findChild(QSpinBox, name).setValue(value)
            return 1

        with patch.object(QDialog, 'exec_', accept):
            editor.action('edit')
        bubble = editor.records[0]
        self.assertAlmostEqual(bubble.ty, 81, places=3)
        self.assertAlmostEqual(bubble.tx, center(bubble).x(), places=3)
        self.assertEqual((bubble.width, bubble.curve), (15, 25))
        self.drag(editor.handles[1, 1], QPointF(85, 65))
        self.assertAlmostEqual(editor.records[0].ty, 91, places=3)
        self.panel.shapePanel.borderChecker.setChecked(True)
        editor.action('style')
        self.assertGreater(editor.records[0].border, 0)
        self.canvas.undo()
        self.assertEqual(editor.records[0].border, 0)

    def test_balloon_page_round_trip_and_copy(self) -> None:
        self.check_balloon_round_trip('speech_ellipse')

    def test_skewed_balloon_page_round_trip_and_copy(self) -> None:
        self.check_balloon_round_trip('speech_rect')

    def check_balloon_round_trip(self, kind: str) -> None:
        with TemporaryDirectory() as directory:
            for name in ('a.png', 'b.png'):
                Image.fromarray(self.project.img_array).save(Path(directory) / name)
            self.project.load(directory)
            self.canvas.updateCanvas()
            combo = self.panel.shapePanel.shapeCombobox
            combo.setCurrentIndex(combo.findData(kind))
            editor = self.canvas.balloons
            self.drag(QPointF(10, 20), QPointF(80, 60))
            if kind == 'speech_rect':
                editor.press(editor.handles[1, 1], ctrl=True)
                editor.release(QPointF(74, 50))
                self.assertTrue(editor.records[0].corners)
                for key in ('left', 'right'):
                    p = editor.handles[key]
                    self.assertAlmostEqual(p.y(), 60 - (p.x() - 10) * 10 / 64, places=3)
            editor.action('copy')
            editor.action('duplicate')
            self.assertEqual(len(editor.records), 2)
            self.canvas.undo()
            saved = self.rendered()
            self.project.save()
            self.project.set_current_img('b.png')
            self.canvas.updateCanvas()
            self.assertFalse(editor.items)
            editor.action('paste')
            self.assertEqual(len(editor.records), 1)
            self.project.save()
            reopened = ProjImgTrans(directory)
            self.assertEqual(self.project.speech_bubbles, reopened.speech_bubbles)
            reopened.set_current_img('a.png')
            self.canvas.imgtrans_proj = reopened
            self.canvas.updateCanvas()
            np.testing.assert_array_equal(saved, self.rendered())
            self.drag(QPointF(40, 40), QPointF(45, 45))
            self.assertEqual(editor.records[0].x, 15)

    def test_balloon_handles_at_zoom_and_cancel(self) -> None:
        from dataclasses import replace
        self.panel.shapePanel.shapeCombobox.setCurrentIndex(3)
        editor = self.canvas.balloons
        self.canvas.scaleImage(2)
        self.drag(QPointF(10, 20), QPointF(75, 60))
        editor.change(replace(editor.records[0], locked=True))
        initial = editor.records[0]
        self.drag(QPointF(40, 40), QPointF(44, 41))
        self.assertEqual(editor.records[0].tx, initial.tx)
        self.drag(editor.handles['left'], editor.handles['left']+QPointF(5, 0))
        self.assertNotEqual(editor.records[0].width, initial.width)
        self.drag(editor.handles['curve'], editor.handles['curve']+QPointF(5, 0))
        self.assertNotEqual(editor.records[0].curve, 0)
        self.drag(editor.handles['rotate'], QPointF(88, 41))
        self.assertAlmostEqual(editor.records[0].angle, 90)
        last = editor.records[0]
        editor.press(QPointF(45, 42))
        editor.move(QPointF(55, 45))
        self.window.shortcutEscape()
        self.assertEqual(editor.records[0], last)
        self.assertFalse(editor.preview.isVisible())

    def test_rectangle_drag_undo_redo_and_source_preservation(self) -> None:
        before = self.rendered()
        self.canvas.scaleImage(2)
        self.drag(QPointF(80, 60), QPointF(20, 20))
        expected = before.copy()
        expected[20:60, 20:80] = (224, 40, 70, 255)
        np.testing.assert_array_equal(self.rendered(), expected)
        self.assertTrue(self.canvas.projstate_unsaved)
        self.assertEqual(self.canvas.draw_undo_stack.count(), 1)
        self.assertEqual(self.canvas.text_undo_stack.count(), 0)
        self.canvas.undo()
        np.testing.assert_array_equal(self.rendered(), before)
        self.canvas.redo()
        np.testing.assert_array_equal(self.rendered(), expected)
        self.assertTrue(np.all(self.project.img_array == 240))
        self.assertTrue(np.all(self.project.inpainted_array == 180))
        self.assertTrue(np.all(self.project.mask_array == 127))

    def test_ellipse_and_clipping_keep_original_shape(self) -> None:
        self.panel.shapePanel.borderChecker.setChecked(True)
        self.panel.shapePanel.shapeCombobox.setCurrentIndex(1)
        self.drag(QPointF(20, 20), QPointF(80, 80))
        pixels = self.rendered()
        np.testing.assert_array_equal(pixels[50, 50], (224, 40, 70, 255))
        np.testing.assert_array_equal(pixels[20, 20], (180, 180, 180, 255))
        self.canvas.undo()
        self.drag(QPointF(-40, 20), QPointF(40, 80))
        pixels = self.rendered()
        # This is the right half of the original ellipse, not a squeezed one.
        np.testing.assert_array_equal(pixels[50, 0], (224, 40, 70, 255))
        np.testing.assert_array_equal(pixels[20, 39], (180, 180, 180, 255))
        np.testing.assert_array_equal(pixels[50, 40], (180, 180, 180, 255))
        self.canvas.undo()
        self.panel.shapePanel.shapeCombobox.setCurrentIndex(0)
        self.drag(QPointF(80, 80), QPointF(120, 120))
        np.testing.assert_array_equal(self.rendered()[99, 99], (224, 40, 70, 255))

    def test_preview_is_excluded_from_export_and_cancelled_on_state_changes(self) -> None:
        before = self.rendered()
        escape_activations = QSignalSpy(self.escape_shortcut.activated)
        cancellations = (
            lambda: QTest.keyClick(self.canvas.gv, Qt.Key.Key_Escape),
            lambda: self.panel.setCurrentToolByName('pen'),
            lambda: self.panel.setCurrentToolByName('inpaint'),
            lambda: self.panel.setCurrentToolByName('rect'),
            lambda: self.panel.setCurrentToolByName('hand'),
            self.panel.hide,
            self.canvas.updateCanvas,
            lambda: self.canvas.setPaintMode(False),
            self.canvas.clearToolStates,
            self.canvas.on_activation_changed,
        )
        for button in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            for cancel in cancellations:
                with self.subTest(button=button, cancel=cancel):
                    self.panel.show()
                    self.canvas.setPaintMode(True)
                    self.panel.setCurrentToolByName('shape')
                    self.drag(QPointF(20, 20), QPointF(80, 80), release=False, button=button)
                    self.assertTrue(self.canvas.shape_fill_preview.isVisible())
                    np.testing.assert_array_equal(self.rendered(), before)
                    cancel()
                    self.assertFalse(self.canvas.shape_fill_preview.isVisible())
                    QTest.mouseRelease(self.canvas.gv.viewport(), button)
                    self.assertEqual(self.canvas.draw_undo_stack.count(), 0)
        self.assertEqual(len(escape_activations), 2)

    def test_other_mouse_buttons_do_not_finish_left_drag(self) -> None:
        self.drag(QPointF(20, 20), QPointF(60, 60), release=False)
        viewport = self.canvas.gv.viewport()
        pos = self.canvas.gv.mapFromScene(QPointF(60, 60))
        for button in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            QTest.mousePress(viewport, button, pos=pos)
            QTest.mouseRelease(viewport, button, pos=pos)
            self.assertTrue(self.canvas.shape_fill_preview.isVisible())
            self.assertEqual(self.canvas.draw_undo_stack.count(), 0)
        QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=pos)
        self.assertEqual(self.canvas.draw_undo_stack.count(), 1)
        np.testing.assert_array_equal(self.rendered()[40, 40], (224, 40, 70, 255))

    def test_undo_and_redo_cancel_pending_fill(self) -> None:
        self.drag(QPointF(20, 20), QPointF(40, 40))
        saved = self.rendered()
        for button in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            for history in (self.canvas.undo, self.canvas.redo):
                self.drag(QPointF(60, 60), QPointF(80, 80), release=False, button=button)
                history()
                self.assertFalse(self.canvas.shape_fill_preview.isVisible())
                QTest.mouseRelease(self.canvas.gv.viewport(), button)
                self.assertEqual(self.canvas.draw_undo_stack.count(), 1)
        np.testing.assert_array_equal(self.rendered(), saved)

    def test_switching_held_brush_or_rect_to_fill_cancels_previous_gesture(self) -> None:
        for tool in ('pen', 'inpaint', 'rect'):
            self.panel.setCurrentToolByName(tool)
            self.drag(QPointF(10, 10), QPointF(20, 20), release=False)
            stroke = self.canvas.stroke_img_item
            self.panel.setCurrentToolByName('shape')
            if stroke is not None:
                self.assertFalse(stroke.painter.isActive())
            self.assertIsNone(self.canvas.stroke_img_item)
            QTest.mouseRelease(self.canvas.gv.viewport(), Qt.MouseButton.LeftButton)
            self.assertEqual(self.canvas.draw_undo_stack.count(), 0)
        self.drag(QPointF(20, 20), QPointF(80, 80))
        np.testing.assert_array_equal(self.rendered()[50, 50], (224, 40, 70, 255))

    def test_crosshair_allocation_is_independent_of_brush_width_and_zoom(self) -> None:
        normal = self.panel.get_pen_cursor(pen_size=30, draw_shape=False)
        self.canvas.scaleImage(10)
        large = self.panel.get_pen_cursor(pen_size=1000, draw_shape=False)
        self.assertEqual(normal.pixmap().size(), large.pixmap().size())

    def test_empty_outside_and_right_click_do_not_draw(self) -> None:
        before = self.rendered()
        self.drag(QPointF(20, 20), QPointF(20, 20))
        self.drag(QPointF(-30, -30), QPointF(-10, -10))
        QTest.mouseClick(self.canvas.gv.viewport(), Qt.MouseButton.RightButton)
        self.assertEqual(self.canvas.draw_undo_stack.count(), 0)
        np.testing.assert_array_equal(self.rendered(), before)

    def test_saved_drawing_follows_edits_before_repaint(self) -> None:
        self.drag(QPointF(20, 20), QPointF(80, 80))
        pixels = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        np.testing.assert_array_equal(pixels[50, 50], (224, 40, 70, 255))
        self.canvas.undo()
        pixels = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        self.assertFalse(np.any(pixels[..., 3]))
        self.canvas.redo()
        pixels = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        np.testing.assert_array_equal(pixels[50, 50], (224, 40, 70, 255))

    def test_view_repaints_fill_and_history_without_export(self) -> None:
        viewport = self.canvas.gv.viewport()
        pos = self.canvas.gv.mapFromScene(QPointF(40, 40))
        before = viewport.grab().toImage().pixelColor(pos)
        self.drag(QPointF(20, 20), QPointF(80, 80))
        QTest.qWait(20)
        self.assertEqual(viewport.grab().toImage().pixelColor(pos), QColor('#e02846'))
        self.canvas.undo()
        QTest.qWait(20)
        self.assertEqual(viewport.grab().toImage().pixelColor(pos), before)
        self.canvas.redo()
        QTest.qWait(20)
        self.assertEqual(viewport.grab().toImage().pixelColor(pos), QColor('#e02846'))

    def test_switching_from_pending_brush_discards_inpaint_preview(self) -> None:
        self.panel.setCurrentToolByName('inpaint')
        QTest.keyPress(self.canvas.gv, Qt.Key.Key_Control)
        pos = self.canvas.gv.mapFromScene(QPointF(50, 50))
        QTest.mouseClick(
            self.canvas.gv.viewport(), Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ControlModifier, pos,
        )
        self.assertIsNotNone(self.panel.inpaint_stroke)
        self.panel.setCurrentToolByName('shape')
        QTest.keyRelease(self.canvas.gv, Qt.Key.Key_Control)
        self.assertIsNone(self.panel.inpaint_stroke)
        self.assertIsNone(self.canvas.stroke_img_item)
        self.drag(QPointF(20, 20), QPointF(80, 80))
        np.testing.assert_array_equal(self.rendered()[50, 50], (224, 40, 70, 255))

    def test_pen_eraser_removes_fill_and_undo_restores_it(self) -> None:
        self.drag(QPointF(20, 20), QPointF(80, 80))
        before = self.rendered()
        self.panel.setCurrentToolByName('pen')
        QTest.mouseClick(
            self.canvas.gv.viewport(), Qt.MouseButton.RightButton,
            pos=self.canvas.gv.mapFromScene(QPointF(50, 50)),
        )
        np.testing.assert_array_equal(self.rendered()[50, 50], (180, 180, 180, 255))
        self.canvas.undo()
        np.testing.assert_array_equal(self.rendered(), before)

    def test_shape_eraser_geometry_history_and_source_preservation(self) -> None:
        self.drag(QPointF(10, 10), QPointF(90, 90))
        before = self.rendered()
        self.panel.shapePanel.alphaSlider.setValue(0)
        for shape in (0, 1):
            self.panel.shapePanel.shapeCombobox.setCurrentIndex(shape)
            self.drag(QPointF(80, 80), QPointF(20, 20), button=Qt.MouseButton.RightButton)
            erased = self.rendered()
            np.testing.assert_array_equal(erased[50, 50], (180, 180, 180, 255))
            np.testing.assert_array_equal(
                erased[21, 21], (180, 180, 180, 255) if shape == 0 else (224, 40, 70, 255),
            )
            saved = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
            self.assertEqual(saved[50, 50, 3], 0)
            self.canvas.undo()
            np.testing.assert_array_equal(self.rendered(), before)
            self.canvas.redo()
            np.testing.assert_array_equal(self.rendered(), erased)
            self.canvas.undo()
        self.assertTrue(np.all(self.project.img_array == 240))
        self.assertTrue(np.all(self.project.inpainted_array == 180))
        self.assertTrue(np.all(self.project.mask_array == 127))

    def test_right_drag_ignores_left_release_and_can_be_cancelled(self) -> None:
        self.drag(QPointF(10, 10), QPointF(90, 90))
        before = self.rendered()
        viewport = self.canvas.gv.viewport()
        for cancel in (self.canvas.clearToolStates, self.canvas.on_activation_changed,
                       lambda: self.panel.setCurrentToolByName('pen')):
            self.panel.setCurrentToolByName('shape')
            self.drag(QPointF(20, 20), QPointF(80, 80), release=False,
                      button=Qt.MouseButton.RightButton)
            pos = self.canvas.gv.mapFromScene(QPointF(80, 80))
            QTest.mousePress(viewport, Qt.MouseButton.LeftButton, pos=pos)
            QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton, pos=pos)
            self.assertTrue(self.canvas.shape_fill_preview.isVisible())
            np.testing.assert_array_equal(self.rendered(), before)
            cancel()
            QTest.mouseRelease(viewport, Qt.MouseButton.RightButton, pos=pos)
            self.assertFalse(self.canvas.shape_fill_preview.isVisible())
            self.assertEqual(self.canvas.draw_undo_stack.count(), 1)
            np.testing.assert_array_equal(self.rendered(), before)

    def test_alpha_controls_preview_saved_pixels_and_export(self) -> None:
        self.panel.shapePanel.alphaSlider.setValue(128)
        before = self.rendered()
        self.drag(QPointF(20, 20), QPointF(80, 80), release=False)
        self.assertEqual(self.canvas.shape_fill_preview.brush().color().alpha(), 128)
        np.testing.assert_array_equal(self.rendered(), before)
        QTest.mouseRelease(self.canvas.gv.viewport(), Qt.MouseButton.LeftButton,
                           pos=self.canvas.gv.mapFromScene(QPointF(80, 80)))
        saved = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        self.assertEqual(saved[50, 50, 3], 128)
        np.testing.assert_allclose(self.rendered()[50, 50], (202, 110, 125, 255), atol=1)
        self.canvas.undo()
        np.testing.assert_array_equal(self.rendered(), before)
        self.canvas.redo()
        np.testing.assert_array_equal(
            pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap()), saved,
        )
        self.panel.shapePanel.alphaSlider.setValue(0)
        self.drag(QPointF(10, 10), QPointF(90, 90))
        self.assertEqual(self.canvas.draw_undo_stack.count(), 1)

    def test_switching_shape_and_brush_erasers_preserves_tool_settings(self) -> None:
        self.panel.setPenToolColor(QColor(10, 20, 30, 64))
        self.panel.shapePanel.alphaSlider.setValue(128)
        for tool in ('pen', 'inpaint'):
            self.panel.setCurrentToolByName(tool)
            self.drag(QPointF(30, 30), QPointF(60, 60), release=False,
                      button=Qt.MouseButton.RightButton)
            stroke = self.canvas.stroke_img_item
            self.panel.setCurrentToolByName('shape')
            self.assertFalse(stroke.painter.isActive())
            QTest.mouseRelease(self.canvas.gv.viewport(), Qt.MouseButton.RightButton)
            self.assertIsNone(self.canvas.stroke_img_item)
            self.assertIsNone(self.canvas.erase_img_key)
            self.assertEqual(self.canvas.draw_undo_stack.count(), 0)

        self.drag(QPointF(20, 20), QPointF(80, 80))
        self.drag(QPointF(30, 30), QPointF(60, 60), button=Qt.MouseButton.RightButton)
        self.panel.setCurrentToolByName('pen')
        self.drag(QPointF(40, 40), QPointF(50, 50))
        saved = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        self.assertEqual(saved[45, 45, 3], 64)
        self.assertEqual(pcfg.drawpanel.shape_fill_alpha, 128)
        self.drag(QPointF(40, 40), QPointF(50, 50), button=Qt.MouseButton.RightButton)
        saved = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        self.assertEqual(saved[45, 45, 3], 0)

    def test_shape_erase_does_not_inherit_magic_wand_state(self) -> None:
        self.panel.setCurrentToolByName('inpaint')
        self.panel.inpaintConfigPanel.shapeCombobox.setCurrentIndex(PenShape.MagicWand)
        self.panel.setCurrentToolByName('shape')
        self.drag(QPointF(20, 20), QPointF(80, 80))
        self.drag(QPointF(30, 30), QPointF(60, 60), button=Qt.MouseButton.RightButton)
        np.testing.assert_array_equal(self.rendered()[45, 45], (180, 180, 180, 255))
        self.assertFalse(self.canvas._magic_wand_hover_enabled)
        self.panel.setCurrentToolByName('inpaint')
        self.assertTrue(self.canvas._magic_wand_hover_enabled)
        self.assertEqual(self.canvas.painting_shape, PenShape.MagicWand)
        QTest.mouseClick(self.canvas.gv.viewport(), Qt.MouseButton.RightButton,
                         pos=self.canvas.gv.mapFromScene(QPointF(45, 45)))
        self.assertTrue(np.all(self.project.inpainted_array == 240))
        self.assertFalse(np.any(self.project.mask_array))

    def test_saved_drawing_tracks_live_eraser_and_page_replacement(self) -> None:
        self.drag(QPointF(20, 20), QPointF(80, 80))
        before = self.rendered()
        self.panel.setCurrentToolByName('pen')
        self.panel.setPenToolWidth(10)
        self.drag(
            QPointF(30, 30), QPointF(40, 40), release=False,
            button=Qt.MouseButton.RightButton,
        )
        pixels = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        self.assertEqual(pixels[40, 40, 3], 0)
        self.assertEqual(pixels[70, 70, 3], 255)
        self.move_pointer(QPointF(70, 70), Qt.MouseButton.RightButton)
        pixels = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        self.assertEqual(pixels[70, 70, 3], 0)
        self.canvas.clear_states()
        QTest.mouseRelease(self.canvas.gv.viewport(), Qt.MouseButton.RightButton)
        np.testing.assert_array_equal(self.rendered(), before)
        self.canvas.setDrawingLayer(np.full((100, 100, 4), (1, 2, 3, 255), np.uint8))
        pixels = pixmap2ndarray(self.canvas.drawingLayer.get_drawed_pixmap())
        np.testing.assert_array_equal(pixels[50, 50], (1, 2, 3, 255))

    def test_color_picker_and_saved_tool_settings(self) -> None:
        self.panel.shapePanel.alphaSlider.setValue(128)
        picker = self.panel.shapePanel.colorPicker
        with patch('qtpy.QtWidgets.QColorDialog.getColor', return_value=QColor('#12ab34')):
            QTest.mouseClick(picker, Qt.MouseButton.LeftButton)
        self.panel.shapePanel.shapeCombobox.setCurrentIndex(1)
        config = DrawPanelConfig(**json.loads(json.dumps(asdict(pcfg.drawpanel))))
        self.assertEqual(config.shape_fill_color, '#12ab34')
        self.assertEqual(config.shape_fill_shape, 'ellipse')
        self.assertEqual(config.shape_fill_alpha, 128)
        self.assertEqual(config.current_tool, ImageEditMode.ShapeFillTool)
        with patch('qtpy.QtWidgets.QColorDialog.getColor', return_value=QColor()):
            QTest.mouseClick(picker, Qt.MouseButton.LeftButton)
        self.assertEqual(pcfg.drawpanel.shape_fill_color, '#12ab34')
        self.panel.setCurrentToolByName('rect')
        self.panel.shapePanel.alphaSlider.setValue(255)
        self.panel.set_config(config)
        self.assertEqual(self.panel.shapePanel.alphaSlider.value(), 128)
        self.assertEqual(self.canvas.image_edit_mode, ImageEditMode.ShapeFillTool)
        self.drag(QPointF(20, 20), QPointF(80, 80))
        np.testing.assert_allclose(self.rendered()[50, 50], (99, 175, 116, 255), atol=1)

    def test_old_and_invalid_config_preserve_other_settings(self) -> None:
        old = DrawPanelConfig(pentool_width=42)
        self.assertEqual((old.shape_fill_shape, old.shape_fill_color), ('rectangle', '#ffffff'))
        self.assertEqual(old.shape_fill_alpha, 255)
        for alpha, expected in ((None, 255), ([], 255), ('bad', 255),
                                (0.5, 255), (-1, 0), (256, 255)):
            with self.assertLogs('BallonTranslator', level='WARNING'):
                config = DrawPanelConfig(shape_fill_alpha=alpha, pentool_width=42)
            self.assertEqual(config.shape_fill_alpha, expected)
            self.assertEqual(config.pentool_width, 42)
        for shape, color in ((None, None), ([], []), ('triangle', '#12345g')):
            with self.assertLogs('BallonTranslator', level='WARNING'):
                config = DrawPanelConfig(
                    shape_fill_shape=shape, shape_fill_color=color,
                    pentool_width=42,
                )
            self.assertEqual(config.shape_fill_shape, 'rectangle')
            self.assertEqual(config.shape_fill_color, '#ffffff')
            self.assertEqual(config.pentool_width, 42)

    def test_border_draws_inside_shape_and_preview_matches(self) -> None:
        shape_panel = self.panel.shapePanel
        self.assertFalse(shape_panel.borderWidthSlider.isEnabled())
        shape_panel.borderChecker.setChecked(True)
        self.assertTrue(shape_panel.borderWidthSlider.isEnabled())
        shape_panel.borderWidthSpinBox.setValue(4)
        self.assertEqual(shape_panel.borderWidthSlider.value(), 4)
        with patch('qtpy.QtWidgets.QColorDialog.getColor', return_value=QColor('#102030')):
            QTest.mouseClick(shape_panel.borderColorPicker, Qt.MouseButton.LeftButton)
        before = self.rendered()
        self.drag(QPointF(20, 20), QPointF(80, 80), release=False)
        preview = self.canvas.shape_fill_composite_preview
        self.assertTrue(preview.isVisible())
        self.assertEqual(preview.pixmap().toImage().pixelColor(1, 30), QColor('#102030'))
        np.testing.assert_array_equal(self.rendered(), before)
        QTest.mouseRelease(self.canvas.gv.viewport(), Qt.MouseButton.LeftButton,
                           pos=self.canvas.gv.mapFromScene(QPointF(80, 80)))
        pixels = self.rendered()
        np.testing.assert_array_equal(pixels[50, 21], (16, 32, 48, 255))
        np.testing.assert_array_equal(pixels[23, 50], (16, 32, 48, 255))
        np.testing.assert_array_equal(pixels[50, 25], (224, 40, 70, 255))
        np.testing.assert_array_equal(pixels[50, 19], (180, 180, 180, 255))
        self.assertEqual(self.canvas.draw_undo_stack.count(), 1)
        self.canvas.undo()
        np.testing.assert_array_equal(self.rendered(), before)

    def test_border_without_fill_and_eraser_ignores_border(self) -> None:
        self.panel.shapePanel.borderChecker.setChecked(True)
        self.panel.shapePanel.alphaSlider.setValue(0)
        self.drag(QPointF(20, 20), QPointF(80, 80))
        pixels = self.rendered()
        np.testing.assert_array_equal(pixels[50, 21], (0, 0, 0, 255))
        np.testing.assert_array_equal(pixels[50, 50], (180, 180, 180, 255))
        self.drag(QPointF(10, 10), QPointF(90, 90), release=False,
                  button=Qt.MouseButton.RightButton)
        self.assertFalse(self.canvas.shape_fill_composite_preview.isVisible())
        QTest.mouseRelease(self.canvas.gv.viewport(), Qt.MouseButton.RightButton,
                           pos=self.canvas.gv.mapFromScene(QPointF(90, 90)))
        np.testing.assert_array_equal(self.rendered()[50, 21], (180, 180, 180, 255))

    def test_border_consuming_shape_matches_solid_fill(self) -> None:
        panel = self.panel.shapePanel
        for shape in (0, 1):
            panel.shapeCombobox.setCurrentIndex(shape)
            for end in (QPointF(80, 80), QPointF(80, 40), QPointF(25, 25)):
                panel.borderChecker.setChecked(False)
                pcfg.drawpanel.shape_fill_color = '#000000'
                panel.alphaSlider.setValue(255)
                self.drag(QPointF(20, 20), end)
                expected = self.rendered()
                self.canvas.undo()
                panel.borderChecker.setChecked(True)
                panel.alphaSlider.setValue(0)
                minimum_width = int(min(end.x() - 20, end.y() - 20) / 2 + 0.5)
                for width in (minimum_width, minimum_width + 10, 1000):
                    with self.subTest(shape=shape, end=end, width=width):
                        panel.borderWidthSpinBox.setValue(width)
                        self.drag(end, QPointF(20, 20))
                        np.testing.assert_array_equal(self.rendered(), expected)
                        self.canvas.undo()
                        self.canvas.redo()
                        np.testing.assert_array_equal(self.rendered(), expected)
                        self.canvas.undo()

    def test_border_preview_matches_commit_at_review_opacity(self) -> None:
        panel = self.panel.shapePanel
        panel.borderChecker.setChecked(True)
        viewport = self.canvas.gv.viewport()
        with patch.object(pcfg, 'original_transparency', 0), patch.object(pcfg, 'mask_transparency', 0):
            self.canvas.updateLayers()
            for shape in (0, 1):
                panel.shapeCombobox.setCurrentIndex(shape)
                if shape == 1:
                    self.canvas.scaleImage(2)
                for alpha in (0, 128, 255):
                    panel.alphaSlider.setValue(alpha)
                    for opacity in (0, 25, 50, 100):
                        with self.subTest(shape=shape, alpha=alpha, opacity=opacity):
                            self.drag(QPointF(20, 20), QPointF(80, 80), release=False)
                            # Also exercise an opacity change during the gesture.
                            self.canvas.setEditingLayerOpacityBySlider(opacity)
                            self.app.processEvents()
                            preview = viewport.grab().toImage()
                            QTest.mouseRelease(viewport, Qt.MouseButton.LeftButton,
                                               pos=self.canvas.gv.mapFromScene(
                                                   self.canvas.baseLayer.mapToScene(QPointF(80, 80))))
                            self.app.processEvents()
                            committed = viewport.grab().toImage()
                            for point in (QPointF(22, 50), QPointF(50, 50)):
                                pos = self.canvas.gv.mapFromScene(self.canvas.baseLayer.mapToScene(point))
                                np.testing.assert_allclose(
                                    preview.pixelColor(pos).getRgb(),
                                    committed.pixelColor(pos).getRgb(), atol=1,
                                )
                            self.canvas.undo()

    def test_border_preview_raster_is_page_bounded_and_released_on_cancel(self) -> None:
        self.panel.shapePanel.borderChecker.setChecked(True)
        self.canvas.setEditingLayerOpacityBySlider(50)
        self.canvas.scaleImage(2)
        self.drag(QPointF(20, 20), QPointF(3020, 3020), release=False)
        preview = self.canvas.shape_fill_composite_preview
        # Neither off-page geometry nor view zoom may enlarge the raster.
        self.assertEqual(preview.pixmap().width(), 81)
        self.assertEqual(preview.pixmap().height(), 81)
        with patch.object(self.canvas, 'render', side_effect=RuntimeError('export failed')):
            with self.assertRaisesRegex(RuntimeError, 'export failed'):
                self.canvas.render_result_img()
        self.assertTrue(preview.isVisible())
        self.assertEqual(preview.effectiveOpacity(), 0.5)
        self.canvas.cancel_shape_fill()
        self.assertTrue(preview.pixmap().isNull())
        QTest.mouseRelease(self.canvas.gv.viewport(), Qt.MouseButton.LeftButton)
        self.assertEqual(self.canvas.draw_undo_stack.count(), 0)

    def test_zoomed_ellipse_edges_stay_smooth_after_commit(self) -> None:
        self.panel.shapePanel.borderChecker.setChecked(True)
        self.panel.shapePanel.shapeCombobox.setCurrentIndex(1)
        viewport = self.canvas.gv.viewport()
        with patch.object(pcfg, 'original_transparency', 0), patch.object(pcfg, 'mask_transparency', 0):
            self.canvas.updateLayers()
            for zoom in (0.5, 0.75, 1, 1.25, 2, 3):
                with self.subTest(zoom=zoom):
                    self.canvas.scaleImage(zoom / self.canvas.scale_factor)
                    self.canvas.scaleFactorLabel.hide()
                    self.drag(QPointF(20, 20), QPointF(80, 80), release=False)
                    origin = self.canvas.gv.mapFromScene(QPointF(0, 0))
                    size = round(100 * zoom)
                    page = QRect(origin.x(), origin.y(), size, size)
                    preview = pixmap2ndarray(viewport.grab().toImage().copy(page))
                    QTest.mouseRelease(
                        viewport, Qt.MouseButton.LeftButton,
                        pos=self.canvas.gv.mapFromScene(self.canvas.baseLayer.mapToScene(QPointF(80, 80))),
                    )
                    committed = pixmap2ndarray(viewport.grab().toImage().copy(page))
                    # Include the curved edges and the crop boundary, not just
                    # solid interior pixels; Qt sampling can round by one level.
                    np.testing.assert_allclose(preview, committed, atol=1)
                    if zoom == 3:
                        expected = self.canvas.render_result_img().scaled(
                            size, size, Qt.AspectRatioMode.IgnoreAspectRatio,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                        # Interpolating premultiplied alpha before composition
                        # differs slightly from scaling the opaque export.
                        np.testing.assert_allclose(
                            committed[20:-20, 20:-20],
                            pixmap2ndarray(expected)[20:-20, 20:-20], atol=3,
                        )
                        self.canvas.undo()
                        self.canvas.redo()
                        np.testing.assert_array_equal(
                            pixmap2ndarray(viewport.grab().toImage().copy(page)), committed,
                        )
                    self.canvas.undo()

    def test_border_settings_persist_and_invalid_values_are_discarded(self) -> None:
        shape_panel = self.panel.shapePanel
        shape_panel.borderChecker.setChecked(True)
        shape_panel.borderWidthSpinBox.setValue(12)
        config = DrawPanelConfig(**json.loads(json.dumps(asdict(pcfg.drawpanel))))
        self.assertTrue(config.shape_border_enabled)
        self.assertEqual(config.shape_border_width, 12)
        shape_panel.borderChecker.setChecked(False)
        shape_panel.borderWidthSpinBox.setValue(3)
        self.panel.set_config(config)
        self.assertTrue(shape_panel.borderChecker.isChecked())
        self.assertEqual(shape_panel.borderWidthSlider.value(), 12)
        self.assertEqual(shape_panel.borderWidthSpinBox.value(), 12)
        old = DrawPanelConfig()
        self.assertEqual(
            (old.shape_border_enabled, old.shape_border_width, old.shape_border_color),
            (False, 5, '#000000'),
        )
        with self.assertLogs('BallonTranslator', level='WARNING'):
            config = DrawPanelConfig(
                shape_border_enabled='yes', shape_border_width=0,
                shape_border_color='black', pentool_width=42,
            )
        self.assertEqual(
            (config.shape_border_enabled, config.shape_border_width, config.shape_border_color),
            (False, 1, '#000000'),
        )
        self.assertEqual(config.pentool_width, 42)


if __name__ == '__main__':
    unittest.main()
