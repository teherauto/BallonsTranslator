import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import weakref
import threading
import unicodedata
from itertools import chain
from typing import Callable, Iterator, List, Optional, Set, Tuple

from qtpy.QtCore import Qt, QThread, Signal, QSize, QObject
from qtpy.QtGui import QSyntaxHighlighter, QTextCharFormat, QColor
from qtpy.QtWidgets import (
    QListWidget, QHBoxLayout, QVBoxLayout, QPushButton,
    QLineEdit, QDialog, QLabel, QWidget, QListWidgetItem, QTextEdit
)

from ballontranslator.utils import shared
from ballontranslator.utils.config import pcfg
from ballontranslator.utils.download_util import download_url_to_file
from ballontranslator.utils.logger import logger as LOGGER
from .cjk_dictionary import LEXICONS, PATTERNS, build_pair, segment

# Match dictionary-checkable runs directly; CJK ranges act as separators so a
# mixed token such as ``helo世界`` still checks its Latin portion.
_SPELLCHECK_WORD_PATTERN = re.compile(
    r'[^\W\d_'
    r'\u1100-\u11ff'
    r'\u2e80-\u4dbf'
    r'\u4e00-\u9fff'
    r'\ua960-\ua97f'
    r'\uac00-\ud7ff'
    r'\uf900-\ufaff'
    r'\uff66-\uffdc'
    r'\U0001b000-\U0001b16f'
    r'\U0001f200-\U0001f2ff'
    r'\U00020000-\U0002ee5f'
    r'\U0002f800-\U0002fa1f'
    r'\U00030000-\U000323af'
    r']{2,}'
)


def iter_spellcheck_words(
    text: str, locale: str = '', known: Optional[Callable[[str], bool]] = None,
) -> Iterator[Tuple[int, int, str]]:
    """Yield checkable word spans as Qt UTF-16 start, length, and text.

    Use the selected East Asian script or, for other dictionaries, check
    alphabetic runs separated by CJK characters.

    >>> list(iter_spellcheck_words('漢字 helo世界 wrld'))
    [(3, 4, 'helo'), (10, 4, 'wrld')]
    >>> list(iter_spellcheck_words('𠀀helo'))
    [(2, 4, 'helo')]
    """
    if locale in PATTERNS:
        previous = offset = 0
        for match in PATTERNS[locale].finditer(text):
            offset += len(text[previous:match.start()].encode('utf-16-le')) // 2
            run = match.group()
            words = segment(run, known) if known and locale in LEXICONS else (run,)
            for word in words:
                length = len(word.encode('utf-16-le')) // 2
                yield offset, length, word
                offset += length
            previous = match.end()
        return
    matches = _SPELLCHECK_WORD_PATTERN.finditer(text)
    first_match = next(matches, None)
    if first_match is None:
        return

    matches = chain((first_match,), matches)
    if text.isascii() or len(text.encode('utf-16-le')) == len(text) * 2:
        for match in matches:
            yield match.start(), match.end() - match.start(), match.group()
        return

    # Astral characters occupy two positions in Qt. Convert each disjoint
    # piece once so multiple words remain linear in the block length.
    previous_end = 0
    utf16_position = 0
    for match in matches:
        utf16_position += len(
            text[previous_end:match.start()].encode('utf-16-le')
        ) // 2
        word = match.group()
        word_length = len(word.encode('utf-16-le')) // 2
        yield utf16_position, word_length, word
        utf16_position += word_length
        previous_end = match.end()


# LibreOffice pairs and source lexicons converted by the download worker.
DICTIONARY_URLS = {
    "Chinese Simplified (zh_CN)": LEXICONS['zh_CN'],
    "Chinese Traditional (zh_TW)": LEXICONS['zh_TW'],
    "Japanese (ja_JP)": LEXICONS['ja_JP'],
    "Arabic (ar)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/ar/ar.dic",
    "Belarusian (be_BY)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/be_BY/be-official.dic",
    "Bulgarian (bg_BG)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/bg_BG/bg_BG.dic",
    "Bosnian (bs_BA)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/bs_BA/bs_BA.dic",
    "Catalan (ca)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/ca/dictionaries/ca.dic",
    "Czech (cs_CZ)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/cs_CZ/cs_CZ.dic",
    "Danish (da_DK)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/da_DK/da_DK.dic",
    "German (de_DE)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/de/de_DE_frami.dic",
    "Greek (el_GR)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/el_GR/el_GR.dic",
    "English (en_US)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/en/en_US.dic",
    "English (en_GB)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/en/en_GB.dic",
    "Spanish (es_ES)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/es/es_ES.dic",
    "Estonian (et_EE)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/et_EE/et_EE.dic",
    "Persian (fa_IR)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/fa_IR/fa-IR.dic",
    "French (fr_FR)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/fr_FR/dictionaries/fr.dic",
    "Croatian (hr_HR)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/hr_HR/hr_HR.dic",
    "Hungarian (hu_HU)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/hu_HU/hu_HU.dic",
    "Indonesian (id)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/id/id_ID.dic",
    "Icelandic (is)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/is/is.dic",
    "Italian (it_IT)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/it_IT/it_IT.dic",
    "Korean (ko_KR)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/ko_KR/ko_KR.dic",
    "Lithuanian (lt_LT)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/lt_LT/lt.dic",
    "Latvian (lv_LV)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/lv_LV/lv_LV.dic",
    "Dutch (nl_NL)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/nl_NL/nl_NL.dic",
    "Polish (pl_PL)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/pl_PL/pl_PL.dic",
    "Portuguese (pt_BR)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/pt_BR/pt_BR.dic",
    "Portuguese (pt_PT)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/pt_PT/pt_PT.dic",
    "Romanian (ro_RO)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/ro/ro_RO.dic",
    "Russian (ru_RU)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/ru_RU/ru_RU.dic",
    "Slovak (sk_SK)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/sk_SK/sk_SK.dic",
    "Slovenian (sl_SI)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/sl_SI/sl_SI.dic",
    "Swedish (sv_SE)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/sv_SE/dictionaries/sv_SE.dic",
    "Turkish (tr_TR)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/tr_TR/tr_TR.dic",
    "Ukrainian (uk_UA)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/uk_UA/uk_UA.dic",
    "Vietnamese (vi)": "https://raw.githubusercontent.com/LibreOffice/dictionaries/master/vi/vi_VN.dic"
}


DICTIONARIES = {}
for label, url in DICTIONARY_URLS.items():
    code = label.split('(')[1][:-1]
    DICTIONARIES[code] = (label, code + '.dic' if code in LEXICONS else url.split('/')[-1])
_TRANSLATOR_NAMES = {
    '日本語': 'ja_JP', '简体中文': 'zh_CN', '繁體中文': 'zh_TW',
    'zh_hans': 'zh_CN', 'zh_hant': 'zh_TW', '中文': 'zh', 'chinese': 'zh',
    '한국어': 'ko', 'tiếng việt': 'vi', 'čeština': 'cs', 'nederlands': 'nl',
    'français': 'fr', 'deutsch': 'de', 'magyar nyelv': 'hu', 'magyar': 'hu',
    'italiano': 'it', 'polski': 'pl', 'português': 'pt_PT',
    'brazilian portuguese': 'pt_BR', 'limba română': 'ro',
    'русский язык': 'ru', 'español': 'es', 'türk dili': 'tr',
    'украї́нська мо́ва': 'uk',
}


def resolve_language(name, available):
    key = (name or '').strip().casefold().replace('-', '_')
    key = _TRANSLATOR_NAMES.get(key, key).casefold()
    candidates = []
    for locale, (label, _) in DICTIONARIES.items():
        if key == locale.casefold():
            return locale
        if key in (locale.split('_')[0], label.split(' (')[0].casefold()):
            candidates.append(locale)
    return next((c for c in candidates if c in available), next(iter(candidates), ''))


def has_pair(path):
    path = Path(path)
    return path.is_file() and path.with_suffix('.aff').is_file()


def open_dictionary(path):
    from hunspell import Hunspell
    path = Path(path)
    with path.open('rb') as dic:
        if not dic.readline().removeprefix(b'\xef\xbb\xbf').strip().isdigit() or not dic.read(1):
            raise ValueError(f'Invalid Hunspell dictionary: {path.name}')
    with path.with_suffix('.aff').open('rb') as aff:
        if not any(line.lstrip(b'\xef\xbb\xbf').split()[:1] == [b'SET'] for line in aff):
            raise ValueError(f'Invalid Hunspell rules: {path.stem}.aff')
    return Hunspell(path.stem, hunspell_data_dir=str(path.parent))


class SpellCheckManager(QObject):
    """SpellCheckManager manages spell checking, custom dictionaries, and suggestion retrieval.

    >>> manager = SpellCheckManager.get_instance()
    >>> isinstance(manager, SpellCheckManager)
    True
    """
    dicts_loaded = Signal(int, object, object)
    _instance = None

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        super().__init__()
        self.engines = {}
        self._lock = threading.Lock()
        self._generation = 0
        self._is_available = None
        self.custom_words: Set[str] = set()
        self.external_words: Set[str] = set()
        self.highlighters = weakref.WeakSet()
        self.dict_path = os.path.join(shared.PROGRAM_PATH, 'config', 'custom_dictionary.txt')
        self._load_custom_dictionary()
        self.dicts_loaded.connect(self.on_dicts_loaded)
        self.load_spellchecker_async()

    def on_dicts_loaded(self, generation, engines, words):
        if generation != self._generation:
            return
        self.engines = engines
        self.external_words = words
        self.refresh_languages()

    def refresh_languages(self):
        for hl in list(self.highlighters):
            hl.clear_cache()

    def _load_custom_dictionary(self):
        """Loads custom user-added words from local storage.

        >>> manager = SpellCheckManager.get_instance()
        >>> manager._load_custom_dictionary()
        """
        if os.path.exists(self.dict_path):
            try:
                with open(self.dict_path, 'r', encoding='utf-8') as f:
                    for line in f:
                        word = line.strip().lower()
                        if word:
                            self.custom_words.add(word)
            except Exception as e:
                print(f"Error loading custom dictionary: {e}")

    def _save_custom_dictionary(self):
        """Saves custom user-added words to local storage.

        >>> manager = SpellCheckManager.get_instance()
        >>> manager._save_custom_dictionary()
        """
        try:
            os.makedirs(os.path.dirname(self.dict_path), exist_ok=True)
            with open(self.dict_path, 'w', encoding='utf-8') as f:
                for word in sorted(self.custom_words):
                    f.write(word + '\n')
        except Exception as e:
            print(f"Error saving custom dictionary: {e}")

    def _parse_and_load_file_to_set(self, path, target_set):
        try:
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    lines = f.readlines()
            except UnicodeDecodeError:
                with open(path, 'r', encoding='cp1251', errors='ignore') as f:
                    lines = f.readlines()

            for line in lines:
                line = line.strip()
                if not line or line.startswith('#'):
                    continue
                if '/' in line:
                    word = line.split('/', 1)[0].strip().lower()
                else:
                    word = line.lower()
                if word.isdigit():
                    continue
                if word:
                    target_set.add(word)
        except Exception as e:
            LOGGER.error(f"Error reading dictionary file {path}: {e}")

    def load_spellchecker_async(self):
        self._generation += 1
        generation = self._generation
        paths = pcfg.spellcheck_external_dict_path.split(';')
        directory = Path(shared.PROGRAM_PATH) / 'data' / 'dictionaries'
        previous = self.engines
        self.engines = {}
        self.refresh_languages()
        if not pcfg.spellcheck_enabled or not self.is_available():
            return

        def load():
            engines = {}
            words = set()
            for locale, (_, filename) in DICTIONARIES.items():
                if generation != self._generation:
                    return
                path = directory / filename
                if has_pair(path):
                    try:
                        engines[locale] = previous.get(locale) or open_dictionary(path)
                    except Exception:
                        LOGGER.exception(f'Cannot open Hunspell dictionary {path}')
            for path in paths:
                if path and os.path.isfile(path):
                    self._parse_and_load_file_to_set(path, words)
            self.dicts_loaded.emit(generation, engines, words)

        threading.Thread(target=load, daemon=True).start()

    def is_available(self):
        if self._is_available is None:
            try:
                from hunspell import Hunspell
                self._is_available = True
            except (ImportError, OSError):
                self._is_available = False
        return self._is_available

    def default_language(self, source):
        name = pcfg.module.translate_source if source else pcfg.module.translate_target
        # Checkboxes govern automatic selection; a manual block override can
        # use any complete installed dictionary, even when unchecked.
        active = pcfg.spellcheck_repo_dicts.split(',')
        available = {code for code in self.engines if DICTIONARIES[code][1] in active}
        locale = resolve_language(name, available)
        return locale if locale in available else ''

    def is_correct(self, word, locale):
        if locale == 'ko_KR':
            word = unicodedata.normalize('NFC', word)
        engine = self.engines.get(locale)
        if not engine or word.lower() in self.custom_words or word.lower() in self.external_words:
            return True
        try:
            with self._lock:
                return engine.spell(word)
        except UnicodeError:
            return False

    def get_suggestions(self, word, locale):
        engine = self.engines.get(locale)
        if not engine:
            return []
        with self._lock:
            return list(engine.suggest(word)[:8])

    def add_to_dictionary(self, word: str):
        """Adds a word to the custom dictionary, and triggers re-highlighting.

        >>> manager = SpellCheckManager.get_instance()
        >>> manager.add_to_dictionary("customword")
        """
        word_lower = word.lower()
        if word_lower and word_lower not in self.custom_words:
            self.custom_words.add(word_lower)
            self._save_custom_dictionary()
            # Clear cache of all highlighters and trigger rehighlight
            for hl in list(self.highlighters):
                hl.clear_cache()

    def register_highlighter(self, highlighter):
        """Registers a SpellCheckHighlighter to track active highlighters.

        >>> manager = SpellCheckManager.get_instance()
        >>> hl = SpellCheckHighlighter(None)
        >>> manager.register_highlighter(hl)
        """
        self.highlighters.add(highlighter)

    def notify_config_changed(self):
        self.load_spellchecker_async()

    def install_chunspell(self, parent) -> bool:
        """Prompts the user to install chunspell and handles the installation process.

        Returns True if the package is installed successfully, False otherwise.
        """
        from qtpy.QtWidgets import QMessageBox, QProgressDialog
        reply = QMessageBox.question(
            parent,
            self.tr("Install Dependency"),
            self.tr("The required package 'chunspell' is not installed. Would you like to install it now?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply != QMessageBox.StandardButton.Yes:
            return False

        from ballontranslator.ui.packageinstall_thread import PackageInstallThread

        progress = QProgressDialog(self.tr("Installing chunspell..."), None, 0, 0, parent)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setCancelButton(None)

        thread = PackageInstallThread(parent)
        success = False

        def on_finished():
            nonlocal success
            progress.close()
            if thread.last_success:
                import importlib
                importlib.invalidate_caches()
                self._is_available = None
                if not self.is_available():
                    QMessageBox.warning(parent, self.tr("Installation Failed"), "Hunspell")
                    return
                QMessageBox.information(
                    parent,
                    self.tr("Installation Complete"),
                    self.tr("Package 'chunspell' installed successfully!")
                )
                success = True
            else:
                err_msg = str(thread.last_error) if thread.last_error else self.tr("Unknown error")
                QMessageBox.warning(
                    parent,
                    self.tr("Installation Failed"),
                    self.tr("Failed to install 'chunspell':\n") + err_msg
                )

        thread.finish_install.connect(on_finished)
        thread.installPackages(['chunspell'])
        progress.exec_()
        thread.wait()

        return success


class SpellCheckHighlighter(QSyntaxHighlighter):
    """SpellCheckHighlighter highlights misspelled words using a red wavy underline.

    >>> hl = SpellCheckHighlighter(None)
    >>> isinstance(hl, SpellCheckHighlighter)
    True
    """
    def __init__(self, parent_document):
        self.source = getattr(parent_document, 'is_source_text_edit', False)
        self.override = ''
        super().__init__(parent_document.document() if isinstance(parent_document, QTextEdit) else parent_document)
        self.manager = SpellCheckManager.get_instance()
        self.manager.register_highlighter(self)
        self._cache = {}
        
        self.misspelled_format = QTextCharFormat()
        self.misspelled_format.setUnderlineColor(QColor(235, 75, 75)) # Sleek red
        self.misspelled_format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)

    def clear_cache(self):
        self._cache.clear()
        try:
            if self.document():
                self.rehighlight()
        except RuntimeError:
            pass

    def rehighlight(self):
        try:
            super().rehighlight()
        except RuntimeError:
            pass

    def language(self):
        return self.override or self.manager.default_language(self.source)

    def words(self, text: str, locale: str) -> Iterator[Tuple[int, int, str]]:
        if locale in LEXICONS and locale not in self.manager.engines:
            return iter(())
        return iter_spellcheck_words(text, locale, lambda w: self.manager.is_correct(w, locale))

    def highlightBlock(self, text):
        # Keep the disabled path ahead of package and per-character checks.
        if not getattr(pcfg, 'spellcheck_enabled', True):
            return

        if not self.manager.is_available():
            return

        locale = self.language()
        for start, length, word in self.words(text, locale):
            if word not in self._cache:
                self._cache[word] = self.manager.is_correct(word, locale)
            if not self._cache[word]:
                self.setFormat(start, length, self.misspelled_format)


class DictDownloadThread(QThread):
    """QThread to handle dictionary downloads in the background.

    >>> thread = DictDownloadThread("http://example.com/dict.dic", "save/path.dic")
    >>> isinstance(thread, DictDownloadThread)
    True
    """
    progress = Signal(int, int)
    finished = Signal(bool, str)

    def __init__(self, url, save_path):
        super().__init__()
        self.url = url
        self.save_path = save_path
        self.cancel_event = threading.Event()

    def run(self):
        try:
            path = Path(self.save_path)
            path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=path.parent) as tmp:
                staged = Path(tmp) / path.name
                def download(url: str, destination: Path) -> None:
                    download_url_to_file(
                        url, str(destination), progress=False,
                        progress_callback=self._progress_callback,
                        cancel_event=self.cancel_event,
                    )
                if path.stem in LEXICONS:
                    build_pair(staged, download)
                else:
                    for suffix in ('.dic', '.aff'):
                        download(self.url[:-4] + suffix, staged.with_suffix(suffix))
                open_dictionary(staged)
                if self.cancel_event.is_set():
                    raise RuntimeError('Download cancelled')
                staged.replace(path)
                staged.with_suffix('.aff').replace(path.with_suffix('.aff'))
            self.finished.emit(True, "")
        except Exception as e:
            self.finished.emit(False, str(e))

    def _progress_callback(self, payload):
        if payload.get('event') == 'file_progress':
            self.progress.emit(payload.get('downloaded') or 0, payload.get('total') or 0)

    def cancel(self):
        self.cancel_event.set()


class WordListItemWidget(QWidget):
    """Custom QWidget representing a single custom word in the manager dialog.

    >>> widget = WordListItemWidget("hello")
    >>> isinstance(widget, WordListItemWidget)
    True
    """
    delete_requested = Signal(str)

    def __init__(self, word: str, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.word = word
        self.setFixedHeight(36)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(12)

        self.label = QLabel(word, self)
        self.label.setStyleSheet("font-family: 'Segoe UI', Arial; font-size: 13px; font-weight: 500; background-color: transparent;")

        self.delete_btn = QPushButton("×", self)
        self.delete_btn.setFixedSize(24, 24)
        self.delete_btn.setToolTip(self.tr("Delete word"))
        self.delete_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.delete_btn.setStyleSheet("""
            QPushButton {
                background-color: transparent;
                color: #ff4d4d;
                border: none;
                font-size: 18px;
                font-weight: bold;
                padding: 0px;
                min-width: 24px;
                max-width: 24px;
                min-height: 24px;
                max-height: 24px;
            }
            QPushButton:hover {
                color: #ff1a1a;
                background-color: rgba(255, 77, 77, 12%);
                border-radius: 4px;
            }
        """)
        self.delete_btn.clicked.connect(self._request_delete)
        self.delete_btn.setVisible(False)
        self.delete_btn.setAutoDefault(False)
        self.delete_btn.setDefault(False)

        layout.addWidget(self.label)
        layout.addStretch()
        layout.addWidget(self.delete_btn)

    def _request_delete(self, _checked: bool = False) -> None:
        self.delete_requested.emit(self.word)

    def enterEvent(self, event):
        self.delete_btn.setVisible(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.delete_btn.setVisible(False)
        super().leaveEvent(event)


class _AddWordLineEdit(QLineEdit):
    add_requested = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.add_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class AddWordItemWidget(QWidget):
    """Custom QWidget containing input line and add button for entering custom words.

    >>> widget = AddWordItemWidget()
    >>> isinstance(widget, AddWordItemWidget)
    True
    """
    word_added = Signal(str)

    def __init__(self, parent: QWidget = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(36)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 0)
        layout.setSpacing(12)

        self.input_field = _AddWordLineEdit(self)
        self.input_field.setPlaceholderText(self.tr("Add new word..."))
        self.input_field.setFixedHeight(26)
        self.input_field.setStyleSheet("font-family: 'Segoe UI', Arial; font-size: 13px;")
        
        self.input_field.add_requested.connect(self.trigger_add)

        self.add_btn = QPushButton("+", self)
        self.add_btn.setFixedSize(26, 26)
        self.add_btn.setToolTip(self.tr("Add word"))
        self.add_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.add_btn.setAutoDefault(False)
        self.add_btn.setDefault(False)
        self.add_btn.setStyleSheet("""
            QPushButton {
                background-color: #3b3d40;
                color: #ffffff;
                border: 1px solid #45474a;
                border-radius: 4px;
                padding: 0px;
                min-width: 26px;
                max-width: 26px;
                min-height: 26px;
                max-height: 26px;
                font-weight: bold;
                font-size: 14px;
            }
            QPushButton:hover {
                background-color: #1e93e5;
                border-color: #1e93e5;
            }
        """)
        self.add_btn.clicked.connect(self.trigger_add)

        layout.addWidget(self.input_field)
        layout.addWidget(self.add_btn)

    def trigger_add(self, _checked: bool = False) -> None:
        word = self.input_field.text().strip().lower()
        if word:
            self.word_added.emit(word)
            self.input_field.clear()
            self.input_field.setFocus()


class DictionaryManagerDialog(QDialog):
    """Dialog allowing users to manage their custom dictionary list.

    >>> dialog = DictionaryManagerDialog(None)
    >>> isinstance(dialog, DictionaryManagerDialog)
    True
    """
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("Custom Dictionary Manager"))
        self.resize(450, 520)

        self.manager = SpellCheckManager.get_instance()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)

        self.list_widget = QListWidget(self)
        self.list_widget.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        self.list_widget.setStyleSheet("""
            QListWidget {
                outline: 0;
            }
            QListWidget::item {
                background-color: transparent;
            }
            QListWidget::item:selected {
                background-color: transparent;
                color: inherit;
            }
            QListWidget::item:hover {
                background-color: rgba(255, 255, 255, 6%);
                border-radius: 4px;
            }
        """)
        layout.addWidget(self.list_widget)

        self.close_btn = QPushButton(self.tr("Close"), self)
        self.close_btn.setFixedHeight(32)
        self.close_btn.setAutoDefault(False)
        self.close_btn.setDefault(False)
        self.close_btn.clicked.connect(self.accept)
        layout.addWidget(self.close_btn)

        self.populate_list()

    def populate_list(self):
        self.list_widget.clear()

        for word in sorted(self.manager.custom_words):
            item = QListWidgetItem(self.list_widget)
            widget = WordListItemWidget(word, self)
            widget.delete_requested.connect(self.delete_word)
            item.setSizeHint(QSize(0, 36))
            self.list_widget.addItem(item)
            self.list_widget.setItemWidget(item, widget)

        input_item = QListWidgetItem(self.list_widget)
        input_item.setFlags(input_item.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        input_widget = AddWordItemWidget(self)
        input_widget.word_added.connect(self.add_word)
        input_item.setSizeHint(QSize(0, 36))
        self.list_widget.addItem(input_item)
        self.list_widget.setItemWidget(input_item, input_widget)

    def add_word(self, word):
        word_lower = word.lower()
        if word_lower and word_lower not in self.manager.custom_words:
            self.manager.custom_words.add(word_lower)
            self.populate_list()

    def delete_word(self, word):
        word_lower = word.lower()
        self.manager.custom_words.discard(word_lower)
        self.populate_list()

    def done(self, r):
        super().done(r)
        self.manager._save_custom_dictionary()
        self.manager.refresh_languages()
