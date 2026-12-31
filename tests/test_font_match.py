import os
import re
import shutil
import tempfile
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
from qtpy.QtCore import QPointF
from qtpy.QtGui import QColor, QFont, QFontInfo, QImage, QPainter
from qtpy.QtWidgets import QApplication

from ballontranslator.ui.font_match_action import (
    FontMatchJob, FontMatchThread, apply_match, fit_box, font_candidates, missing_style_formats,
)
from ballontranslator.utils import shared
from ballontranslator.utils.config import pcfg
from ballontranslator.utils.font_registry import FontEntry, FontRegistry
from ballontranslator.utils.font_library import (
    FontIndex, LibraryMatcher, build_index, face_group, list_fonts, render_file, system_font_dirs,
)
from ballontranslator.utils.font_match import (
    Candidate, FontMatcher, Match, extract_source, lettering_features, repeated_lettering, source_regions,
)
from ballontranslator.utils.fontformat import FontFormat, FontWeight
from ballontranslator.utils.textblock import TextBlock


def quad(x: int, y: int, w: int, h: int) -> list:
    return [[x, y], [x + w, y], [x + w, y + h], [x, y + h]]


def page(text: str, family: str, size: int, italic: bool = False) -> tuple:
    """Draw black lettering in a framed white bubble; return page and ink quad."""
    image = QImage(420, 100, QImage.Format.Format_RGB888)
    image.fill(QColor(90, 90, 90))
    painter = QPainter(image)
    painter.fillRect(20, 20, 380, 60, QColor(0, 0, 0))
    painter.fillRect(23, 23, 374, 54, QColor(255, 255, 255))
    font = QFont(family)
    font.setPixelSize(size)
    font.setItalic(italic)
    painter.setFont(font)
    painter.setPen(QColor(0, 0, 0))
    painter.drawText(QPointF(40, 60), text)
    painter.end()
    bits = image.constBits()
    if hasattr(bits, 'setsize'):
        bits.setsize(image.sizeInBytes())
    pixels = np.frombuffer(bits, np.uint8, image.sizeInBytes()).reshape(100, image.bytesPerLine())
    pixels = pixels[:, :420 * 3].reshape(100, 420, 3).copy()
    ys, xs = np.nonzero(pixels[30:72, 30:390, 0] < 128)
    box = quad(30 + int(xs.min()), 30 + int(ys.min()), int(np.ptp(xs)) + 1, int(np.ptp(ys)) + 1)
    return pixels, box


class FontMatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])
        cls.family = QFontInfo(QFont()).family()

    def test_windows_recognition_skips_legacy_system_faces_only(self):
        names = sorted(shared.LEGACY_FONTS) + ['Courier New', 'Modern No. 20', 'Segoe UI']
        system = [FontEntry(n, n, n, 'system') for n in names]
        system.append(FontEntry('Old Alias', 'Old Alias', 'small  fonts', 'system'))
        registry = FontRegistry(system_entries=system)
        with patch.object(shared, 'FONT_REGISTRY', registry), patch.object(pcfg, 'excluded_fonts', ['Segoe UI']):
            with patch.object(shared, 'ON_WINDOWS', True):
                groups = font_candidates()
                self.assertTrue(all(groups))
                self.assertEqual({c.family for group in groups for c in group}, {'Courier New', 'Modern No. 20'})
            with patch.object(shared, 'ON_WINDOWS', False):
                self.assertIn('Roman', {group[0].family for group in font_candidates()})
            self.assertEqual(len(registry.system_entries), len(system))

    def test_custom_font_with_legacy_name_is_still_available(self):
        registry = FontRegistry(custom_entries=[FontEntry('Script', 'Script', 'Script', 'custom')])
        with patch.object(shared, 'FONT_REGISTRY', registry), patch.object(shared, 'ON_WINDOWS', True), \
                patch.object(pcfg, 'excluded_fonts', []):
            self.assertEqual(font_candidates()[0][0].family, 'Script')

    def test_stale_lines_fall_back_to_the_box(self):
        regions = source_regions([quad(500, 500, 40, 10)], [0, 0, 40, 10])
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0][0].tolist(), quad(0, 0, 40, 10))

    def test_nearby_translated_frame_keeps_original_rows(self):
        lines = [quad(100, 200, 220, 15), quad(105, 220, 210, 15)]
        self.assertEqual(len(source_regions(lines, [110, 173, 190, 36])[0]), 2)

    def test_repeat_checks_winner_before_probing_other_fonts(self):
        image, box = page('HELLO THERE', self.family, 24)
        sample = extract_source(image, [np.array(box)])
        winning = Candidate(self.family, self.family)
        other = Candidate('Other', 'Other')
        matcher = FontMatcher([[winning], [other]])
        matcher._covers = Mock(side_effect=lambda candidate, text: candidate == winning)
        first = matcher.match(sample, 'HELLO THERE')
        self.assertGreater(first.score, .6)
        matcher._covers.reset_mock()
        matcher.match(sample, 'HELLO THERE')
        self.assertEqual({call.args[0] for call in matcher._covers.call_args_list}, {winning})
        matcher._covers.reset_mock()
        matcher._refine = Mock(return_value=(.3, winning, 24, 1))
        matcher.match(sample, 'HELLO THERE')
        self.assertIn(other, {call.args[0] for call in matcher._covers.call_args_list})
        self.assertEqual(matcher._known[winning], 2)

    def test_same_lettering_one_search_with_combined_translation_coverage(self):
        image, box = page('HELLO THERE', self.family, 24)
        jobs = [FontMatchJob('a', TextBlock([20, 20, 400, 80], lines=[box],
                            text=['HELLO THERE'], translation=t)) for t in ('ő', 'ű')]
        matcher = FontMatcher([[Candidate(self.family, self.family)]])
        matcher.match = Mock(return_value=Match(Candidate(self.family, self.family), .9, 24, 1,
                                                None, None, [0, 0, 0], None, 0))
        FontMatchThread(jobs, [], None)._match_page(matcher, image, jobs, 0)
        matcher.match.assert_called_once()
        self.assertEqual(set(matcher.match.call_args.args[2]), {'ő', 'ű'})
        self.assertTrue(all(j.match.font_size == 24 for j in jobs))

    def test_different_sizes_and_repeated_single_glyph_are_not_pooled(self):
        def features(text, size):
            image, box = page(text, self.family, size)
            return lettering_features(extract_source(image, [np.array(box)]))
        self.assertFalse(repeated_lettering(features('HELLO THERE', 24), features('HELLO THERE', 35)))
        same = features('AAAAAAA', 24)
        self.assertFalse(repeated_lettering(same, same))

    def test_enlarged_box_is_only_a_second_choice(self):
        regions = source_regions([quad(2, 10, 96, 12)], [0, 0, 100, 60])
        self.assertEqual(len(regions), 2)
        self.assertEqual(regions[0][0].tolist(), quad(2, 10, 96, 12))

    def test_bubble_frame_is_not_part_of_the_lettering(self):
        image, box = page('HELLO THERE', self.family, 24)
        sample = extract_source(image, [np.array(box)])
        self.assertIsNotNone(sample)
        self.assertEqual(len(sample.lines), 1)
        self.assertEqual(sample.color, [0, 0, 0])
        width = box[1][0] - box[0][0]
        self.assertLessEqual(abs(sample.lines[0].size[0] - width), 2)

    def test_matcher_recovers_size_and_slant(self):
        image, box = page('THE QUICK BROWN FOX', self.family, 24, italic=True)
        matcher = FontMatcher([[Candidate(self.family, self.family, 400, False),
                                Candidate(self.family, self.family, 400, True)]])
        match = matcher.match_regions(image, [[np.array(box)]], 0, 'THE QUICK BROWN FOX')
        self.assertIsNotNone(match)
        self.assertTrue(match.candidate.italic)
        self.assertLessEqual(abs(match.font_size - 24), 1)

    def test_apply_and_fit_keep_size_and_centre(self):
        blk = TextBlock([100, 100, 200, 130], _bounding_rect=[100, 100, 100, 30],
                        translation='egy jóval hosszabb magyar fordítás, amely több sort kér')
        blk.rich_text = '<p>old</p>'
        match = Match(Candidate(self.family, self.family, 700, False), 0.9, 18.0, 1.0, 1.2, 1,
                      [0, 0, 0], None, 0.0)
        apply_match(blk, match)
        fit_box(blk)
        x, y, width, height = blk.bounding_rect()
        self.assertEqual(blk.font_size, 18.0)
        self.assertEqual(blk._detected_font_size, 18.0)
        self.assertEqual(blk.rich_text, '')
        self.assertGreater(height, 30)
        self.assertAlmostEqual(x + width / 2, 150, delta=1)
        self.assertAlmostEqual(y + height / 2, 115, delta=1)

    def test_only_new_families_get_a_style(self):
        existing = [FontFormat(font_family='Comic A', font_size=12)]
        found = [FontFormat(font_family='Comic A', font_size=30, italic=True),
                 FontFormat(font_family='Comic B', font_size=18),
                 FontFormat(font_family='Comic B', font_size=40, font_weight=700)]
        with patch('ballontranslator.utils.shared.FONT_REGISTRY', None):
            created = missing_style_formats(found, existing)
        self.assertEqual([(s._style_name, s.font_size) for s in created], [('Comic B', 18)])
        self.assertEqual(len(existing), 1)

    def test_scenery_behind_lettering_and_bottom_dots(self):
        # One detector polygon with a generous margin over a busy background.
        image = np.zeros((120, 320, 3), np.uint8)
        image[40:70, 40:200] = 0
        for x in range(50, 170, 20):
            image[40:62, x:x + 8] = 255
            image[66:72, x:x + 8] = 255  # dots below a gap, as in "!!!"
        clean = extract_source(image, [np.array(quad(46, 36, 140, 40))])
        image[20:90, 130:150][image[20:90, 130:150] == 0] = 60  # a faint beam
        image[64:80, 205:215] = 165  # a dimmer bright spot beside the text
        busy = extract_source(image, [np.array(quad(46, 36, 170, 46))])
        self.assertEqual([line.size for line in clean.lines], [(108, 32)])
        self.assertEqual([line.size for line in busy.lines], [(108, 32)])

    def test_library_index_finds_the_face_and_resumes(self):
        files = [p for p in list_fonts(system_font_dirs())
                 if re.search(r'(DejaVuSans|DejaVuSerif|DejaVuSansMono|LiberationSerif-Regular)\.ttf$|'
                              r'(arial|times|cour|verdana|comic)\.ttf$', p, re.IGNORECASE)]
        if len(files) < 3:
            self.skipTest('needs a few common system fonts')
        with tempfile.TemporaryDirectory() as folder:
            library, index_dir = os.path.join(folder, 'lib'), os.path.join(folder, 'index')
            os.makedirs(library)
            for path in files:
                shutil.copy(path, library)
            with open(os.path.join(library, 'broken.ttf'), 'wb') as stream:
                stream.write(b'not a font')
            faces, unreadable = build_index(index_dir, [library])
            self.assertEqual((faces, unreadable), (len(files), 1))
            self.assertEqual(build_index(index_dir, [library]), (faces, unreadable))
            index = FontIndex.load(index_dir)
            target = index.entries[0]
            candidate = face_group(target)[0]
            ink = render_file(candidate, 'HAMBURGER QUIZ', 26)
            pixels = np.full((100, ink.shape[1] + 80, 3), 255, np.uint8)
            height, width = ink.shape
            pixels[30:30 + height, 40:40 + width] = (255 - ink * 255).astype(np.uint8)[..., None]
            match = LibraryMatcher(index).match_regions(
                pixels, [[np.array(quad(40, 30, width, height))]], 0, 'HAMBURGER QUIZ')
            self.assertEqual(match.candidate.path, target['path'])
            self.assertLessEqual(abs(match.font_size - 26), 1)
            self.assertIs(match.alternatives[0].candidate.path, match.candidate.path)
            # A regular file alone must still be tried as bold italic.
            styles = {(c.weight >= 600, c.italic) for c in face_group(dict(target, weight=400, italic=False))}
            self.assertEqual(styles, {(False, False), (False, True), (True, False), (True, True)})
            # Many fonts state weights such as 375 or 705, which Qt rejects.
            # Indexes already on disk hold these values as they are.
            for entry in index.entries:
                entry['weight'] = 375
            match = LibraryMatcher(index).match_regions(
                pixels, [[np.array(quad(40, 30, width, height))]], 0, 'HAMBURGER QUIZ')
            self.assertEqual(match.candidate.weight, 400)
            blk = TextBlock(lines=[quad(40, 30, width, height)])
            apply_match(blk, match)
            self.assertEqual(int(FontWeight(blk.fontformat.font_weight)), 400)
            os.remove(target['path'])
            build_index(index_dir, [library])
            self.assertNotIn(target['path'], [e['path'] for e in FontIndex.load(index_dir).entries])


if __name__ == '__main__':
    unittest.main()
