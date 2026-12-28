import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PIL import Image
from qtpy.QtGui import QColor, QFont, QImage, QPainter
from qtpy.QtWidgets import QApplication, QWidget

from ballontranslator.ui.image_edit import DrawingLayer
from ballontranslator.ui.xcf_export import (
    ExportProgress, PageWriter, batch_jobs, font_candidates, gimp_command, snapshot, stage_page,
)
from ballontranslator.utils.fontformat import FontFormat
from ballontranslator.utils.proj_imgtrans import ProjImgTrans
from ballontranslator.utils.speech_bubble import SpeechBubble
from ballontranslator.utils.textblock import TextBlock


class XcfExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / 'Minta képek'
        self.root.mkdir()
        self.page = 'Első.png'
        Image.new('RGB', (500, 360), '#888888').save(self.root / self.page)
        Image.new('RGBA', (100, 80), (10, 50, 90, 128)).save(self.root / '02.png')
        self.project = p = ProjImgTrans(str(self.root))
        p.set_current_img(self.page)
        p.pages[self.page] = [TextBlock(
            [90, 95, 380, 200], _bounding_rect=[90, 95, 290, 105], translation='ŐÉŰ – Szia!',
            fontformat=FontFormat(font_family='DejaVu Sans', font_size=32), angle=12,
        )]
        p.speech_bubbles[self.page] = [
            SpeechBubble('speech_rect', 40, 40, 400, 200, 410, 320, lightning=True,
                         tails=((70, 318, 30, 5, False),)),
            SpeechBubble('speech_thought', 320, 260, 108, 62, 290, 325, border=0, alpha=180),
        ]
        p.mask_array[5:25, 5:25] = 255
        p.inpainted_array[5:25, 5:25] = 255
        p.inpainted_array[30, 30] = 0
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.host.imgtrans_proj = p
        self.host.canvas = self.host
        self.host.drawingLayer = layer = DrawingLayer()
        mark = QImage(24, 12, QImage.Format.Format_ARGB32_Premultiplied)
        mark.fill(QColor('red'))
        layer.addQImage(16, 250, mark, QPainter.CompositionMode.CompositionMode_SourceOver, 'mark')
        layer.addQImage(25, 250, mark, QPainter.CompositionMode.CompositionMode_DestinationOut, 'erase')

    def test_mirrored_project_reload_and_layer_coordinates(self):
        p = self.project
        p.mirrored_pages.add(self.page)
        p.save()
        self.assertEqual(ProjImgTrans(str(self.root)).mirrored_pages, {self.page})
        data = snapshot(p, self.page, self.host)
        stage_page(p, self.page, data, self.root)
        page = data[0]
        self.assertEqual(page['marks'][0]['pos'], [460, 250])
        with Image.open(self.root / 'mask.png') as mask:
            self.assertEqual(mask.getpixel((489, 10)), 255)
            self.assertEqual(mask.getpixel((10, 10)), 0)
        p.mirrored_pages.clear()
        normal = snapshot(p, self.page, self.host)[0]
        x, y, w, h = normal['texts'][0]['rect']
        self.assertEqual(page['texts'][0]['rect'], [500-x-w, y, w, h])
        self.assertEqual(page['texts'][0]['text'], normal['texts'][0]['text'])
        for a, b in zip(normal['bubbles'], page['bubbles']):
            for path, flipped in zip(a['strokes'], b['strokes']):
                self.assertEqual(flipped[::2], [500-x for x in path[::2]])
                self.assertEqual(flipped[1::2], path[1::2])

    def test_unavailable_font_does_not_adopt_qt_fallback(self) -> None:
        missing = 'BT Missing 4192'
        names = font_candidates(QFont(missing), missing, 600, True)
        self.assertEqual(names[0], missing + ' SemiBold Italic')
        self.assertTrue(all(n.startswith(missing) for n in names))

    def test_stage_preserves_paths_text_and_current_edits(self) -> None:
        data = snapshot(self.project, self.page, self.host)
        stage_page(self.project, self.page, data, self.root)
        page = json.loads((self.root / 'page.json').read_text(encoding='utf-8'))
        self.assertEqual(page['texts'][0]['text'], 'ŐÉŰ – Szia!')
        self.assertEqual(len(page['bubbles'][1]['strokes']), 4)
        for b in page['bubbles']:
            for stroke in b['strokes']:
                self.assertEqual(len(stroke) % 6, 0)
        self.assertEqual([m['erase'] for m in page['marks']], [False, True])
        with Image.open(self.root / 'residual.png') as residual:
            self.assertEqual(residual.getpixel((30, 30))[3], 255)
            self.assertEqual(residual.getpixel((10, 10))[3], 0)
        with Image.open(self.root / 'reference.png') as reference:
            self.assertIsNotNone(reference.getbbox())

    def test_failure_keeps_old_file_and_batch_collisions_are_unique(self) -> None:
        jobs = batch_jobs(['a.png', 'A.jpg'], self.root)
        self.assertNotEqual(jobs[0][1].stem.lower(), jobs[1][1].stem.lower())
        self.assertNotEqual(batch_jobs(['a.png'], self.root)[0][1], jobs[0][1])
        target = jobs[0][1]
        target.write_bytes(b'old')
        worker = PageWriter(self.project, self.page, snapshot(self.project, self.page, self.host),
                            str(self.root / 'missing-gimp'), target)
        worker.run()
        self.assertTrue(worker.error)
        self.assertEqual(target.read_bytes(), b'old')
        self.assertEqual(list(target.parent.iterdir()), [target])

    @unittest.skipUnless(os.environ.get('BT_TEST_GIMP'), 'Set BT_TEST_GIMP=1 with GIMP 3.2+ installed')
    def test_reopen_and_edit_in_gimp(self) -> None:
        self.project.pages[self.page][0].fontformat.font_weight = 200
        names = snapshot(self.project, self.page, self.host)[0]['texts'][0]['font_names']
        self.assertIn('DejaVuSans-ExtraLight', names)
        self.project.pages['02.png'] = [TextBlock(
            [5, 5, 80, 50], _bounding_rect=[5, 5, 75, 45], translation='Ő',
            fontformat=FontFormat(font_family='DejaVuSans-Bold', font_size=16),
        )]
        jobs = batch_jobs([self.page, '02.png'], self.root)
        dialog = ExportProgress(self.host, gimp_command(), jobs)
        dialog.exec_()
        self.assertFalse(dialog.error, dialog.error)
        self.assertFalse(dialog.missing)
        self.assertEqual(dialog.progress.value(), 2)
        self.assertEqual(self.project.current_img, self.page)
        for _, output in jobs:
            self.assertTrue(output.is_file())
        # The writer's temporary directory is gone. Inspect both XCF files
        # from a new GIMP process and actually change text and path geometry.
        probe = """
import os
from gi.repository import Gimp as G, Gio
def load(key):
    return G.file_load(G.RunMode.NONINTERACTIVE, Gio.File.new_for_path(os.environ[key]))
i = load('BT_PAGE')
tx, ref, bubbles, drawings, masks, cleanup, orig = i.get_layers()
assert not ref.get_visible() and not masks.get_visible()
t = tx.get_children()[0]
assert t.is_text_layer() and not t.is_rasterized()
assert t.get_font().get_name() == 'DejaVu Sans ExtraLight', t.get_font().get_name()
assert t.get_text() == os.environ['BT_TEXT']
assert t.set_text('Updated') and t.get_text() == 'Updated'
assert len(i.get_paths()) == 2
v = bubbles.get_children()[1]
assert v.is_vector_layer()
p = v.get_path()
before = v.get_offsets()[1]
assert p.stroke_translate(p.get_strokes()[0], 17., 0.)
assert v.refresh() and abs(v.get_offsets()[1] - before - 17) <= 1
m = cleanup.get_children()[0].get_mask()
assert m.get_pixel(10,10).get_rgba()[0] > .99 and m.get_pixel(30,30).get_rgba()[0] < .01
erase, mark = drawings.get_children()[0].get_children()
assert erase.get_mode() == G.LayerMode.ERASE
assert mark.get_offsets()[1:] == (16,250) and mark.get_pixel(2,2).get_rgba()[0] > .99
i.delete()
j = load('BT_ALPHA')
assert j.get_layers()[0].get_children()[0].get_font().get_name() == 'DejaVu Sans Bold'
assert not j.get_layers()[-1].get_visible()
assert abs(j.get_layers()[-2].get_children()[0].get_pixel(2,2).get_rgba()[3] - .5) < .01
j.delete()
print('BT_REOPEN_SUCCESS')
"""
        result = subprocess.run([gimp_command(), '-n', '--batch-interpreter=python-fu-eval',
                                 '-b', probe, '--quit'], timeout=120, capture_output=True,
                                env=dict(os.environ, BT_PAGE=str(jobs[0][1]), BT_ALPHA=str(jobs[1][1]),
                                         BT_TEXT='ŐÉŰ – Szia!'))
        self.assertIn(b'BT_REOPEN_SUCCESS', result.stdout, result.stderr.decode(errors='replace'))
