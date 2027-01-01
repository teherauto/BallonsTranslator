import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from qtpy.QtGui import QTextCursor, QTextDocument
from qtpy.QtWidgets import QApplication, QWidget

from ballontranslator.ui import spellcheck as spellcheck_module
from ballontranslator.ui.spellcheck import (
    SpellCheckHighlighter,
    SpellCheckManager,
    iter_spellcheck_words,
)
from ballontranslator.ui.text_engine.editing.widgets import (
    SourceTextEdit,
    TransTextEdit,
)
from ballontranslator.utils.config import pcfg


class _FakeSpellCheckManager:
    def __init__(self, *, correct: bool = False) -> None:
        self.correct = correct
        self.available_calls = 0
        self.checked = []

    def register_highlighter(self, _highlighter) -> None:
        pass

    def is_available(self) -> bool:
        self.available_calls += 1
        return True

    def default_language(self, source):
        return 'en_US' if source else 'hu_HU'

    def is_correct(self, word: str, locale) -> bool:
        self.checked.append(word)
        return self.correct

    def get_suggestions(self, _word: str, locale):
        return ['hello']


class _FakePopup:
    def __init__(self) -> None:
        self.hidden = False
        self.shown = False

    def hide(self) -> None:
        self.hidden = True

    def show(self) -> None:
        self.shown = True


class SpellCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_word_spans_cover_cjk_and_preserve_utf16_offsets(self) -> None:
        self.assertEqual(
            list(iter_spellcheck_words('한helo世界wrld')),
            [(3, 4, 'helo'), (9, 4, 'wrld')],
        )
        self.assertEqual(
            list(iter_spellcheck_words('𠀀helo')),
            [(2, 4, 'helo')],
        )
        self.assertEqual(list(iter_spellcheck_words('ㇰ々한글漢字')), [])

    def test_highlighter_checks_only_non_cjk_runs(self) -> None:
        manager = _FakeSpellCheckManager()
        document = QTextDocument('한helo世界wrld𠀀')
        with patch.object(
            SpellCheckManager, 'get_instance', return_value=manager
        ), patch.object(pcfg, 'spellcheck_enabled', True):
            highlighter = SpellCheckHighlighter(document)
            highlighter.rehighlight()

        self.assertEqual(manager.checked, ['helo', 'wrld'])
        ranges = document.firstBlock().layout().formats()
        self.assertEqual(
            [(format_range.start, format_range.length) for format_range in ranges],
            [(3, 4), (9, 4)],
        )

    def test_disabled_highlighter_does_no_package_or_text_work(self) -> None:
        manager = _FakeSpellCheckManager()
        with patch.object(SpellCheckManager, 'get_instance', return_value=manager):
            highlighter = SpellCheckHighlighter(None)

        with patch.object(pcfg, 'spellcheck_enabled', False), patch.object(
            spellcheck_module,
            'iter_spellcheck_words',
            side_effect=AssertionError('disabled spellcheck scanned text'),
        ):
            highlighter.highlightBlock('helo世界')

        self.assertEqual(manager.available_calls, 0)
        self.assertEqual(manager.checked, [])

    def test_both_editors_follow_languages_and_clear_when_disabled(self):
        manager = _FakeSpellCheckManager()
        parent = QWidget()
        with patch.object(SpellCheckManager, 'get_instance', return_value=manager), patch.object(
            pcfg, 'spellcheck_enabled', True
        ):
            source = SourceTextEdit(0, parent)
            translation = TransTextEdit(0, parent)
            for editor, locale in [(source, 'en_US'), (translation, 'hu_HU')]:
                self.assertEqual(editor.spell_highlighter.language(), locale)
                self._select_word(editor, 'Helo')
                editor.spell_highlighter.clear_cache()
                self.assertTrue(editor.document().firstBlock().layout().formats())
                with patch.object(pcfg, 'spellcheck_enabled', False):
                    editor.spell_highlighter.clear_cache()
                    self.assertFalse(editor.document().firstBlock().layout().formats())
                    with patch.object(spellcheck_module, 'iter_spellcheck_words',
                                      side_effect=AssertionError('disabled')):
                        editor.on_selection_changed()
            source.set_spell_language('de_DE')
            self.assertEqual(source.spell_highlighter.language(), 'de_DE')
            self.assertEqual(translation.spell_highlighter.language(), 'hu_HU')
            source.set_spell_language('')
            self.assertEqual(source.spell_highlighter.language(), 'en_US')
        parent.deleteLater()

    def test_language_mapping(self):
        resolve = spellcheck_module.resolve_language
        for name, code in [('日本語', 'ja_JP'), ('简体中文', 'zh_CN'),
                           ('繁體中文', 'zh_TW'), ('한국어', 'ko_KR')]:
            self.assertEqual(resolve(name, []), code)
            self.assertEqual(spellcheck_module.DICTIONARIES[code][1], code + '.dic')
        self.assertEqual(resolve('English', ['en_GB']), 'en_GB')
        self.assertEqual(resolve('magyar nyelv', []), 'hu_HU')
        self.assertEqual(resolve('Deutsch', []), 'de_DE')
        self.assertEqual(resolve('Auto', ['en_US']), '')

    def test_east_asian_word_boundaries(self):
        known = {'日本語', '日本', '語学', '你好', '世界'}.__contains__
        self.assertEqual(list(iter_spellcheck_words('日本語学', 'ja_JP', known)),
                         [(0, 2, '日本'), (2, 2, '語学')])
        for code in ('zh_CN', 'zh_TW'):
            self.assertEqual(list(iter_spellcheck_words('你好𠀀，世界', code, known)),
                             [(0, 2, '你好'), (2, 2, '𠀀'), (5, 2, '世界')])
        self.assertEqual(list(iter_spellcheck_words('A 한 글!', 'ko_KR')),
                         [(2, 1, '한'), (4, 1, '글')])

    def test_cjk_editor_ranges(self):
        with patch.object(pcfg, 'spellcheck_enabled', False):
            manager = SpellCheckManager()
        class Dictionary:
            def spell(self, word):
                return word in {'こんにちは', '世界', '你好', '안녕하세요'}

        with patch.object(SpellCheckManager, 'get_instance', return_value=manager), patch.object(
            pcfg, 'spellcheck_enabled', True
        ):
            for editor_type in (SourceTextEdit, TransTextEdit):
                editor = editor_type(0, None)
                for locale, text, span in [('ja_JP', 'こんにちは𠀀世界', (5, 2)),
                                           ('zh_CN', '你好𠀀世界', (2, 2)),
                                           ('zh_TW', '你好𠀀世界', (2, 2)),
                                           ('ko_KR', '안녕하세요 안녕하세욬', (6, 5))]:
                    manager.engines[locale] = Dictionary()
                    editor.set_spell_language(locale)
                    editor.setPlainText(text)
                    editor.spell_highlighter.rehighlight()
                    ranges = editor.document().firstBlock().layout().formats()
                    self.assertEqual([(r.start, r.length) for r in ranges], [span])
                editor.deleteLater()

    def test_incomplete_download_preserves_legacy_file(self):
        def download(url, path, **kwargs):
            if url.endswith('.aff'):
                raise RuntimeError('cancelled')
            Path(path).write_bytes(b'1\nhouse\n')

        with tempfile.TemporaryDirectory() as tmp, patch.object(
            spellcheck_module, 'download_url_to_file', side_effect=download
        ):
            dest = Path(tmp) / 'en_US.dic'
            dest.write_bytes(b'legacy')
            thread = spellcheck_module.DictDownloadThread('https://example.com/en_US.dic', str(dest))
            result = []
            thread.finished.connect(lambda ok, error: result.append(ok))
            thread.run()
            self.assertEqual(result, [False])
            self.assertFalse(spellcheck_module.has_pair(dest))
            self.assertEqual(dest.read_bytes(), b'legacy')

    def test_real_hunspell_suffix_and_missing_language(self):
        try:
            from hunspell import Hunspell
        except ImportError:
            self.skipTest('optional chunspell dependency not installed')
        with tempfile.TemporaryDirectory() as tmp, patch.object(pcfg, 'spellcheck_enabled', False):
            path = Path(tmp) / 'sample.dic'
            path.write_text('1\nház/A\n', encoding='utf8')
            path.with_suffix('.aff').write_text(
                'SET UTF-8\nSFX A Y 1\nSFX A 0 ban .\n', encoding='utf8'
            )
            manager = SpellCheckManager()
            manager.engines['hu_HU'] = spellcheck_module.open_dictionary(path)
            self.assertTrue(manager.is_correct('házban', 'hu_HU'))
            self.assertFalse(manager.is_correct('házbann', 'hu_HU'))
            self.assertTrue(manager.is_correct('házbann', ''))

    def test_manual_language_menu_and_block_round_trip(self):
        from qtpy.QtWidgets import QMenu
        from ballontranslator.ui.text_engine.editing.manager import SpellLanguageCommand
        from ballontranslator.utils.textblock import TextBlock

        with patch.object(pcfg, 'spellcheck_enabled', False):
            manager = SpellCheckManager()
        manager.engines = dict.fromkeys(['en_US', 'hu_HU', 'de_DE'])
        with patch.object(SpellCheckManager, 'get_instance', return_value=manager), patch.object(
            pcfg, 'spellcheck_enabled', True
        ), patch.object(pcfg, 'spellcheck_repo_dicts', 'en_US.dic,hu_HU.dic'), patch.object(
            pcfg.module, 'translate_source', 'English'
        ), patch.object(pcfg.module, 'translate_target', 'magyar nyelv'):
            source = SourceTextEdit(0, None)
            target = TransTextEdit(0, None)
            block = TextBlock()
            commands = []
            source.spell_language_requested.connect(
                lambda lang: commands.append(SpellLanguageCommand(block, source, lang))
            )
            menu = QMenu()
            source.add_spell_menu(menu)
            menu.actions()[-1].menu().actions()[-1].trigger()
            commands[0].redo()
            restored = TextBlock(**block.to_dict(deep_copy=True))
            self.assertEqual(restored.spell_source, 'de_DE')
            self.assertEqual(restored.spell_translation, '')
            self.assertEqual(target.spell_highlighter.language(), 'hu_HU')
            pcfg.module.translate_source = 'magyar nyelv'
            manager.refresh_languages()
            self.assertEqual(source.spell_highlighter.language(), 'de_DE')
            commands[0].undo()
            self.assertEqual(source.spell_highlighter.language(), 'hu_HU')
            source.deleteLater()
            target.deleteLater()

    def test_pending_source_suggestion_rechecks_config(self) -> None:
        manager = _FakeSpellCheckManager()
        parent = QWidget()
        with patch.object(SpellCheckManager, 'get_instance', return_value=manager):
            source = SourceTextEdit(0, parent)

        popup = _FakePopup()
        source.suggestion_popup = popup
        source.current_suggestion_word = 'helo'
        with patch.object(pcfg, 'spellcheck_enabled', False):
            source.show_suggestions_popup(QTextCursor(), 'helo', ['hello'])

        self.assertTrue(popup.hidden)
        self.assertFalse(popup.shown)
        self.assertIsNone(source.current_suggestion_word)
        source.deleteLater()
        parent.deleteLater()

    @staticmethod
    def _select_word(editor: SourceTextEdit, text: str) -> None:
        editor.blockSignals(True)
        try:
            editor.setPlainText(text)
            cursor = editor.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            editor.setTextCursor(cursor)
        finally:
            editor.blockSignals(False)


if __name__ == '__main__':
    unittest.main()
